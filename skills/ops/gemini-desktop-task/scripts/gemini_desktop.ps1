param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("status", "send", "read", "scheduled", "inspect")]
    [string]$Action,

    [string]$PromptBase64 = "",
    [string]$PromptFile = "",
    [switch]$New,
    [switch]$Wait,
    [int]$TimeoutSec = 120,
    [string]$Model = "Neon",
    [switch]$KeepOpen,
    [string]$ScreenshotPath = ""
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

Add-Type @"
using System;
using System.Runtime.InteropServices;

public class GeminiWin32 {
    [StructLayout(LayoutKind.Sequential)]
    public struct RECT {
        public int Left;
        public int Top;
        public int Right;
        public int Bottom;
    }

    [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr dpiFlag);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
    [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);
    [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int X, int Y);
    [DllImport("user32.dll")] public static extern void mouse_event(uint dwFlags, int dx, int dy, uint dwData, UIntPtr dwExtraInfo);

    public const int SW_RESTORE = 9;
    public const int SW_MINIMIZE = 6;
    public const int SW_SHOWNOACTIVATE = 4;
    public const uint MOUSEEVENTF_LEFTDOWN = 0x0002;
    public const uint MOUSEEVENTF_LEFTUP = 0x0004;

    public static void LeftClick(int x, int y) {
        SetCursorPos(x, y);
        System.Threading.Thread.Sleep(50);
        mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, UIntPtr.Zero);
        System.Threading.Thread.Sleep(40);
        mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, UIntPtr.Zero);
    }

    public static bool ForceForeground(IntPtr hWnd) {
        if (IsIconic(hWnd)) {
            ShowWindow(hWnd, SW_RESTORE);
            System.Threading.Thread.Sleep(250);
        }
        BringWindowToTop(hWnd);
        if (SetForegroundWindow(hWnd)) {
            return true;
        }
        IntPtr fg = GetForegroundWindow();
        if (fg == hWnd) return true;
        uint dummy = 0;
        uint fgThread = GetWindowThreadProcessId(fg, out dummy);
        uint curThread = GetCurrentThreadId();
        uint targetThread = GetWindowThreadProcessId(hWnd, out dummy);
        try {
            if (fgThread != 0 && fgThread != curThread) AttachThreadInput(curThread, fgThread, true);
            if (targetThread != 0 && targetThread != curThread) AttachThreadInput(curThread, targetThread, true);
            BringWindowToTop(hWnd);
            SetForegroundWindow(hWnd);
        } finally {
            if (fgThread != 0 && fgThread != curThread) AttachThreadInput(curThread, fgThread, false);
            if (targetThread != 0 && targetThread != curThread) AttachThreadInput(curThread, targetThread, false);
        }
        return GetForegroundWindow() == hWnd;
    }
}
"@

try { [GeminiWin32]::SetProcessDpiAwarenessContext([IntPtr](-4)) | Out-Null } catch {}

function Write-JsonResult($obj) {
    $json = $obj | ConvertTo-Json -Depth 6 -Compress
    Write-Output $json
}

function Safe-RectObj($r) {
    if ($null -eq $r) { return $null }
    if ([double]::IsInfinity($r.X) -or [double]::IsInfinity($r.Y) -or [double]::IsInfinity($r.Width) -or [double]::IsInfinity($r.Height)) {
        return $null
    }
    if ([double]::IsNaN($r.X) -or [double]::IsNaN($r.Y) -or [double]::IsNaN($r.Width) -or [double]::IsNaN($r.Height)) {
        return $null
    }
    return [ordered]@{
        x = [int]$r.X
        y = [int]$r.Y
        w = [int]$r.Width
        h = [int]$r.Height
    }
}

function Get-GeminiProcess {
    return Get-Process -Name Gemini -ErrorAction SilentlyContinue |
        Where-Object { $_.MainWindowHandle -ne [IntPtr]::Zero } |
        Select-Object -First 1
}

function Get-WindowRectObj([IntPtr]$hWnd) {
    $r = New-Object GeminiWin32+RECT
    [GeminiWin32]::GetWindowRect($hWnd, [ref]$r) | Out-Null
    return [ordered]@{
        left   = $r.Left
        top    = $r.Top
        right  = $r.Right
        bottom = $r.Bottom
        width  = ($r.Right - $r.Left)
        height = ($r.Bottom - $r.Top)
    }
}

function Save-WindowScreenshot([IntPtr]$hWnd, [string]$path) {
    if (-not $path) { return $null }
    $r = New-Object GeminiWin32+RECT
    [GeminiWin32]::GetWindowRect($hWnd, [ref]$r) | Out-Null
    $scr = [System.Windows.Forms.Screen]::FromHandle($hWnd).Bounds
    $left = [Math]::Max($scr.X, $r.Left)
    $top = [Math]::Max($scr.Y, $r.Top)
    $right = [Math]::Min($scr.X + $scr.Width, $r.Right)
    $bottom = [Math]::Min($scr.Y + $scr.Height, $r.Bottom)
    $w = $right - $left
    $h = $bottom - $top
    if ($w -le 0 -or $h -le 0) { return $null }
    $dir = Split-Path -Parent $path
    if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir -Force | Out-Null }
    $bmp = New-Object System.Drawing.Bitmap($w, $h)
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.CopyFromScreen($left, $top, 0, 0, (New-Object System.Drawing.Size($w, $h)))
    $bmp.Save($path, [System.Drawing.Imaging.ImageFormat]::Png)
    $g.Dispose()
    $bmp.Dispose()
    return $path
}

function Restore-GeminiAndGetRoot([IntPtr]$hWnd) {
    [GeminiWin32]::ForceForeground($hWnd) | Out-Null
    Start-Sleep -Milliseconds 500
    $winEl = [System.Windows.Automation.AutomationElement]::FromHandle($hWnd)
    $root = $null
    for ($i = 0; $i -lt 10; $i++) {
        $desc = $winEl.FindAll(
            [System.Windows.Automation.TreeScope]::Descendants,
            (New-Object System.Windows.Automation.PropertyCondition(
                [System.Windows.Automation.AutomationElement]::AutomationIdProperty,
                "RootWebArea"
            ))
        )
        foreach ($d in $desc) {
            if ($d.Current.Name -match "Gemini") {
                $root = $d
                break
            }
        }
        if (-not $root -and $desc.Count -gt 0) {
            $root = $desc[0]
        }
        if ($root) { break }
        Start-Sleep -Milliseconds 250
    }
    return @{ Win = $winEl; Root = $root }
}

function Restore-PreviousFocus([IntPtr]$hWnd, [IntPtr]$prevFg, [switch]$KeepOpenFlag) {
    if ($KeepOpenFlag) { return $false }
    [GeminiWin32]::ShowWindow($hWnd, [GeminiWin32]::SW_MINIMIZE) | Out-Null
    Start-Sleep -Milliseconds 120
    if ($prevFg -ne [IntPtr]::Zero -and $prevFg -ne $hWnd -and [GeminiWin32]::IsWindowVisible($prevFg)) {
        [GeminiWin32]::SetForegroundWindow($prevFg) | Out-Null
    }
    return [GeminiWin32]::IsIconic($hWnd)
}

function Find-ByControlAndNames($root, [System.Windows.Automation.ControlType]$ctrlType, [string[]]$names) {
    $cond = New-Object System.Windows.Automation.PropertyCondition(
        [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
        $ctrlType
    )
    $items = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
    foreach ($it in $items) {
        $n = $it.Current.Name
        if (-not $n) { continue }
        foreach ($cand in $names) {
            if ($n -eq $cand) { return $it }
        }
    }
    foreach ($it in $items) {
        $n = $it.Current.Name
        if (-not $n) { continue }
        foreach ($cand in $names) {
            if ($n -like "*$cand*") { return $it }
        }
    }
    return $null
}

function Invoke-Element($el, [IntPtr]$hWnd) {
    if ($null -eq $el) { return $false }
    $pat = $null
    if ($el.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pat)) {
        $pat.Invoke()
        return $true
    }
    $rect = Safe-RectObj $el.Current.BoundingRectangle
    if ($rect -and $rect.w -gt 0 -and $rect.h -gt 0) {
        $cx = $rect.x + [int]($rect.w / 2)
        $cy = $rect.y + [int]($rect.h / 2)
        [GeminiWin32]::LeftClick($cx, $cy)
        return $true
    }
    return $false
}

function Get-ModeAndModel($root) {
    $mode = "unknown"
    $model = "unknown"
    if ($null -eq $root) { return @{ mode = $mode; model = $model } }

    $taskBtn = Find-ByControlAndNames $root ([System.Windows.Automation.ControlType]::Button) @("任务", "Task", "Tasks")
    $chatBtn = Find-ByControlAndNames $root ([System.Windows.Automation.ControlType]::Button) @("对话", "Chat")
    $tp = $null
    if ($taskBtn -and $taskBtn.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$tp)) {
        if ($tp.Current.ToggleState -eq [System.Windows.Automation.ToggleState]::On) {
            $mode = "task"
        }
    }
    if ($mode -eq "unknown" -and $chatBtn -and $chatBtn.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$tp)) {
        if ($tp.Current.ToggleState -eq [System.Windows.Automation.ToggleState]::On) {
            $mode = "chat"
        }
    }

    $modelBtn = Find-ByControlAndNames $root ([System.Windows.Automation.ControlType]::Button) @("打开模式选择器", "mode selector", "Helium", "Neon", "Carbon")
    if ($modelBtn) {
        $mn = $modelBtn.Current.Name
        if ($mn -match '“([^”]+)”|"([^"]+)"') {
            $model = if ($Matches[1]) { $Matches[1] } else { $Matches[2] }
        } else {
            $model = $mn
        }
    }
    return @{ mode = $mode; model = $model }
}

function Select-GeminiModel($winEl, $root, [IntPtr]$hWnd, [string]$desiredModel) {
    $current = (Get-ModeAndModel $root).model
    if (-not $desiredModel -or $desiredModel.Trim().ToLower() -eq "keep") {
        return @{ ok = $true; model = $current; switched = $false; error = "" }
    }
    $target = $desiredModel.Trim()
    if ($current -and $current.ToLower().Contains($target.ToLower())) {
        return @{ ok = $true; model = $current; switched = $false; error = "" }
    }

    $modelBtn = Find-ByControlAndNames $root ([System.Windows.Automation.ControlType]::Button) @("打开模式选择器", "mode selector", "Helium", "Neon", "Carbon")
    if (-not $modelBtn) {
        return @{ ok = $false; model = $current; switched = $false; error = "Model selector button not found" }
    }

    $ep = $null
    if ($modelBtn.TryGetCurrentPattern([System.Windows.Automation.ExpandCollapsePattern]::Pattern, [ref]$ep)) {
        try {
            if ($ep.Current.ExpandCollapseState -ne [System.Windows.Automation.ExpandCollapseState]::Expanded) {
                $ep.Expand()
            }
        } catch {
            Invoke-Element $modelBtn $hWnd | Out-Null
        }
    } else {
        Invoke-Element $modelBtn $hWnd | Out-Null
    }
    Start-Sleep -Milliseconds 450

    $aliases = @{
        "neon"   = @("Neon", "更深入的分析")
        "helium" = @("Helium", "日常帮助")
        "carbon" = @("Carbon", "代码和复杂工作")
    }
    $key = $target.ToLower()
    $needles = if ($aliases.ContainsKey($key)) { $aliases[$key] } else { @($target) }

    $all = $winEl.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    $chosen = $null
    $bestScore = -1
    foreach ($it in $all) {
        $c = $it.Current
        $n = $c.Name
        if (-not $n) { continue }
        # Skip the mode selector trigger button itself
        if ($n -like "*打开模式选择器*" -or $n -like "*mode selector*") { continue }
        $matched = $false
        foreach ($nd in $needles) {
            if ($n.ToLower().Contains($nd.ToLower())) {
                $matched = $true
                break
            }
        }
        if (-not $matched) { continue }
        if (-not $c.IsEnabled) { continue }
        $rect = Safe-RectObj $c.BoundingRectangle
        if (-not $rect -or $rect.w -le 0 -or $rect.h -le 0) { continue }
        $score = 1
        if ($c.ControlType -eq [System.Windows.Automation.ControlType]::MenuItem) { $score = 5 }
        elseif ($c.ControlType -eq [System.Windows.Automation.ControlType]::RadioButton) { $score = 4 }
        elseif ($c.ControlType -eq [System.Windows.Automation.ControlType]::ListItem) { $score = 4 }
        elseif ($c.ControlType -eq [System.Windows.Automation.ControlType]::Button) { $score = 3 }
        if ($n.ToLower().Contains($target.ToLower())) { $score += 1 }
        if ($score -gt $bestScore) {
            $bestScore = $score
            $chosen = $it
        }
    }

    if (-not $chosen) {
        try { [System.Windows.Forms.SendKeys]::SendWait("{ESC}") } catch {}
        Start-Sleep -Milliseconds 150
        return @{ ok = $false; model = $current; switched = $false; error = "Model option '$target' not found or disabled in selector popup" }
    }

    $invoked = $false
    $selPat = $null
    $invPat = $null
    if ($chosen.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$selPat)) {
        try { $selPat.Select(); $invoked = $true } catch {}
    }
    if (-not $invoked -and $chosen.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$invPat)) {
        try { $invPat.Invoke(); $invoked = $true } catch {}
    }
    if (-not $invoked) {
        $rect = Safe-RectObj $chosen.Current.BoundingRectangle
        if ($rect -and $rect.w -gt 0 -and $rect.h -gt 0) {
            [GeminiWin32]::LeftClick($rect.x + [int]($rect.w / 2), $rect.y + [int]($rect.h / 2))
            $invoked = $true
        }
    }
    Start-Sleep -Milliseconds 450

    $after = (Get-ModeAndModel $root).model
    if ($after -and $after.ToLower().Contains($target.ToLower())) {
        return @{ ok = $true; model = $after; switched = $true; error = "" }
    }
    try { [System.Windows.Forms.SendKeys]::SendWait("{ESC}") } catch {}
    Start-Sleep -Milliseconds 150
    $after = (Get-ModeAndModel $root).model
    if ($after -and $after.ToLower().Contains($target.ToLower())) {
        return @{ ok = $true; model = $after; switched = $true; error = "" }
    }
    return @{ ok = $false; model = $after; switched = $false; error = "Clicked '$($chosen.Current.Name)' but active model remained '$after'" }
}

function Get-DocumentText($root) {
    if ($null -eq $root) { return "" }
    $pat = $null
    if ($root.TryGetCurrentPattern([System.Windows.Automation.TextPattern]::Pattern, [ref]$pat)) {
        try {
            return [string]$pat.DocumentRange.GetText(-1)
        } catch {}
    }
    return ""
}

function Get-IsGenerating($root) {
    if ($null -eq $root) { return $false }
    $stopNames = @("停止生成", "停止", "取消任务", "Stop generating", "Stop response", "Stop")
    $btns = $root.FindAll(
        [System.Windows.Automation.TreeScope]::Descendants,
        (New-Object System.Windows.Automation.PropertyCondition(
            [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
            [System.Windows.Automation.ControlType]::Button
        ))
    )
    foreach ($b in $btns) {
        $n = $b.Current.Name
        if (-not $n) { continue }
        foreach ($sn in $stopNames) {
            if ($n -eq $sn -or ($sn.Length -ge 2 -and $n -like "*$sn*" -and $n -notlike "*语音*")) {
                return @{ generating = $true; stop_button = $n }
            }
        }
    }
    return @{ generating = $false; stop_button = "" }
}

function Extract-ReplyFromText([string]$fullText, [string]$promptText) {
    if (-not $fullText) { return "" }
    $norm = ($fullText -replace "`r`n", "`n" -replace "`r", "`n" -replace [string][char]0xFFFC, "")
    $tail = $norm
    if ($promptText) {
        $needle = $promptText.Trim()
        if ($needle.Length -gt 0) {
            $idx = $norm.LastIndexOf($needle)
            if ($idx -ge 0) {
                $tail = $norm.Substring($idx + $needle.Length)
            } elseif ($needle.Length -gt 16) {
                $short = $needle.Substring(0, 16)
                $idx = $norm.LastIndexOf($short)
                if ($idx -ge 0) {
                    $tail = $norm.Substring($idx + $short.Length)
                }
            }
        }
    }

    # Prefer slicing cleanly from the assistant turn marker ("Gemini 说" / "Gemini said")
    $saidMatch = [regex]::Matches($tail, "(?m)^(Gemini 说|Gemini said)\s*$")
    if ($saidMatch.Count -gt 0) {
        $m = $saidMatch[$saidMatch.Count - 1]
        $tail = $tail.Substring($m.Index + $m.Length)
    }

    # Truncate at trailing message action bar / composer chrome
    $endMatch = [regex]::Match($tail, "(?m)^(答得好|答得不好|Good response|Bad response|显示更多选项|上传和工具|接着提问|Gemini 是一款 AI 工具|Gemini is AI)")
    if ($endMatch.Success) {
        $tail = $tail.Substring(0, $endMatch.Index)
    }

    $lines = $tail -split "`n" | ForEach-Object { $_.Trim() } | Where-Object { $_ -ne "" }
    $noiseExact = @(
        "Gemini", "对话", "任务", "描述任务", "为 Gemini 输入提示",
        "文件夹", "共享屏幕", "上传和工具", "语音输入", "开启临时对话",
        "Try your new agent", "Let's get started", "Gemini 说", "Gemini said",
        "打开模式选择器", "打开边栏", "Helium", "Neon", "Carbon", "Flash", "Pro",
        "显示思路", "隐藏思路", "Show thinking", "Hide thinking",
        "复制提示", "修改", "复制", "完成", "已选中", "日常帮助", "更深入的分析", "代码和复杂工作",
        "打开对话操作菜单。"
    )
    $filtered = New-Object System.Collections.Generic.List[string]
    foreach ($ln in $lines) {
        if ($noiseExact -contains $ln) { continue }
        if ($ln -match "^(打开模式选择器|Gemini 是 AI|Gemini 是一款|Gemini is AI|Google 账号|语音输入)") { continue }
        $filtered.Add($ln)
    }
    return ($filtered -join "`n").Trim()
}

$proc = Get-GeminiProcess
if (-not $proc) {
    Write-JsonResult ([ordered]@{
        ok = $false
        running = $false
        error = "Gemini desktop process with main window not found"
    })
    exit 1
}
$hWnd = $proc.MainWindowHandle

if ($Action -eq "status") {
    $isMin = [GeminiWin32]::IsIconic($hWnd)
    $isFg = ([GeminiWin32]::GetForegroundWindow() -eq $hWnd)
    $winEl = [System.Windows.Automation.AutomationElement]::FromHandle($hWnd)
    $desc = $winEl.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    $root = $winEl.FindFirst(
        [System.Windows.Automation.TreeScope]::Descendants,
        (New-Object System.Windows.Automation.PropertyCondition(
            [System.Windows.Automation.AutomationElement]::AutomationIdProperty,
            "RootWebArea"
        ))
    )
    $mm = Get-ModeAndModel $root
    Write-JsonResult ([ordered]@{
        ok = $true
        running = $true
        pid = $proc.Id
        minimized = $isMin
        foreground = $isFg
        uia_count = $desc.Count
        mode = $mm.mode
        model = $mm.model
        window_rect = Get-WindowRectObj $hWnd
    })
    exit 0
}

if ($Action -eq "inspect") {
    $prevFg = [GeminiWin32]::GetForegroundWindow()
    $wasMin = [GeminiWin32]::IsIconic($hWnd)
    $ctx = Restore-GeminiAndGetRoot $hWnd
    $root = $ctx.Root
    $items = New-Object System.Collections.Generic.List[object]
    $searchRoot = if ($root) { $root } else { $ctx.Win }
    $desc = $searchRoot.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    foreach ($d in $desc) {
        $c = $d.Current
        if (-not $c.Name -and -not $c.AutomationId) { continue }
        $pats = ($d.GetSupportedPatterns() | ForEach-Object { $_.ProgrammaticName -replace "PatternIdentifiers\.Pattern", "" }) -join ","
        $items.Add([ordered]@{
            type = ($c.ControlType.ProgrammaticName -replace "ControlType\.", "")
            id = $c.AutomationId
            name = $c.Name
            rect = Safe-RectObj $c.BoundingRectangle
            pats = $pats
        })
    }
    $shot = Save-WindowScreenshot $hWnd $ScreenshotPath
    $docText = Get-DocumentText $root
    if ($wasMin -and -not $KeepOpen) {
        Restore-PreviousFocus $hWnd $prevFg | Out-Null
    }
    Write-JsonResult ([ordered]@{
        ok = $true
        action = "inspect"
        uia_count = $desc.Count
        element_count = $items.Count
        elements = $items
        text_preview = if ($docText.Length -gt 2000) { $docText.Substring(0, 2000) } else { $docText }
        text_len = $docText.Length
        screenshot = $shot
    })
    exit 0
}

if ($Action -eq "read") {
    $prevFg = [GeminiWin32]::GetForegroundWindow()
    $wasMin = [GeminiWin32]::IsIconic($hWnd)
    $ctx = Restore-GeminiAndGetRoot $hWnd
    $root = $ctx.Root
    $mm = Get-ModeAndModel $root
    $gen = Get-IsGenerating $root
    $docText = Get-DocumentText $root
    $shot = Save-WindowScreenshot $hWnd $ScreenshotPath
    $minAfter = if ($wasMin -and -not $KeepOpen) { Restore-PreviousFocus $hWnd $prevFg } else { [GeminiWin32]::IsIconic($hWnd) }
    Write-JsonResult ([ordered]@{
        ok = $true
        action = "read"
        mode = $mm.mode
        model = $mm.model
        generating = $gen.generating
        stop_button = $gen.stop_button
        text_len = $docText.Length
        text = $docText
        screenshot = $shot
        minimized_after = $minAfter
    })
    exit 0
}

if ($Action -eq "scheduled") {
    $prevFg = [GeminiWin32]::GetForegroundWindow()
    $wasMin = [GeminiWin32]::IsIconic($hWnd)
    $ctx = Restore-GeminiAndGetRoot $hWnd
    $root = $ctx.Root
    if (-not $root) {
        Write-JsonResult ([ordered]@{ ok = $false; error = "RootWebArea not available" })
        exit 1
    }
    $schedLink = Find-ByControlAndNames $root ([System.Windows.Automation.ControlType]::Hyperlink) @("已安排", "Scheduled")
    if (-not $schedLink) {
        if ($wasMin -and -not $KeepOpen) { Restore-PreviousFocus $hWnd $prevFg | Out-Null }
        Write-JsonResult ([ordered]@{ ok = $false; error = "Scheduled hyperlink not found" })
        exit 1
    }
    Invoke-Element $schedLink $hWnd | Out-Null
    Start-Sleep -Milliseconds 1200
    $docText = Get-DocumentText $root
    $shot = Save-WindowScreenshot $hWnd $ScreenshotPath
    $minAfter = if ($wasMin -and -not $KeepOpen) { Restore-PreviousFocus $hWnd $prevFg } else { [GeminiWin32]::IsIconic($hWnd) }
    Write-JsonResult ([ordered]@{
        ok = $true
        action = "scheduled"
        text = $docText
        screenshot = $shot
        minimized_after = $minAfter
    })
    exit 0
}

if ($Action -eq "send") {
    $prompt = ""
    if ($PromptFile -and (Test-Path $PromptFile)) {
        $prompt = [System.IO.File]::ReadAllText($PromptFile, [System.Text.Encoding]::UTF8)
    } elseif ($PromptBase64) {
        $bytes = [System.Convert]::FromBase64String($PromptBase64)
        $prompt = [System.Text.Encoding]::UTF8.GetString($bytes)
    }
    if (-not $prompt -or -not $prompt.Trim()) {
        Write-JsonResult ([ordered]@{ ok = $false; error = "Empty prompt" })
        exit 2
    }

    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    $prevFg = [GeminiWin32]::GetForegroundWindow()
    $ctx = Restore-GeminiAndGetRoot $hWnd
    $root = $ctx.Root
    if (-not $root) {
        Restore-PreviousFocus $hWnd $prevFg -KeepOpenFlag:$KeepOpen | Out-Null
        Write-JsonResult ([ordered]@{ ok = $false; error = "RootWebArea not available after restore" })
        exit 1
    }

    if ($New) {
        $newLink = Find-ByControlAndNames $root ([System.Windows.Automation.ControlType]::Hyperlink) @("发起新对话", "New chat", "New conversation")
        if ($newLink) {
            Invoke-Element $newLink $hWnd | Out-Null
            Start-Sleep -Milliseconds 700
            # Re-fetch RootWebArea if Angular re-rendered
            $ctx = Restore-GeminiAndGetRoot $hWnd
            $root = $ctx.Root
        }
    }

    # Ensure Task Mode is ON
    $taskBtn = Find-ByControlAndNames $root ([System.Windows.Automation.ControlType]::Button) @("任务", "Task", "Tasks")
    $modeAfter = "unknown"
    if ($taskBtn) {
        $tp = $null
        if ($taskBtn.TryGetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern, [ref]$tp)) {
            if ($tp.Current.ToggleState -ne [System.Windows.Automation.ToggleState]::On) {
                $tp.Toggle()
                Start-Sleep -Milliseconds 350
            }
            if ($tp.Current.ToggleState -eq [System.Windows.Automation.ToggleState]::On) {
                $modeAfter = "task"
            }
        } else {
            Invoke-Element $taskBtn $hWnd | Out-Null
            Start-Sleep -Milliseconds 350
            $modeAfter = "task"
        }
    } else {
        Restore-PreviousFocus $hWnd $prevFg -KeepOpenFlag:$KeepOpen | Out-Null
        Write-JsonResult ([ordered]@{ ok = $false; error = "Task mode toggle button not found" })
        exit 1
    }

    # Ensure desired model is selected (default: Neon)
    $modelSel = Select-GeminiModel $ctx.Win $root $hWnd $Model
    if (-not $modelSel.ok) {
        Restore-PreviousFocus $hWnd $prevFg -KeepOpenFlag:$KeepOpen | Out-Null
        Write-JsonResult ([ordered]@{
            ok = $false
            action = "send"
            mode = $modeAfter
            model = $modelSel.model
            error = $modelSel.error
        })
        exit 1
    }
    $modelAfter = $modelSel.model

    # Capture baseline text before sending
    $baselineText = Get-DocumentText $root

    # Locate prompt Edit box
    $edit = Find-ByControlAndNames $root ([System.Windows.Automation.ControlType]::Edit) @("为 Gemini 输入提示", "Enter a prompt", "描述任务", "Describe task")
    if (-not $edit) {
        $edit = $root.FindFirst(
            [System.Windows.Automation.TreeScope]::Descendants,
            (New-Object System.Windows.Automation.PropertyCondition(
                [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
                [System.Windows.Automation.ControlType]::Edit
            ))
        )
    }
    if (-not $edit) {
        Restore-PreviousFocus $hWnd $prevFg -KeepOpenFlag:$KeepOpen | Out-Null
        Write-JsonResult ([ordered]@{ ok = $false; error = "Prompt input Edit element not found" })
        exit 1
    }

    # Focus input box, paste via clipboard (UTF-8 safe for Chinese), submit with Enter or Send button
    $hadClipboardText = $false
    $savedClipboardText = ""
    try {
        if ([System.Windows.Forms.Clipboard]::ContainsText()) {
            $hadClipboardText = $true
            $savedClipboardText = [System.Windows.Forms.Clipboard]::GetText()
        }
    } catch {}

    try {
        [System.Windows.Forms.Clipboard]::SetText($prompt)
        try { $edit.SetFocus() } catch {}
        $editRect = Safe-RectObj $edit.Current.BoundingRectangle
        if ($editRect -and $editRect.w -gt 0 -and $editRect.h -gt 0) {
            [GeminiWin32]::LeftClick($editRect.x + [Math]::Min(60, [int]($editRect.w / 2)), $editRect.y + [int]($editRect.h / 2))
        }
        Start-Sleep -Milliseconds 150
        [System.Windows.Forms.SendKeys]::SendWait("^a")
        Start-Sleep -Milliseconds 80
        [System.Windows.Forms.SendKeys]::SendWait("^v")
        Start-Sleep -Milliseconds 300

        # Try explicit Send button if present, else Enter
        $sendBtn = Find-ByControlAndNames $root ([System.Windows.Automation.ControlType]::Button) @("发送", "提交", "Send message", "Send")
        $submittedBy = "enter"
        if ($sendBtn -and $sendBtn.Current.IsEnabled) {
            if (Invoke-Element $sendBtn $hWnd) {
                $submittedBy = "button:" + $sendBtn.Current.Name
            } else {
                [System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
            }
        } else {
            [System.Windows.Forms.SendKeys]::SendWait("{ENTER}")
        }
        Start-Sleep -Milliseconds 500
    } finally {
        try {
            if ($hadClipboardText) {
                [System.Windows.Forms.Clipboard]::SetText($savedClipboardText)
            }
        } catch {}
    }

    $shotAfterSend = $null
    if (-not $Wait -and $ScreenshotPath) {
        $shotAfterSend = Save-WindowScreenshot $hWnd $ScreenshotPath
    }

    $minAfter = Restore-PreviousFocus $hWnd $prevFg -KeepOpenFlag:$KeepOpen

    if (-not $Wait) {
        $sw.Stop()
        Write-JsonResult ([ordered]@{
            ok = $true
            action = "send"
            mode = $modeAfter
            model = $modelAfter
            submitted_by = $submittedBy
            prompt = $prompt
            elapsed_sec = [Math]::Round($sw.Elapsed.TotalSeconds, 2)
            minimized_after = $minAfter
            screenshot = $shotAfterSend
        })
        exit 0
    }

    # Wait loop: first try polling UIA while minimized; if stale for >3s, briefly restore with SW_SHOWNOACTIVATE to refresh
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSec)
    $started = $false
    $lastText = $baselineText
    $stableSince = $null
    $finalText = ""
    $stopSeen = $false
    $polls = 0
    $didPokeRestore = $false

    while ([DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Milliseconds 1000
        $polls++

        $rootNow = $null
        try {
            $winNow = [System.Windows.Automation.AutomationElement]::FromHandle($hWnd)
            $rootNow = $winNow.FindFirst(
                [System.Windows.Automation.TreeScope]::Descendants,
                (New-Object System.Windows.Automation.PropertyCondition(
                    [System.Windows.Automation.AutomationElement]::AutomationIdProperty,
                    "RootWebArea"
                ))
            )
        } catch {}

        $curText = if ($rootNow) { Get-DocumentText $rootNow } else { "" }
        $gen = if ($rootNow) { Get-IsGenerating $rootNow } else { @{ generating = $false; stop_button = "" } }

        # If minimized and text hasn't moved after 4 polls, briefly show without activating to nudge Electron UIA
        if ($minAfter -and -not $started -and $polls -ge 4 -and -not $didPokeRestore -and ($curText -eq $baselineText -or $curText.Length -eq 0)) {
            $didPokeRestore = $true
            [GeminiWin32]::ShowWindow($hWnd, [GeminiWin32]::SW_SHOWNOACTIVATE) | Out-Null
            Start-Sleep -Milliseconds 400
            continue
        }

        if ($gen.generating) {
            $started = $true
            $stopSeen = $true
            $stableSince = $null
            $lastText = $curText
            continue
        }

        $candidateReply = Extract-ReplyFromText $curText $prompt
        if ($curText -ne $baselineText -and $candidateReply.Length -gt 0) {
            $started = $true
        }

        if ($started) {
            if ($curText -ne $lastText) {
                $lastText = $curText
                $stableSince = [DateTime]::UtcNow
            } else {
                if ($null -eq $stableSince) {
                    $stableSince = [DateTime]::UtcNow
                }
                $stableSec = ([DateTime]::UtcNow - $stableSince).TotalSeconds
                if ($stableSec -ge 3.0) {
                    $finalText = $curText
                    break
                }
            }
        }
    }

    if (-not $finalText) {
        $finalText = $lastText
    }
    $shotFinal = $null
    if ($ScreenshotPath) {
        if ([GeminiWin32]::IsIconic($hWnd)) {
            [GeminiWin32]::ShowWindow($hWnd, [GeminiWin32]::SW_SHOWNOACTIVATE) | Out-Null
            Start-Sleep -Milliseconds 300
        }
        $shotFinal = Save-WindowScreenshot $hWnd $ScreenshotPath
    }
    if (-not $KeepOpen) {
        $minAfter = Restore-PreviousFocus $hWnd $prevFg
    }

    $reply = Extract-ReplyFromText $finalText $prompt
    $sw.Stop()
    $timedOut = -not $started -or ($reply.Length -eq 0)
    Write-JsonResult ([ordered]@{
        ok = (-not $timedOut)
        action = "send"
        mode = $modeAfter
        model = $modelAfter
        submitted_by = $submittedBy
        timed_out = $timedOut
        stop_button_seen = $stopSeen
        polls = $polls
        prompt = $prompt
        response = $reply
        raw_text_len = $finalText.Length
        raw_text_tail = if ($finalText.Length -gt 1200) { $finalText.Substring($finalText.Length - 1200) } else { $finalText }
        elapsed_sec = [Math]::Round($sw.Elapsed.TotalSeconds, 2)
        minimized_after = $minAfter
        screenshot = $shotFinal
    })
    if ($timedOut) { exit 1 }
    exit 0
}
