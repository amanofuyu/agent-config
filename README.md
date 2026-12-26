# 个人 Agent 配置

管理个人全局规则与技能，适用于不同项目和工作环境。

## 协作目标

随着 AI 能力提高，逐步将工作交给 AI，同时控制交付范围、质量和长期复杂度。人始终保有独立判断和最终决定权。

### 双向 Harness

人和 AI 都有注意力、上下文和判断上的局限，工作也可能随时中断。双方通过提供信息、约束和反馈，帮助彼此可靠地完成工作。

- 人帮助 AI 明确目标、业务知识、约束和判断标准。
- AI 帮助人恢复上下文、查证事实、发现遗漏和累计偏差，判断何时值得继续、何时可以收尾。

双方都可以提出异议。优先交换足以支持当前判断和行动的信息，保留深入查阅的入口。

### 人机分工

| 人负责 | AI 负责 |
| --- | --- |
| 目标、范围与优先级 | 梳理需求，查明事实和歧义 |
| 业务契约和验收标准 | 推演场景，提供反例与验证依据 |
| 架构、关键设计和风险取舍 | 调研、提出方案、说明影响与成本 |
| 实际体验和最终验收 | 在授权内实施、验证、审查和修正 |

技术人员应掌握模块职责、数据流、状态归属和依赖关系，按需深入关键机制与代码。

优先让人直接完成容易且可靠的判断。AI 提供必要的结果和依据，避免为替代简单判断引入复杂流程、脚本和维护成本。

### 逐步放权

根据实际协作体验调整分工。重复出现、标准明确、AI 能够可靠完成的工作，可以逐步委托给 AI。效果不符合预期时，调整或收回委托。

多次局部调整即使分别合理，也可能累计改变系统设计和维护成本。AI 应及时说明整体变化，由人决定是否接受。

保留能减少重复劳动、改善判断或帮助恢复上下文的规则。删减收益不足的流程和自动化，不为假设中的需求提前增加机制。

## 配置分工

[全局规则](global/AGENTS.md) 约定跨项目协作、授权、记录和验证边界。项目维护自己的业务知识、架构、工程约束和验收要求。每项技能独立提供一种工作方法。

## 使用方式

平时直接描述需求，例如「先分析国内用户遇到的问题」「按刚才确认的方案实施」「只审查这次改动，不要修复」。AI 可以直接完成工作，或按需使用允许自动调用的技能。是否可以写入、实施或分派，按用户要求和实际操作分别判断。

不知道从哪开始时，只需记住一个入口。例如 `$dev-workflow 我想重新讨论产品定位和一期范围，该从哪里开始？` 它会结合目标推荐工作方式。已有明确方向时可以跳过指引。

### 用户手动调用

在消息中选择相应的 `$技能名`。每个入口都可单独使用，无需按顺序走完。手动技能在 `agents/openai.yaml` 中设置 `policy.allow_implicit_invocation: false`。AI 可以推荐这些入口，不会因提及、任务阶段或历史调用而自动启动。

| 入口 | 适合的目标 |
| --- | --- |
| [`$dev-workflow`](skills/dev-workflow/SKILL.md) | 选择工作方式，判断哪些步骤可以省略 |
| [`$wayfinder`](skills/wayfinder/SKILL.md) | 探索需求，理清方向、范围和决定之间的依赖 |
| [`$grill`](skills/grill/SKILL.md) | 围绕一个具体方案进行多轮深入访谈 |
| [`$to-spec`](skills/to-spec/SKILL.md) | 将确认的决定整理为正式 Spec 或按授权修订 |
| [`$to-tickets`](skills/to-tickets/SKILL.md) | 从有效 Spec 拆出可独立验证的交付项 |
| [`$implement`](skills/implement/SKILL.md) | 系统地实施、集成并验证已确认的方案 |
| [`$retro`](skills/retro/SKILL.md) | 复盘协作过程、问题来源和上下文使用 |
| [`$review-agent-rules`](skills/review-agent-rules/SKILL.md) | 审查全局规则、项目约定和技能配置 |

以下第三方技能也由用户手动调用。仓库记录[安装源](third-party/sources.json)和[个人配置](third-party/)，技能本体安装到本地的 `vendor/`。

| 入口 | 菜单显示名 |
| --- | --- |
| [`$emil-design-eng`](third-party/emil-design-eng/openai.yaml) | 【手动】Emil Design Eng |
| [`$frontend-design`](third-party/frontend-design/openai.yaml) | 【手动】Frontend Design |
| [`$impeccable`](third-party/impeccable/openai.yaml) | 【手动】Impeccable |
| [`$ui-ux-pro-max`](third-party/ui-ux-pro-max/openai.yaml) | 【手动】UI UX Pro Max |
| [`$web-design-guidelines`](third-party/web-design-guidelines/openai.yaml) | 【手动】Web Design Guidelines |

### AI 按需使用

这些技能也可由用户点名。触发条件见各自的 `SKILL.md`。

| 技能 | 使用时机 |
| --- | --- |
| [grilling](skills/grilling/SKILL.md) | 当前有一项具体取舍需要澄清，普通问答不展开访谈 |
| [domain-modeling](skills/domain-modeling/SKILL.md) | 术语、状态或职责歧义会改变行为 |
| [prototype](skills/prototype/SKILL.md) | 需要体验或测量才能做决定，实验单独核对授权 |
| [behavior-testing](skills/behavior-testing/SKILL.md) | 选择验证入口、设计行为测试或验证回归 |
| [diagnosing-bugs](skills/diagnosing-bugs/SKILL.md) | 定位故障并核实修复效果 |
| [code-review](skills/code-review/SKILL.md) | 用户要求代码审查或风险需要专项检查 |
| [task-context](skills/task-context/SKILL.md) | 定位和管理任务、进度及跨会话接续 |
| [knowledge-base](skills/knowledge-base/SKILL.md) | 查阅参考资料和历史依据，维护个人长期知识 |
| [find-skills](skills/find-skills/SKILL.md) | 用户明确想查找、比较、安装技能或扩充能力 |

### 任务上下文

按需创建任务。没有任务也能讨论、设计、实施和审查。

- `把刚才确定的需求创建为任务 R-12。`
- `把开发部分拆成子任务。`
- `继续处理 R-12，先看看进度。`
- `R-12 验收通过，标记完成。`

可靠定位已有任务后，在写入限制内维护进度、有效决定和证据入口。接续时恢复工作内容和有效约束，旧记录中的流程名称仅供回顾。子任务独立核对契约和授权，不继承技能调用。

子任务在父任务中计为一项，用户确认完成后计入已完成数。进度表示完成项数，不估算工时。

任务记录保存在当前 WSL 用户的 `~/.local/share/agent-tasks/`，不进入配置或业务仓库，不自动跨设备同步。未创建任务时，跨会话恢复依赖可用的会话上下文。

具体操作、授权和状态管理见 [task-context](skills/task-context/SKILL.md)。

### 个人工作知识库

工作中按需检索，主动维护已核实且值得复用的知识。也可以直接说「查一下这个项目之前为什么这样设计」「把这次排查的根因和适用条件记下来」或「这次不要记录」。

知识库存放在独立的本地 Git 仓库 `~/knowledge-base/`。从 `INDEX.md` 进入，写入遵循库内 `AGENTS.md`。安装脚本只安装技能，知识数据由本机单独管理，不随配置仓库同步。

## 安装与检查

在 WSL 中使用 Bash、Git 和 Python 3.9 及以上版本。首次安装第三方技能需要访问 GitHub。

```bash
cd ~/projects/agent-config
./scripts/install.sh
./scripts/check.sh
```

不传名称时，安装和检查覆盖全局规则、个人技能和清单中的所有第三方技能。检查只读，可离线运行。已有安装会复用，缺失的软链接可通过再次安装补齐。同名文件、目录或指向其他位置的链接会阻止操作，请先核对并备份移走。

通过路径检查后，脚本先链接全局规则和个人技能，再逐个安装第三方技能。下载失败时保留已完成的安装，解决问题后重跑即可。`skills/` 下的隐藏目录会被忽略。

| 仓库里的源文件或目录 | 软链接位置 |
| --- | --- |
| `global/AGENTS.md` | `~/.codex/AGENTS.md` |
| `global/references/{feishu,flowchart}.md` | `~/.codex/references/` 下的同名文件 |
| `skills/<技能名>/` | `~/.agents/skills/<技能名>` |
| `vendor/<第三方技能名>/` | `~/.agents/skills/<第三方技能名>` |
| `third-party/<第三方技能名>/openai.yaml` | `vendor/<第三方技能名>/agents/openai.yaml` |

安装后请保留仓库位置。编辑源文件无需重新安装。新增个人技能时，将包含 `SKILL.md` 的完整目录放入 `skills/`，再运行安装和检查命令。

### 单独管理第三方技能

三个命令都接受一个或多个第三方技能名。以 `frontend-design` 为例。

```bash
./scripts/install.sh frontend-design
./scripts/check.sh frontend-design
./scripts/remove.sh frontend-design
```

移除必须点名，会删除该技能的入口软链接和 `vendor/` 中的受管副本，保留安装源及个人配置。只要清单里还保留该技能，全量检查会提示未安装，下次全量安装会将它装回。增删清单、更新版本、迁移已有目录见[第三方技能管理](third-party/README.md)。

### 脚本测试

测试使用临时主目录和本地 Git 仓库，覆盖安装、检查、移除和任务管理，不访问 GitHub 或本机安装目录。

```bash
python3 -B -m unittest discover -s tests -v
```

系统技能、插件、凭据、会话、完整的 Codex 配置和项目规则不由本仓库管理。

## 回退

恢复第三方技能原目录前，先保留需要的本地改动，再用 `./scripts/remove.sh <技能名>` 移除受管副本，将备份目录复制回 `~/.agents/skills/<技能名>`。

以下步骤适用于全局规则和个人技能。

1. 恢复迁移前的版本时，从 `~/.local/state/agent-config/backups/<备份目录>/` 取文件。保留后续修改时，从当前仓库取文件。
2. 运行 `./scripts/check.sh`，核对链接指向和恢复来源。路径已改变时先保留现有内容。
3. 逐项使用 `unlink` 移除确认无误的软链接，目录链接末尾不加 `/`。使用 `cp -aTn` 将选定来源复制回原位置，再用 `diff -r` 比对。

核对完成前保留仓库和备份。
