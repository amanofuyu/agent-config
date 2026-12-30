"""管理 Codex 推理与上下文配置、全局规则和技能。"""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor"
THIRD = ROOT / "third-party"
CODEX_LIMITS = ("model_auto_compact_token_limit", "tool_output_token_limit")
CODEX_EFFORTS = ("model_reasoning_effort", "plan_mode_reasoning_effort")
SUBAGENT_EFFORT = "default_subagent_reasoning_effort"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def directory(path):
    require(not path.is_symlink() and (not path.exists() or path.is_dir()), f"请核对目录：{path}")


def regular(path):
    require(not path.is_symlink() and path.is_file() and os.access(path, os.R_OK),
            f"需要可读的普通文件：{path}")


def sync_codex_config(path, *, check):
    try:
        import tomlkit
    except ModuleNotFoundError as exc:
        raise ValueError("全量安装和检查需要 TOML Kit，请安装 tomlkit") from exc

    def parse(file, text):
        try:
            return tomlkit.parse(text)
        except tomlkit.exceptions.TOMLKitError as exc:
            raise ValueError(f"{file} 的 TOML 无效：{exc}") from exc

    def read_local():
        if not path.is_symlink() and not path.exists():
            return None
        regular(path)
        return path.read_bytes()

    source = ROOT / "global/codex.toml"
    regular(source)
    settings = parse(source, source.read_text(encoding="utf-8")).unwrap()
    agent_settings = settings.pop("agents", None)
    require(settings.keys() == {*CODEX_LIMITS, *CODEX_EFFORTS}
            and isinstance(agent_settings, dict) and agent_settings.keys() == {SUBAGENT_EFFORT},
            f"{source} 应仅包含 {', '.join((*CODEX_EFFORTS, *CODEX_LIMITS))} 和 agents.{SUBAGENT_EFFORT}")
    for key in CODEX_LIMITS:
        require(type(settings[key]) is int and settings[key] > 0, f"{source} 的 {key} 应为正整数")
    for key in CODEX_EFFORTS:
        require(isinstance(settings[key], str) and settings[key].strip(), f"{source} 的 {key} 应为非空字符串")
    require(isinstance(agent_settings[SUBAGENT_EFFORT], str) and agent_settings[SUBAGENT_EFFORT].strip(),
            f"{source} 的 agents.{SUBAGENT_EFFORT} 应为非空字符串")

    original = read_local()
    text = (original or b"").decode("utf-8")
    config = parse(path, text)
    current = config.unwrap()
    agents = current.get("agents", {})
    require(isinstance(agents, dict), f"{path} 的 agents 应为配置表，请先核对")
    diff = {}

    def changes(local, desired, prefix=""):
        updates = {}
        for key, value in desired.items():
            name = prefix + key
            require(key not in local or type(local[key]) is type(value), f"{path} 的 {name} 类型不符，请先核对")
            if local.get(key) != value:
                diff[name] = f"{name} 当前为 {local.get(key, '缺失')}，应为 {value}"
                updates[key] = value
        return updates

    root_updates = changes(current, settings)
    agent_updates = changes(agents, agent_settings, "agents.")
    if check and diff:
        raise ValueError(f"{path} 与 {source} 不一致：{'，'.join(diff.values())}。可运行 ./scripts/install.sh 同步")
    if not diff:
        values = settings | {f"agents.{SUBAGENT_EFFORT}": agent_settings[SUBAGENT_EFFORT]}
        print(f"已核对 {path} 的 " + "，".join(f"{key} = {value}" for key, value in values.items()))
        return

    # 分开更新顶层和 agents 表，保留本机的其他代理选项与自定义代理。
    require(config.as_string() == text, f"无法原样保留 {path} 的格式，已停止同步")
    config.update(root_updates)
    if agent_updates:
        if "agents" not in config:
            config["agents"] = {}
        config["agents"].update(agent_updates)
    updated = config.as_string()
    if "\r\n" in text and "\n" not in text.replace("\r\n", ""):
        updated = updated.replace("\r\n", "\n").replace("\n", "\r\n")
    expected = current | settings | {"agents": agents | agent_settings}
    require(parse(path, updated).unwrap() == expected, f"同步会影响 {path} 的其他配置，已停止")

    path.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        pending = Path(tmp) / path.name
        pending.write_bytes(updated.encode("utf-8"))
        pending.chmod(0o600 if original is None else path.stat().st_mode & 0o777)
        require(read_local() == original, f"同步期间 {path} 已变化，请重新运行安装")
        pending.replace(path)
    print(f"已同步 {path} 的 {', '.join(diff)}")


def read_yaml(path, *, front_matter=False):
    # 只有检查技能需要解析 YAML。
    try:
        import yaml
    except ModuleNotFoundError as exc:
        raise ValueError("检查技能需要 PyYAML，Ubuntu 可安装 python3-yaml") from exc

    text = path.read_text()
    if front_matter:
        header = re.match(r"---[ \t]*\n(.*?)^---[ \t]*$", text, re.MULTILINE | re.DOTALL)
        require(header, f"{path} 缺少 YAML 文件头")
        text = header[1]
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ValueError(f"{path} 的 YAML 无效：{exc}") from exc
    require(isinstance(data, dict), f"{path} 的 YAML 应为键值映射")
    return data


def check_skill(skill, profile, source):
    # 安装入口按目录命名，实际调用名来自文件头。两者一致才能沿用入口的重名检查。
    definition = skill / "SKILL.md"
    name = read_yaml(definition, front_matter=True).get("name")
    require(name == skill.name, f"{definition} 的 name 应为 {skill.name}，实际为 {name!r}")

    data = read_yaml(profile)
    interface = data.get("interface")
    policy = data.get("policy", {})
    require(isinstance(interface, dict), f"{profile} 需要 interface 配置")
    require(isinstance(policy, dict), f"{profile} 的 policy 应为键值映射")

    def menu_field(key, pattern, example):
        value = interface.get(key)
        match = re.fullmatch(pattern, value) if isinstance(value, str) else None
        require(match and all(s == s.strip() for s in match.groups()),
                f"{profile} 的 {key} 格式应为{example}")
        return value

    title = menu_field("display_name", r"[◇◆] [^\s·｜]+ · ([^·｜\n]+)", "「◇ 分类 · 中文用途」或「◆ 分类 · 中文用途」")
    menu_field("short_description", rf"{source} · ([^｜\n]+)｜([^｜\n]+)", f"「{source} · 原名｜选用场景」")
    implicit = policy.get("allow_implicit_invocation", True)
    require(isinstance(implicit, bool) and implicit == title.startswith("◆"),
            f"{profile} 的菜单符号与 policy.allow_implicit_invocation 不符，◇ 仅手动，◆ 允许按需调用")


def managed(skill):
    marker = skill / ".agent-config"
    return (not skill.is_symlink() and not marker.is_symlink()
            and marker.is_file() and marker.read_text() == skill.name)


def download(target, source, profile):
    repo, path, commit = source["repo"], Path(source["path"]), source["commit"]
    name = Path(repo).name if source["path"] == "." else path.name
    require(re.fullmatch(r"[\w.-]+/[\w.-]+", repo) and re.fullmatch(r"[a-f0-9]{40}", commit)
            and not path.is_absolute() and ".." not in path.parts and name == target.name,
            f"请核对安装源：{target.name}")
    VENDOR.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=VENDOR) as tmp:
        # Git 钩子会传入调用方的工作树、索引等路径。让 Git 自己列出需要隔离的变量。
        env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
        for key in subprocess.check_output(["git", "rev-parse", "--local-env-vars"], text=True).splitlines():
            env.pop(key, None)

        def git(*args):
            subprocess.run(["git", *args], cwd=tmp, check=True, env=env)

        print(f"下载 {target.name}（{repo} @ {commit[:8]}）", flush=True)
        git("init", "-q")
        git("fetch", "-q", "--depth=1", f"https://github.com/{repo}.git", commit)
        # 单独检出文件，安装仓库根目录时也不把 .git 带入 vendor。
        tree = Path(tmp) / "tree"
        tree.mkdir()
        git("--work-tree", str(tree), "--literal-pathspecs", "checkout", "-q", "FETCH_HEAD", "--", str(path))
        skill = tree / path
        require(skill.resolve() == skill and not any(p.is_symlink() for p in skill.rglob("*")),
                f"上游目录含软链接：{path}")
        regular(skill / "SKILL.md")
        # 先在临时目录配好个人配置，避免旧入口在下载后短暂指向未配置的技能。
        config = skill / "agents/openai.yaml"
        config.parent.mkdir(exist_ok=True)
        config.unlink(missing_ok=True)
        config.symlink_to(profile)
        (skill / ".agent-config").write_text(target.name)
        skill.rename(target)


def main(action, *names):
    home = Path(os.environ.get("HOME", ""))
    require(home.is_absolute() and home.is_dir(), "HOME 必须指向现有的主目录")
    require(action in ("install", "check", "remove"), "未知操作")
    require(action != "remove" or names, "用法：./scripts/remove.sh <第三方技能名> ...")
    sources = json.loads((THIRD / "sources.json").read_text())
    skills = home / ".agents/skills"
    for parent in (home / ".agents", skills, VENDOR):
        directory(parent)

    links = []
    if not names:
        codex = home / ".codex"
        directory(codex)
        directory(codex / "references")
        for file in ("AGENTS.md", "references/feishu.md", "references/flowchart.md"):
            regular(ROOT / "global" / file)
            links.append((ROOT / "global" / file, codex / file))
        personal = sorted(p for p in (ROOT / "skills").iterdir() if not p.name.startswith(".") and p.is_dir())
        require(personal, "未找到个人技能")
        for skill in personal:
            directory(skill)
            regular(skill / "SKILL.md")
            if action == "check":
                profile = skill / "agents/openai.yaml"
                directory(profile.parent)
                regular(profile)
                check_skill(skill, profile, "自有")
            links.append((skill, skills / skill.name))

        if action == "check":
            for skill in VENDOR.glob("*"):
                if skill.name not in sources and managed(skill):
                    raise ValueError(f"清单外仍有受管技能 {skill.name}，核对后可运行 ./scripts/remove.sh {skill.name}")

    downloads = {}
    for name in dict.fromkeys(names or sources):
        require(re.fullmatch(r"[a-z0-9][a-z0-9-]*", name)
                and not (ROOT / "skills" / name).exists(), f"未知或冲突的第三方技能：{name}")
        skill = VENDOR / name
        entry = skills / name
        config = skill / "agents/openai.yaml"
        directory(skill)
        require(name in sources or (action == "remove" and skill.exists() and entry.is_symlink()),
                f"未知的第三方技能：{name}")
        if skill.exists():
            require(managed(skill), f"无法确认由本仓库安装，已保留：{skill}")
            directory(config.parent)
        if action == "remove":
            require(config.is_symlink() or not config.exists(), f"请先备份并移走本地配置：{config}")
        else:
            profile = THIRD / name / "openai.yaml"
            regular(profile)
            if skill.exists():
                regular(skill / "SKILL.md")
                if action == "check":
                    check_skill(skill, profile, "外装")
                links.append((profile, config))
            else:
                require(action == "install", f"未安装 {name}，可运行 ./scripts/install.sh {name}")
                downloads[skill] = profile
        links.append((skill, entry))

    # 执行前统一核对已有目标。移除时 links 只包含点名的第三方技能入口。
    for src, dst in links:
        if dst.is_symlink():
            require(dst.resolve() == src, f"链接指向其他位置，已保留：{dst}")
        else:
            require(not dst.exists(), f"已有文件或目录，请先备份并移走：{dst}")
            require(action != "check", f"缺少链接：{dst}")

    if not names:
        sync_codex_config(codex / "config.toml", check=action == "check")

    if action == "check":
        print(f"检查通过，共 {len(links)} 个链接。")
    elif action == "remove":
        for skill, dst in links:
            if dst.is_symlink():
                dst.unlink()
            if skill.exists():
                shutil.rmtree(skill)
            print(f"已移除：{skill.name}")
    else:
        for src, dst in links:
            if src in downloads:
                download(src, sources[src.name], downloads[src])
            if not dst.is_symlink():
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.symlink_to(src)
                print(f"已链接：{dst} -> {src}")
        print(f"安装就绪，共 {len(links) + len(downloads)} 个链接。")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(f"错误：{exc}")
