"""管理全局规则、个人技能和清单中的第三方技能。"""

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


def require(condition, message):
    if not condition:
        raise ValueError(message)


def directory(path):
    require(not path.is_symlink() and (not path.exists() or path.is_dir()), f"请核对目录：{path}")


def regular(path):
    require(not path.is_symlink() and path.is_file() and os.access(path, os.R_OK),
            f"需要可读的普通文件：{path}")


def managed(skill):
    marker = skill / ".agent-config"
    return (not skill.is_symlink() and not marker.is_symlink()
            and marker.is_file() and marker.read_text() == skill.name)


def download(target, source, profile):
    repo, path, commit = source["repo"], Path(source["path"]), source["commit"]
    require(re.fullmatch(r"[\w.-]+/[\w.-]+", repo) and re.fullmatch(r"[a-f0-9]{40}", commit)
            and not path.is_absolute() and ".." not in path.parts and path.name == target.name,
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
        git("--literal-pathspecs", "checkout", "-q", "FETCH_HEAD", "--", str(path))
        skill = Path(tmp) / path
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
