#!/usr/bin/env python3
"""在 WSL 本地查找和维护任务。正文从标准输入读取，版本由文件内容计算。"""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import tempfile


ROOT = Path.home() / ".local/share/agent-tasks"
TASK_ID = re.compile(r"[0-9a-f]{16}")
ORIGINAL = "## 创建时的定义"
ACTIVE = "进行中"
CLOSED = ("已完成", "已取消")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def emit(**fields):
    print(json.dumps(fields, ensure_ascii=False))


def task_dir(task_id):
    check(TASK_ID.fullmatch(task_id), "需要完整的任务 ID")
    path = ROOT / task_id
    check(not path.is_symlink() and path.is_dir(), f"无有效任务目录：{path}")
    return path


def read_file(path, header_only=False):
    """查找只读首行。缺少状态是合法的，损坏的文件不能当作空白记录。"""
    try:
        check(stat.S_ISREG(path.lstat().st_mode), f"需要非链接的普通文件：{path}")
        with path.open(encoding="utf-8", newline="") as stream:
            line = stream.readline()
            body = "" if header_only else stream.read()
    except FileNotFoundError:
        if path.name == "state.md":
            return {}, "", "-"
        raise
    match = re.fullmatch(r"<!-- (.+) -->\n", line)
    error = f"任务记录格式有误：{path}"
    check(match, error)
    try:
        meta = json.loads(match[1])
    except json.JSONDecodeError as exc:
        raise ValueError(error) from exc
    check(isinstance(meta, dict) and all(isinstance(v, str) for v in meta.values()), error)
    if path.name == "definition.md":
        check(meta.keys() <= {"title", "project", "status", "revision"}, error)
        check(meta.get("title", "").strip() and meta.get("status") in (ACTIVE, *CLOSED), error)
    else:
        check(meta.keys() <= {"based_on", "where", "revision"}, error)
        check(re.fullmatch(r"[0-9a-f]{24}", meta.get("based_on", "")), error)
    check(re.fullmatch(r"[0-9a-f]{16}", meta.get("revision", "")), error)
    if header_only:
        return meta, "", None
    check(body.strip(), error)
    return meta, body.strip(), version(path, meta, body)


def version(path, meta, body):
    # 收尾只改变生命周期，不使原有验收证据过期。已结束的任务单独禁止写入。
    fields = {k: v for k, v in meta.items() if k != "status"}
    text = json.dumps([path.parent.name, fields, body], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()[:24]


def write_file(path, meta, body):
    # 即使内容改回原样，也不能继续使用上次修订前的版本。
    if meta.get("status", ACTIVE) == ACTIVE:
        meta = dict(meta, revision=secrets.token_hex(8))
    text = f"<!-- {json.dumps(meta, ensure_ascii=False)} -->\n\n{body}\n"
    temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temp:
            temp.write(text.encode())
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def find(terms):
    if not ROOT.exists():
        return
    matches = []
    for path in sorted(ROOT.iterdir()):
        if not TASK_ID.fullmatch(path.name):
            continue
        directory = task_dir(path.name)
        meta, _, _ = read_file(directory / "definition.md", header_only=True)
        state, _, _ = read_file(directory / "state.md", header_only=True)
        fields = dict(id=path.name, title=meta["title"], project=meta.get("project", ""),
                      where=state.get("where", ""))
        context = " ".join(fields.values()).casefold()
        if all(term.casefold() in context for term in terms):
            matches.append(dict(**fields, status=meta["status"]))
    # 损坏记录会中止查找，不让部分结果看起来像唯一匹配。
    for match in matches:
        emit(**match)


def input_body():
    body = sys.stdin.read().strip()
    check(body, "请从标准输入提供非空 Markdown 正文")
    return body


def definition_body():
    body = input_body()
    check(ORIGINAL not in body.splitlines(), f"请只提供当前定义，保留标题由脚本管理：{ORIGINAL}")
    return body


def create(args):
    check(args.title.strip(), "标题不能为空")
    body = definition_body()
    meta = dict(title=args.title, project=args.project, status=ACTIVE)
    task_id = secrets.token_hex(8)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    # 目录与初始定义一同可见，查找不会遇到创建到一半的任务。
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        write_file(Path(temp) / "definition.md", meta, body)
        os.rename(temp, ROOT / task_id)
    emit(id=task_id, **meta)


def show(args):
    directory = task_dir(args.id)
    definition = directory / "definition.md"
    snapshot = read_file(definition)
    meta, body, dv = snapshot
    if args.definition_only:
        meta.pop("revision")
        emit(id=args.id, **meta)
        print(body)
        return
    state, progress, sv = read_file(directory / "state.md")
    # 读取不加锁。若两次读取之间定义变化，拒绝返回拼接的快照。
    check(read_file(definition) == snapshot, "读取期间定义已变化，请重读")
    stale = bool(state) and state["based_on"] != dv
    meta.pop("revision")
    state.pop("revision", None)
    emit(id=args.id, **meta, version=f"{dv}:{sv}", stale=stale, **state)
    print("## 当前定义\n\n" + body)
    if state:
        if meta["status"] != ACTIVE:
            print("\n## 历史状态（以用户收尾决定为准）")
        elif stale:
            print("\n## 旧状态（定义已变化，按影响复核后再使用）")
        else:
            print("\n## 工作状态")
        print("\n" + progress)


def change(args):
    directory = task_dir(args.id)
    if args.command == "revise":
        body = definition_body()
    elif args.command == "update":
        body = input_body()

    # 只在检查版本和替换文件期间锁目录，不等输入、不生成额外锁文件。
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("任务正在写入，请稍后重读并合并") from exc
        definition = directory / "definition.md"
        state = directory / "state.md"
        meta, current, dv = read_file(definition)
        info, _, sv = read_file(state)
        check(args.version == f"{dv}:{sv}", "版本冲突，重读定义和状态后再合并")
        check(meta["status"] == ACTIVE, "任务已结束，不能继续写入")
        if args.command == "update":
            check(not info or info["based_on"] == dv or args.rechecked,
                  "状态所依据的定义已变化，按影响复核后才能使用 --rechecked")
            if args.where is not None:
                info["where"] = args.where
            info["based_on"] = dv
            write_file(state, info, body)
        elif args.command == "revise":
            # 首次变化才单独保留原始定义，以后只替换当前部分。
            _, _, original = current.partition(f"\n\n{ORIGINAL}\n\n")
            original = original or current
            if original != body:
                body += f"\n\n{ORIGINAL}\n\n{original}"
            write_file(definition, meta, body)
        elif args.command == "close":
            meta["status"] = args.result
            write_file(definition, meta, current)
    finally:
        os.close(fd)
    emit(id=args.id, status=meta["status"])


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    search = commands.add_parser("find", help="按 ID、标题、项目或工作区线索筛选")
    search.add_argument("terms", nargs="*")
    new = commands.add_parser("create", help="按用户要求建任务，标准输入提供定义")
    new.add_argument("title")
    new.add_argument("--project", default="")
    view = commands.add_parser("show", help="读取定义、状态和写入所需的双版本")
    view.add_argument("id")
    view.add_argument("--definition-only", action="store_true")
    for name, help_text in (("update", "替换工作状态"), ("revise", "按用户决定修订定义"),
                            ("close", "按用户决定结束任务")):
        edit = commands.add_parser(name, help=help_text, allow_abbrev=False)
        edit.add_argument("id")
        edit.add_argument("version", help="最近一次完整 show 返回的 version")
        if name == "update":
            edit.add_argument("--where", help="项目、工作区或分支定位线索")
            edit.add_argument("--rechecked", action="store_true", help="已根据新定义复核旧状态")
        if name == "close":
            edit.add_argument("result", choices=CLOSED)
    args = parser.parse_args()
    check(ROOT.is_absolute() and not ROOT.is_symlink(), f"任务根目录无效：{ROOT}")
    if args.command == "find":
        find(args.terms)
    elif args.command == "create":
        create(args)
    elif args.command == "show":
        show(args)
    else:
        change(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(f"错误：{error}")
