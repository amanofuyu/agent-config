# 第三方技能管理

[安装清单](sources.json)用技能调用名作键，每项记录 GitHub 仓库 `repo`、含 `SKILL.md` 的目录 `path` 和固定提交 `commit`。技能目录应与调用名同名。单技能仓库可用 `"path": "."` 安装根目录，此时仓库名须与调用名一致。技能目录不能包含软链接。安装脚本只处理指定的技能，不递归安装其他技能。

首次安装私有技能（如 `work-browser-test`）前，先在新设备上为 Git 配好有权读取该仓库的 GitHub HTTPS 凭据。安装脚本通过 Git 非交互拉取，清单中不保存凭据。

- **迁移已有安装**。先将原目录完整备份到技能搜索路径以外，核对需要保留的配置，再[运行安装](../README.md#单独管理第三方技能)。脚本不会直接接管同名目录。
- **修改个人配置**。按[技能菜单](../README.md#技能菜单)约定编辑 `<技能名>/openai.yaml`。它是完整配置，安装后通过软链接生效。需要保留的上游提示也放在这里。
- **新增技能**。添加一条安装源和对应的 `openai.yaml`，再按名称安装和检查。
- **更新版本**。修改清单里的提交号，先保留需要的本地改动，再按名称移除并重新安装。日常安装和检查不会比对或更新已有副本的版本。
- **停止管理**。先按名称移除，再从清单删除该项和对应配置目录。其他设备同步后，运行 `./scripts/check.sh` 查找残留。安装标记和入口链接都匹配时，仍可用 `./scripts/remove.sh <技能名>` 移除。

`vendor/` 由 Git 忽略。请把长期保留的配置放在本目录。若技能的 `agents/openai.yaml` 已被替换为普通文件，移除会停止并提示先备份。移除成功后，受管目录中的临时文件和缓存也会一并清理。

## GG Work 安装与旧入口迁移

`gg-work` 在独立私有仓库维护。这里仅管理安装版本和个人菜单。首次安装和从旧的 `gamsgo-my-overtime` 升级都使用同一流程。

1. 在已配置 GitHub 读取权限的设备上运行 `./scripts/install.sh gg-work`，再运行 `./scripts/check.sh gg-work`。已有副本需要升级时按上方「更新版本」操作。
2. 用 `python3 -I -B -X utf8 ~/.agents/skills/gg-work/scripts/work.py check` 离线自检。沿用原操作系统账户，无需重绑或移动加班记录。
3. 用 `readlink ~/.agents/skills/gamsgo-my-overtime` 核对旧入口。只对仍指向本仓库原 `skills/gamsgo-my-overtime` 的软链接执行 `unlink ~/.agents/skills/gamsgo-my-overtime`。有同名目录、其他指向或本地改动时先保留核实。最后运行 `./scripts/check.sh`。回退时先恢复旧版仓库及旧链接并核对，再按需移除新技能。

## Matt Pocock 技能

`grilling`、`diagnosing-bugs`、`tdd` 和 `codebase-design` 直接从清单安装，上游正文和配套文件保持原样。单独安装 `tdd` 时用 `./scripts/install.sh codebase-design tdd`。遇到模块边界或接口设计问题时，`tdd` 会查阅 `codebase-design`。

三个自有适配版以 [mattpocock/skills 的 688f28b](https://github.com/mattpocock/skills/tree/688f28b1fffc493a91d0d92f4a41ec1a8a853194/skills/engineering) 为基线，保留 [MIT 许可](mattpocock-skills.LICENSE)。升级时将对应的上游同名目录与本地完整目录比较，保留个人菜单和以下环境差异。

- [domain-modeling](../skills/domain-modeling/SKILL.md) 沿用项目的术语表和 ADR 约定，按授权写入和处理旧记录。同步核对 `GLOSSARY-FORMAT.md` 和 `ADR-FORMAT.md`。
- [prototype](../skills/prototype/SKILL.md) 在当前会话交付文件或地址，实施、建分支、提交和更新已有任务分别按授权处理。同步核对 `LOGIC.md` 和 `UI.md`。
- [code-review](../skills/code-review/SKILL.md) 可以从项目跟踪系统或本地任务读取需求。工程规范和需求分别独立审查，无法分派时说明未完成的部分。

**从旧的自有版本迁移**　其他机器更新仓库后，用 `readlink` 核对 `~/.agents/skills/` 下的 `grilling`、`diagnosing-bugs` 和 `behavior-testing`。仅对仍指向本仓库已移除的 `skills/<同名目录>` 的失效链接执行 `unlink`，再运行全量安装和检查。原 `$behavior-testing` 入口已撤下，测试驱动开发改用 `$tdd`。其余旧做法见[改写存档](../docs/skill-customizations.md)。
