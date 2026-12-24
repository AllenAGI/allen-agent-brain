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
