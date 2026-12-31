# 项目交接细则

## 定位主项目和执行工作树

同一 Git 仓库有多个工作树时，默认在主工作树对应的 Codex 主项目开会话，在任务指定的工作树执行。无需逐个把工作树添加为 Codex 项目，也无需仅因两处路径不同再次确认。

1. 按用户要求和已有任务关联核对执行工作树的 Git 根目录、分支及未提交改动。用 `git worktree list --porcelain` 确认主工作树和执行工作树属于同一仓库。同名目录、独立克隆和嵌套仓库不能互代。
2. 用桌面工具 `list_projects` 实时查项目，以 WSL 主机和主工作树的规范化绝对路径唯一匹配 Codex 主项目，取本次返回的 `projectId`。找不到唯一匹配时说明具体路径和缺口，列表不完整时不推断项目未添加。

在工具内解析返回值并筛选，只输出匹配结果。下例的 `hostId` 为已核实的 WSL 主机标识，`mainRoot` 为在该主机用 `realpath` 核实的主工作树根目录。项目路径若含别名，先在同一主机核实实际路径。仅在唯一匹配且有有效 ID 时继续。

```js
const raw = await tools.codex_app__list_projects({})
const data = typeof raw === "string" ? JSON.parse(raw) : raw
if (!Array.isArray(data?.projects)) throw new Error("无法识别项目列表")
const matches = data.projects.filter(p => p?.hostId === hostId &&
  typeof p.path === "string" && p.path.replace(/\/+$/, "") === mainRoot)
const id = matches.length === 1 ? matches[0].projectId : null
text({ count: matches.length, projectId: typeof id === "string" && id.trim() ? id : null,
  incomplete: data.codexProjectsIncomplete })
```

## 创建执行会话

重复指令或创建结果不明时先查本次交接记录和目标会话，避免重复启动。

用桌面工具 `create_thread`，目标选 `project` 和匹配的 `projectId`，使用 `environment.type=local`。已有独立工作树时，在首条消息写明执行工作树的绝对路径和目标分支，要求从第一条命令起显式指定该工作目录，在其中读取项目规则、接续任务、开发和验证。保留主工作树及其他工作树的分支和改动。

标题含业务名、已有需求号和主题。首条消息直接要求按已授权范围实施，先核对目标仓库的项目规则、版本、改动和调用链。传递目标、职责与排除项、有效决定及理由、仍适用的协作约束、当前问题与待决事项、验收与验证要求、必要的知识条目和代码路径。

接续已有任务时，附上任务 ID、下一步和适用的 Spec 版本，正文由执行会话按需读取。历史技能调用不自动恢复。注明本次授权和限制，保留 E2E 须先明确确认等要求。只传必要上下文，不复制整段会话。由执行会话开发、验证、汇报并按规则维护知识。

## 确认交接结果

确认创建成功后在讨论会话返回实际项目、执行工作树、会话链接或 ID 和交接范围，避免两处同时实施。创建成功仅代表已交接。核对执行位置时看命令的实际工作目录，不能仅凭会话所属项目判断。另向已有会话发送消息需用户明确授权。

## 无法完成交接

桌面工具不可用、目标缺失或创建失败时，保留已确认的讨论结论，提供可直接用在目标 WSL 项目新会话的交接消息。不要另起 Codex 进程、改用无项目会话或在讨论目录开发。
