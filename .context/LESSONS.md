# allen-agent-brain — Lessons Learned

> Updated after every correction from the user. Read at session start.
> Diagnostic test for every rule: "Would removing this line cause a specific mistake?"
> If the answer is no, the rule is noise — delete it.

Entry format:

```markdown
## [YYYY-MM-DD] Short title

**Mistake:** what went wrong, one sentence — the class of error, not the symptom.
**Rule:** the specific behaviour that prevents recurrence.
**Context:** where this applies (paths, layers, situations).
```

---

## [bootstrap] 未经验证就标记完成

**Mistake:** 在输出/行为未经证实前就把任务标记为完成，导致返工。
**Rule:** 没有具体验证步骤（测试运行、diff 检查、约束检查或用户明确确认）之前，绝不把任务标记为完成；结论要引用刚才实际运行的命令结果。
**Context:** 所有层（本仓库用 `python3 -m unittest discover -s tests -v`、`./bin/brain doctor`、`./bin/brain status`）。

## [2026-12-23] VS Code 接力必须原窗口右侧栏并自动发送

**Mistake:** 实现 VS Code failover 时只用了官方 URI 打开编辑器标签页并只预填 prompt，随后又用 code -r 可能打开/误用其他窗口，没有按用户预期在原 VS Code 窗口的右侧 Claude Code 侧边栏自动发送。
**Rule:** VS Code failover 先按项目目录名聚焦原窗口（不 code -r/不新开窗口），用 helper 扩展调 claude-vscode.sidebar.open({prompt}) 在 Secondary Side Bar 预填，再向同一窗口发 Ctrl+Enter；实测截图和 webview io_message 日志后再汇报。
**Context:** brain/quota.py _launch_vscode + contrib/vscode/agent-brain-failover；任何 VS Code UI 接力改动

## [2026-12-24] 新会话交接直接读项目 .context，不读状态目录/全局 brain

**Mistake:** 切换后的新会话首条指令指向 ~/.local/state/agent-brain/failover/prompt-*.md，且提示把全局 allen-agent-brain/.context/PROJECT_STATE.md 列在项目交接之前，导致 agent 不去先读项目交接文件。
**Rule:** 新会话首条指令必须直接以项目 .context/PROJECT_STATE.md 为第一来源；有项目时不列全局 brain PROJECT_STATE.md，也不把状态目录 prompt 文件当交接；prompt 文件只做日志/排障。
**Context:** brain/quota.py build_direct_instruction/build_resume_prompt 与 brain/switch.py build_switch_prompt/launch

## [2026-12-24] VS Code 自动发送必须等 webview 加载并重新聚焦侧栏

**Mistake:** helper 固定等 1.2s 并调用 claude-vscode.focus，在 webview 尚未 attach 或失焦时写 ready，submit 的 Ctrl+Enter 丢失，预填 prompt 停在输入框未发出。
**Rule:** sidebar.open 后再等 webview 加载，连续两次聚焦 claudeVSCodeSidebarSecondary.focus（回退 claudeVSCodeSidebar.focus）并延迟后写 ready；必须实测看到 io_message 才算自动发送验证通过。
**Context:** contrib/vscode/agent-brain-failover/extension.js 与 brain/quota.py _launch_vscode submit 流程

## [2026-12-24] 宿主环境检测不能匹配 agent 自身二进制路径子串

**Mistake:** detect_origin 用子串 .vscode-server 判断 VS Code，而 ~/.local/bin/claude 常 exec ~/.vscode-server/extensions/.../claude，导致独立终端会话被误判为 origin=vscode，切换被送进 VS Code 侧栏。
**Rule:** 判断进程来源/宿主时只匹配宿主自身角色进程（extensionHost/ptyHost/server-main.js/shellIntegration/wslServer/code-server 边界），并把 agent CLI 自身路径纳入反例测试；终端会话切换应经 brain agent-run 在当前终端原地重启，不弹新窗口。
**Context:** brain/quota.py detect_origin、brain/switch.py 切换路由、tests/test_brain.py 的 _cmdline_is_vscode 与 terminal switch 端到端测试
