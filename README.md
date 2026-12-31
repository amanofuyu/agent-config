# 个人 Agent 配置

管理个人全局规则、技能和 Codex 推理与上下文配置，适用于不同项目和工作环境。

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

### 技能菜单

菜单按用途分一层，格式为 `符号 分类 · 中文用途`。所有技能都可以用 `$技能名` 单独调用。更改菜单名或分类不会改变调用名。

| 符号 | 调用方式 | `policy.allow_implicit_invocation` | 配置示例 |
| --- | --- | --- | --- |
| ◇ | 仅用户主动调用，AI 可以推荐 | `false` | [`$impeccable`](third-party/impeccable/openai.yaml) |
| ◆ | AI 可按 `SKILL.md` 中的条件选用，用户也可点名 | `true` 或省略 | [`$grilling`](third-party/grilling/openai.yaml) |

提及技能、切换阶段或过去调用过，都不会自动启动手动技能。

每个技能的菜单信息只维护在自己的 `openai.yaml` 中。自有技能用 `skills/<技能名>/agents/openai.yaml`，外装技能用 `third-party/<技能名>/openai.yaml`。第三方技能的[安装源](third-party/sources.json)单独维护。

- `interface.display_name` 写菜单名。优先沿用已有分类，需要新分类时直接写在这里，无需另行登记。
- `interface.short_description` 写 `来源 · 原名｜选用场景`。来源填「自有」或「外装」，用一句话说明何时选用。
- 调整调用方式时，同时修改 `policy.allow_implicit_invocation` 和菜单符号。只改文案时保留原有策略和提示词。

Matt Pocock 的通用技能直接安装原版。需要适配本地环境时，保留上游方法和配套文档，在自有技能中维护差异。升级时可对照[版本、适配与旧入口迁移](third-party/README.md#matt-pocock-技能)和[六个技能的旧改写存档](docs/skill-customizations.md)。

### 任务上下文

按需创建任务。没有任务也能讨论、设计、实施和审查。

- `把刚才确定的需求创建为任务 R-12。`
- `把开发部分拆成子任务。`
- `继续处理 R-12，先看看进度。`
- `把这个任务关联到 GG Work 的 REQ-12 和 BUG-34。`
- `接续这个任务，检查关联的需求和 Bug 有哪些变化。`
- `R-12 验收通过，标记完成。`

可靠定位已有任务后，在写入限制内维护进度、有效决定和证据入口。接续时恢复工作内容和有效约束，旧记录中的流程名称仅供回顾。子任务独立核对契约和授权，不继承技能调用。

[GG Work 关联与核对](skills/task-context/references/commands.md#gg-work-关联与核对)按任务保存编号。查本地进度无需联网。接续时按需通过已安装的 `gg-work` 只读核对远端变化，任务操作不会修改远端状态或发送通知。

子任务在父任务中计为一项，用户确认完成后计入已完成数。进度表示完成项数，不估算工时。

任务记录保存在当前 WSL 用户的 `~/.local/share/agent-tasks/`，不进入配置或业务仓库，不自动跨设备同步。未创建任务时，跨会话恢复依赖可用的会话上下文。

具体操作、授权和状态管理见 [task-context](skills/task-context/SKILL.md)。

### 个人工作知识库

工作中按需检索，主动维护已核实且值得复用的知识。也可以直接说「查一下这个项目之前为什么这样设计」「把这次排查的根因和适用条件记下来」或「这次不要记录」。

知识库存放在独立的本地 Git 仓库 `~/knowledge-base/`。从 `INDEX.md` 进入，写入遵循库内 `AGENTS.md`。安装脚本会安装知识库技能，知识数据由本机单独管理，不随配置仓库同步。

## 安装与检查

在 WSL 中使用 Bash、Git 和 Python 3.9 及以上版本。全量安装和检查需要 [TOML Kit](https://pypi.org/project/tomlkit/)，可在所用 Python 环境中运行 `python3 -m pip install tomlkit==0.15.3`。检查技能还需要 PyYAML，Ubuntu 可安装 `python3-yaml`。脚本测试需要这两个库。首次全量安装前，确认 Git 可通过 HTTPS 读取[安装清单](third-party/sources.json)中的 GitHub 仓库，包括私有仓库。

```bash
cd ~/projects/agent-config
./scripts/install.sh
./scripts/check.sh
```

不传名称时，安装和检查覆盖 Codex 推理与上下文配置、全局规则、自有技能和清单中的所有外装技能。检查只读，可离线运行。它会核对配置值、软链接、`SKILL.md` 的 `name` 与目录名是否一致，以及菜单格式、来源和符号是否符合配置。

### Codex 推理与上下文配置

[global/codex.toml](global/codex.toml) 只管理 `~/.codex/config.toml` 中的以下五项。修改仓库里的值后，运行 `./scripts/install.sh` 同步，再用 `./scripts/check.sh` 核对。点名管理第三方技能时跳过 Codex 配置。

| 配置项 | 用途 |
| --- | --- |
| `model_reasoning_effort` | 主代理默认推理强度 |
| `plan_mode_reasoning_effort` | Plan 模式的推理强度 |
| `agents.default_subagent_reasoning_effort` | 子代理默认推理强度，写在 `[agents]` 表内 |
| `model_auto_compact_token_limit` | 触发自动压缩的上下文 token 数 |
| `tool_output_token_limit` | 单次工具输出写入会话历史的 token 预算 |

全量安装补齐缺失项，更新有差异的值，保留 `[agents]` 中的其他选项、自定义代理、其他个人配置、注释和文件权限。值一致时跳过写入。文件不存在时以 `0600` 权限创建。配置文件为软链接、TOML 无效或受管项类型不符时，脚本会停止并提示核对。全量检查只报告差异，不会改写文件。

### 全局规则与技能

已有安装会复用，缺失的软链接可通过再次安装补齐。同名文件、目录或指向其他位置的链接会阻止操作，请先核对并备份移走。

通过路径检查后，脚本先同步 Codex 推理与上下文配置，再链接全局规则和自有技能，最后逐个安装第三方技能。下载失败时保留已完成的安装，解决问题后重跑即可。`skills/` 下的隐藏目录会被忽略。

| 仓库里的源文件或目录 | 软链接位置 |
| --- | --- |
| `global/AGENTS.md` | `~/.codex/AGENTS.md` |
| `global/references/{feishu,flowchart}.md` | `~/.codex/references/` 下的同名文件 |
| `skills/<技能名>/` | `~/.agents/skills/<技能名>` |
| `vendor/<第三方技能名>/` | `~/.agents/skills/<第三方技能名>` |
| `third-party/<第三方技能名>/openai.yaml` | `vendor/<第三方技能名>/agents/openai.yaml` |

安装后请保留仓库位置。修改菜单后运行 `./scripts/check.sh` 即可，无需重新安装。新增自有技能时，将包含 `SKILL.md` 和 `agents/openai.yaml` 的完整目录放入 `skills/`，再运行安装和检查命令。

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

系统技能、插件、凭据、会话、其余 Codex 配置和项目规则不由本仓库管理。

## 回退

回退 Codex 推理与上下文配置时，将 `global/codex.toml` 中的值恢复到所需版本，再运行 `./scripts/install.sh` 和 `./scripts/check.sh`。仅在本机修改这五项中的任意一项，下次全量安装都会将其恢复为仓库里的值。

恢复第三方技能原目录前，先保留需要的本地改动，再用 `./scripts/remove.sh <技能名>` 移除受管副本，将备份目录复制回 `~/.agents/skills/<技能名>`。

以下步骤适用于全局规则和自有技能。

1. 恢复迁移前的版本时，从 `~/.local/state/agent-config/backups/<备份目录>/` 取文件。保留后续修改时，从当前仓库取文件。
2. 运行 `./scripts/check.sh`，核对链接指向和恢复来源。路径已改变时先保留现有内容。
3. 逐项使用 `unlink` 移除确认无误的软链接，目录链接末尾不加 `/`。使用 `cp -aTn` 将选定来源复制回原位置，再用 `diff -r` 比对。

核对完成前保留仓库和备份。
