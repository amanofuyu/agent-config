# 飞书操作细则

开始飞书任务前读取；具体能力以 `/home/fuyu/projects/feishu-cli/README.md` 和当前工具定义为准。

- 默认使用该项目提供的 `feishu_docs` MCP（会话中通常为 `mcp__feishu_docs`）。Windows 端通过 WSL 的 `Ubuntu-22.04` 调用同一项目，WSL 端直接使用上述路径；用户明确指定其他方式时遵循用户要求。
- 正文使用 `feishu_doc_read`；定位块、格式与父子关系使用 `feishu_doc_blocks`。正文不展开内嵌电子表格，需继续用 Sheets 工具读取。
- 修改已有内容前先读取当前内容及版本号；修改或删除块时使用读取所得的块 ID 和版本号，传入工具要求的校验参数。版本冲突或部分成功后，先重新读取核对，再决定是否重试。
- 画板删除或整板替换前先读取画板，写入时传回 `nodesSnapshot`；协作者变更须核对目标成员、身份类型与角色。
- 授权异常先用 `feishu_auth_status` 检查，必要时用 `feishu_auth_user` 确认账号；不得输出应用密钥或令牌。
- 导入、导出、Wiki 迁入和幻灯片回滚等异步任务须查询最终状态，不能把任务创建成功当作完成。
