---
name: code-review
description: 审查指定提交、分支、PR、未提交改动或复审修复时使用。分别独立核对工程规范和需求，检查遗漏、回归及关键交互，按维度汇总。
---

针对用户指定的改动，分别独立审查两个维度。

- **Standards**: does the code conform to this repo's documented coding standards?
- **Spec**: does the code faithfully implement the originating issue / spec?

Both axes run as **parallel sub-agents** so they don't pollute each other's context, then this skill aggregates their findings. Start every sub-agent with a fresh context window.

沿用项目已配置的 Issue 跟踪方式。没有配置时也可以从本地任务或项目文档取得需求依据。

## Process

### 1. 确定审查范围

先根据用户要求、仓库、PR 信息和上轮记录确定审查对象、比较起止点和路径限制。区分「审查提交 C」和「审查 C 以来的改动」。用 `git rev-parse --verify <ref>^{commit}` 核实引用并记下实际提交号。仍有影响范围的歧义时再问用户。

| 审查对象 | 差异和提交清单 |
| --- | --- |
| 单个提交 C | `git show --root --oneline C --`。合并提交先核实要对比的父提交 P，用 `git diff P C --`，清单只列 C。 |
| 分支或 PR | 核实目标分支 B 和被审分支头 H，PR 以平台记录的版本为准。用 `git diff B...H --` 查看从共同祖先到 H 的改动，用 `git log --oneline B..H --` 列出新增提交。 |
| 指定起点 A 到终点 H | 直接比较两端 `git diff A H --`，用 `git log --oneline A..H --` 列出 H 一侧新增的提交。 |
| 当前未提交改动 | `git diff HEAD --`，另用 `git ls-files --others --exclude-standard --` 列出未跟踪文件并检查内容。仅审已暂存或仅审未暂存的跟踪文件时，分别用 `git diff --cached --` 或 `git diff --`。无提交清单。 |

按路径限制过滤差异和清单。从被审版本读取实现和调用方，审查提交或 PR 时不混入本地改动，仅审已暂存内容时读取暂存区。用户要求同时审查未提交改动时，分开列出并注明归属。引用无效或范围内没有改动时，在分派前说明并停止该范围的审查。

复审优先比较上轮审查版本与本轮修复版本。涉及未提交改动时核对上轮留存的差异，无法还原时说明归属限制。带上相关的累计改动、上轮问题和仍有效的验证结果作为分析依据，区分本轮新增、未修完整和既有问题。

### 2. Identify the spec source

用户指定了审查依据时直接使用。否则按以下顺序定位对应的需求。

1. 如有项目跟踪系统，按项目约定读取提交信息中引用的 Issue（`#123`、`Closes #45`、GitLab `!67` 等）。
2. 已可靠关联本地任务时，按 `task-context` 用 `show ID --current-only --definition-only` 读取当前 Spec。若审查单个 Ticket，另用 `show ID --ticket T01 --definition-only` 读取对应契约。不要把讨论摘要或实施结论当作 Spec。
3. A spec file under `docs/`, `specs/`, or `.scratch/` matching the branch name or feature.
4. 找不到或无法读取时向用户核对来源。只有确认没有 Spec 时才跳过该维度并注明 "no spec available"。已有依据无法读取时，说明受阻原因。

### 3. Identify the standards sources

Search the repo for every file that documents how code should be written. When `CODING_STANDARDS.md` or `CONTRIBUTING.md` exists, it must be on the list.

On top of whatever the repo documents, the Standards axis always carries the **smell baseline** below: a fixed set of Fowler code smells (_Refactoring_, ch.3) that applies even when a repo documents nothing. Two rules bind it:

- **The repo overrides.** A documented repo standard always wins; where it endorses something the baseline would flag, suppress the smell.
- **Always a judgement call.** Each smell is a labelled heuristic ("possible Feature Envy"), never a hard violation. Like any standard here, skip anything tooling already enforces.

Each smell reads *what it is* → *how to fix*; match it against the diff:

- **Mysterious Name**: a function, variable, or type whose name doesn't reveal what it does or holds. → rename it; if no honest name comes, the design's murky.
- **Duplicated Code**: the same logic shape appears in more than one hunk or file in the change. → extract the shared shape, call it from both.
- **Feature Envy**: a method that reaches into another object's data more than its own. → move the method onto the data it envies.
- **Data Clumps**: the same few fields or params keep travelling together (a type wanting to be born). → bundle them into one type, pass that.
- **Primitive Obsession**: a primitive or string standing in for a domain concept that deserves its own type. → give the concept its own small type.
- **Repeated Switches**: the same `switch`/`if`-cascade on the same type recurs across the change. → replace with polymorphism, or one map both sites share.
- **Shotgun Surgery**: one logical change forces scattered edits across many files in the diff. → gather what changes together into one module.
- **Divergent Change**: one file or module is edited for several unrelated reasons. → split so each module changes for one reason.
- **Speculative Generality**: abstraction, parameters, or hooks added for needs the spec doesn't have. → delete it; inline back until a real need shows.
- **Message Chains**: long `a.b().c().d()` navigation the caller shouldn't depend on. → hide the walk behind one method on the first object.
- **Middle Man**: a class or function that mostly just delegates onward. → cut it, call the real target direct.
- **Refused Bequest**: a subclass or implementer that ignores or overrides most of what it inherits. → drop the inheritance, use composition.

### 4. Spawn both sub-agents in parallel

当前环境支持且分派获准时，同时启动两个不继承会话历史的独立子代理，等待并汇总各自的报告。Spec 缺失或受阻时仍可独立审查 Standards。无法分派时明确说明未完成独立审查，不用当前会话的自审代替。

向两位审查者提供第 1 步确定的审查对象、实际提交号、路径限制、差异命令及适用的提交或未跟踪文件清单。复审时单独标明本轮差异和累计改动。受派审查单一维度时不再分派。

两位审查者都需按以下要求核对。

- 涉及共享状态或异步交互时，从必须保持的行为出发，选取易出错的连续操作、响应乱序或失败重试。沿实际调用路径追踪谁在何时读写、恢复和持久化状态，核对最终展示、保存和对外输出的值。
- 相邻问题反复出现或例外分支增多时，结合累计改动追查状态归属、数据来源或共用逻辑，判断本轮是否解决了共同原因。

审查行为缺陷时，分别说明三类依据。

- **触发依据**　沿实际调用路径核对前置条件。涉及外部输入时，根据上游实现、接口契约或真实样本说明该输入及关键字段组合能否出现，或指出哪条需求明确要求兼容它。
- **行为依据**　说明触发后代码实际执行的分支和动作，区分静态分析、模拟验证和真实复现。构造输入可以验证代码如何处理它，不能单独证明实际会收到它。
- **影响依据**　说明对用户、资金、数据或后续流程的可观察影响，区分已证实的后果和推测。

调用链与契约足以确认时无需运行复现。对明确要求兼容的输入，即使缺少线上样本，也可根据实现与要求的偏差确认缺陷。关键前提缺少依据时，列为待确认风险，注明证据缺口和潜在影响。

**Standards sub-agent prompt** should include:

- The list of standards-source files you found in step 3, **plus the smell baseline from step 3** pasted in full (the sub-agent has no other access to it).
- The brief: "Report, per file/hunk where relevant, (a) every place the diff violates a documented standard: cite the standard (file + the rule); and (b) any baseline smell you spot: name it and quote the hunk. Distinguish hard violations from judgement calls: documented-standard breaches can be hard, but baseline smells are always judgement calls, and a documented repo standard overrides the baseline. Skip anything tooling enforces."

**Spec sub-agent prompt** should include:

- The path or fetched contents of the spec.
- 核对遗漏或部分实现的要求、超出范围的行为和实现错误。逐项引用对应的 Spec 条款，说明偏差，区分本次引入的问题、既有问题和契约未明确的边界。

按第 2 步区分缺少 Spec 和读取受阻，在最终报告的 Spec 部分说明未审查原因。

### 5. Aggregate

先简述实际审查范围。在 `## Standards` 和 `## Spec` 下分别保留独立审查意见，不跨维度合并或排序。

主代理按第 4 步逐项复核行为缺陷，包括自己补充的发现。若模拟只验证了代码行为，回查输入来源或兼容要求。依赖同一假设的报告或回放不能视为独立验证。

证据支持共同原因时，说明局部修补的遗漏和最小修复范围。原因不同的分开处理。

发现事实冲突、证据不足或定级依据存疑时，核实关键事实，在对应维度分别说明原意见、复核结论及依据。关键前提仍未证实的事项单列为待确认风险，不计入已确认缺陷。

末行按维度分别汇总复核后的已确认问题数量和最严重问题（如有），另列待确认风险和可选建议的数量。未审查的维度说明原因，不报零项。

## Why two axes

A change can pass one axis and fail the other:

- Code that follows every standard but implements the wrong thing → **Standards pass, Spec fail.**
- Code that does exactly what the issue asked but breaks the project's conventions → **Spec pass, Standards fail.**

Reporting them separately stops one axis from masking the other.
