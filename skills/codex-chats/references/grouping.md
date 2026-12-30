# 检索与手动分组

## 按需求查找会话

1. 通过 `list_threads({mode:"history",source:"codex",hostId,archived:false,limit:50})` 查询，按 `nextCursor` 翻页覆盖指定范围。查归档时单独传 `archived:true`。Recents 和侧栏分组都不代表完整历史。按真实主机与会话 ID 去重，排除子代理和自动化会话。缺页、主机不可用或游标重复时标明结果不全。
2. 优先匹配业务简称和完整需求号，避免把 REQ-2557 和 REQ-25570 混为一项。结合标题、项目和交接线索查找旧标题或无编号会话，必要时用 `read_thread` 核实目标与范围。允许跨项目。仅同业务、同页面或顺带提及需求号不足以确定归属。按活跃时间筛选时核实实际对话时间，排除改名和挪组的影响。
3. 在答复中按需求汇总，列出标题、项目和必要的时间或定位信息。归属不明确的单列，不纳入批量操作。没有用户明确的侧栏操作指令时到此结束，保留现有分组、置顶和项目。

## 用户明确要求调整侧栏时

当前桌面端会把自定义组内的会话从 Recents 隐藏。建组或移入前说明影响。仅处理明确指定的组和成员，不随新会话或需求进度自动调整。

- 写前用 `list_threads({limit:1})` 的 `sections` 和 `pinnedThreads` 核对组 ID、成员、顺序及置顶项。WSL 的 `itemKeys` 可能显示为 `codex:thread:local:<id>`，用历史记录核实真实 `hostId`。保护未指定的手动组、置顶项和保留项。
- 先排除同名冲突。新组用 `create_sidebar_section`，默认名为「业务简称｜需求主题 · 需求号」，无编号省略后缀。用 `move_thread_to_sidebar_section` 传 `source:"codex"`、真实 `hostId`、`threadId` 和目标 `sectionId`，移出时用 `sectionId:null`。只移出指定成员时保留原组。
- 仅在用户明确撤销整个组且已核实全部内容均在范围内时，用 `delete_sidebar_section` 撤组，保留会话和项目。操作后回读侧栏和历史，核对成员、项目、置顶项及未涉及的分组。发现并发变化或失败时停止受影响操作并报告差异。
