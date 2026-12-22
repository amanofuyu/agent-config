#!/usr/bin/env python3
"""在 WSL 本地查找和维护任务。正文从标准输入读取，版本由文件内容计算。"""

import argparse
from collections import defaultdict
from contextlib import contextmanager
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
PHASES = ("未开始", ACTIVE, "待确认", "阻塞")
STEP_PHASES = (*PHASES, "已完成")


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


@contextmanager
def locked(directory, *, shared=False):
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
        try:
            fcntl.flock(fd, mode | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError("任务正在读写，请稍后重读并合并") from exc
        yield
    finally:
        os.close(fd)


def validate_steps(steps):
    check(isinstance(steps, list), "步骤须为有序列表")
    seen = set()
    for step in steps:
        check(isinstance(step, list) and len(step) == 2, "每步须有状态和名称")
        phase, name = step
        check(phase in STEP_PHASES, f"步骤状态须为 {'、'.join(STEP_PHASES)}")
        check(isinstance(name, str) and name.strip() and name == name.strip(), "请提供有效步骤名")
        check(name not in seen, f"步骤名重复：{name}")
        seen.add(name)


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
    check(isinstance(meta, dict), error)
    check(all(isinstance(v, str) for k, v in meta.items() if k != "steps"), error)
    if path.name == "definition.md":
        check(meta.keys() <= {"title", "project", "status", "revision", "parent_id", "parent_step"}, error)
        check(meta.get("title", "").strip() and meta.get("status") in (ACTIVE, *CLOSED), error)
        if "parent_id" in meta:
            check(TASK_ID.fullmatch(meta["parent_id"]) and meta["parent_id"] != path.parent.name, error)
        if "parent_step" in meta:
            check("parent_id" in meta and meta["parent_step"].strip(), error)
    else:
        check(meta.keys() <= {"based_on", "where", "revision", "steps", "phase"}, error)
        check(re.fullmatch(r"[0-9a-f]{24}", meta.get("based_on", "")), error)
        check(meta.get("phase", ACTIVE) in PHASES, error)
        validate_steps(meta.get("steps", []))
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


def definitions():
    for path in sorted(ROOT.iterdir()):
        if not TASK_ID.fullmatch(path.name):
            continue
        directory = task_dir(path.name)
        meta, _, _ = read_file(directory / "definition.md", header_only=True)
        yield directory, meta


def find(terms):
    if not ROOT.exists():
        return
    matches = []
    for directory, meta in definitions():
        state, _, _ = read_file(directory / "state.md", header_only=True)
        fields = dict(id=directory.name, title=meta["title"], project=meta.get("project", ""),
                      where=state.get("where", ""))
        context = " ".join(fields.values()).casefold()
        if all(term.casefold() in context for term in terms):
            if "parent_id" in meta:
                fields["parent_id"] = meta["parent_id"]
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


def snapshot(directory):
    definition = directory / "definition.md"
    before = read_file(definition)
    state, progress, sv = read_file(directory / "state.md")
    check(read_file(definition) == before, "读取期间定义已变化，请重读")
    meta, body, dv = before
    stale = bool(state) and state["based_on"] != dv
    meta.pop("revision")
    state.pop("revision", None)
    header = dict(id=directory.name, **meta, version=f"{dv}:{sv}", stale=stale, **state)
    return header, body, progress


def slot(meta):
    # 同名步骤提供顺序，子任务提供实际状态。父任务无需再存子任务 ID。
    return meta.get("parent_step", meta["title"])


def set_parent(task_id, meta, parent_id, step):
    """调用者持有根目录锁，检查祖先链和落盘之间不能发生并发改挂。"""
    meta.pop("parent_id", None)
    meta.pop("parent_step", None)
    if parent_id is None:
        check(step is None, "指定步骤时必须同时指定父任务")
        return
    if step is None:
        check(meta["title"] == meta["title"].strip(), "子任务标题含首尾空白，请修正或明确指定对应步骤")

    seen = {task_id}
    ancestor = parent_id
    while ancestor is not None:
        check(ancestor not in seen, "父子关系不能成环")
        seen.add(ancestor)
        directory = task_dir(ancestor)
        parent, _, _ = read_file(directory / "definition.md", header_only=True)
        if ancestor == parent_id:
            check(parent["status"] == ACTIVE, "不能关联到已结束的父任务")
            if step is not None:
                header, _, _ = snapshot(directory)
                check(not header["stale"] and any(name == step for _, name in header.get("steps", [])),
                      "请指定父任务中有效的步骤名")
                meta["parent_step"] = step
        ancestor = parent.get("parent_id")

    for directory, sibling in definitions():
        if (directory.name != task_id and sibling.get("parent_id") == parent_id
                and sibling["status"] != "已取消"):
            check(slot(sibling) != slot(meta), "父任务中已有同名进度项，请区分任务或步骤名")
    meta["parent_id"] = parent_id


def create(args):
    check(args.title.strip(), "标题不能为空")
    body = definition_body()
    meta = dict(title=args.title, project=args.project, status=ACTIVE)
    task_id = secrets.token_hex(8)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    with locked(ROOT):
        set_parent(task_id, meta, args.parent, args.for_step)
        # 目录与初始定义一同可见，查找不会遇到创建到一半的任务。
        with tempfile.TemporaryDirectory(dir=ROOT) as temp:
            write_file(Path(temp) / "definition.md", meta, body)
            os.rename(temp, ROOT / task_id)
    emit(id=task_id, **meta)


def show(args):
    directory = task_dir(args.id)
    if args.definition_only:
        meta, body, _ = read_file(directory / "definition.md")
        meta.pop("revision")
        emit(id=args.id, **meta)
        print(body)
        return
    header, body, progress = snapshot(directory)
    emit(**header)
    print("## 当前定义\n\n" + body)
    if progress:
        if header["status"] != ACTIVE:
            print("\n## 历史状态（以用户收尾决定为准）")
        elif header["stale"]:
            print("\n## 旧状态（定义已变化，按影响复核后再使用）")
        else:
            print("\n## 工作状态")
        print("\n" + progress)


def plan_phase(remaining, done):
    if not remaining:
        return "待确认"
    # 后续尚未开始的步骤不能掩盖当前阻塞或待决事项。
    for phase in (ACTIVE, "阻塞", "待确认"):
        if phase in remaining:
            return phase
    return ACTIVE if done else "未开始"


def summarize(task_id, children, summaries):
    header, _, _ = snapshot(task_dir(task_id))
    row = {k: header[k] for k in ("id", "title", "status", "parent_id") if k in header}
    steps = header.get("steps", [])
    if header["stale"]:
        row["stale"] = True
        steps = []

    # 字典保留步骤顺序。子任务替代同名步骤，未排入计划的子任务追加在末尾。
    items = {name: dict(name=name, phase=phase) for phase, name in steps}
    cancelled = []
    for child_id, child in sorted(children, key=lambda pair: slot(pair[1])):
        if child["status"] == "已取消":
            cancelled.append(dict(id=child_id, title=child["title"]))
            continue
        name = slot(child)
        check("id" not in items.get(name, {}), f"子任务进度项重复：{name}")
        summary = summaries[child_id]
        item = {k: summary[k] for k in ("id", "title", "phase", "done", "total", "stale") if k in summary}
        items[name] = dict(name=name, **item)
    if cancelled:
        row["cancelled"] = cancelled

    row["phase"] = header["status"]
    if items and not header["stale"]:
        remaining = [item["phase"] for item in items.values() if item["phase"] != "已完成"]
        row.update(done=len(items) - len(remaining), total=len(items))
        if header["status"] == ACTIVE:
            row["phase"] = plan_phase(remaining, row["done"])
    elif not header["stale"] and header["status"] == ACTIVE:
        row["phase"] = header.get("phase", ACTIVE)
    row["items"] = list(items.values())
    return row


def progress(args):
    task_dir(args.id)
    children = defaultdict(list)
    rows = {}
    with locked(ROOT, shared=True):
        for directory, meta in definitions():
            if "parent_id" in meta:
                children[meta["parent_id"]].append((directory.name, meta))
        # 先算子项再算父项。向上传递阻塞和待确认状态，不把孙项数量加到父级。
        order = [args.id]
        seen = set()
        for task_id in order:
            check(task_id not in seen, "父子关系存在环")
            seen.add(task_id)
            order.extend(cid for cid, child in children[task_id] if args.tree or child["status"] != "已取消")
        for task_id in reversed(order):
            rows[task_id] = summarize(task_id, children[task_id], rows)
    # 展开也沿用计划顺序，取消的子任务单列在同层末尾。
    visible = [args.id]
    for task_id in visible:
        row = rows[task_id]
        emit(**row)
        if args.tree:
            visible.extend(item["id"] for item in row["items"] if "id" in item)
            visible.extend(item["id"] for item in row.get("cancelled", []))


def change(args):
    directory = task_dir(args.id)
    if args.command == "revise":
        body = definition_body()
    elif args.command == "update":
        body = input_body()

    # 关系统一加排他锁。不同任务的进展更新可并行，不能与改挂交错。
    with locked(ROOT, shared=args.command in ("update", "revise")), locked(directory):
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
            if args.step:
                validate_steps(args.step)
                info.pop("phase", None)
                info["steps"] = args.step
            elif args.clear_steps:
                info.pop("steps", None)
            if args.phase:
                check(not info.get("steps"), "已有步骤时请更新步骤状态，或用 --clear-steps 改为单一状态")
                info["phase"] = args.phase
            info["based_on"] = dv
            write_file(state, info, body)
        elif args.command == "parent":
            parent_id = None if args.parent == "-" else args.parent
            previous = meta.copy()
            set_parent(args.id, meta, parent_id, args.for_step)
            if previous != meta:
                write_file(definition, meta, current)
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
    emit(id=args.id, status=meta["status"])


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    search = commands.add_parser("find", help="按 ID、标题、项目或工作区线索筛选")
    search.add_argument("terms", nargs="*")
    new = commands.add_parser("create", help="按用户要求建任务，标准输入提供定义")
    new.add_argument("title")
    new.add_argument("--project", default="")
    new.add_argument("--parent", help="父任务 ID")
    new.add_argument("--for-step", help="对应的父任务步骤名，默认同标题")
    summary = commands.add_parser("progress", help="按直接步骤和子任务汇总进度")
    summary.add_argument("id")
    summary.add_argument("--tree", action="store_true", help="逐层展开后代任务")
    view = commands.add_parser("show", help="读取定义、状态和写入所需的双版本")
    view.add_argument("id")
    view.add_argument("--definition-only", action="store_true")
    for name, help_text in (("update", "替换工作状态"), ("revise", "按用户决定修订定义"),
                            ("parent", "关联或解除父任务"),
                            ("close", "按用户决定结束任务")):
        edit = commands.add_parser(name, help=help_text, allow_abbrev=False)
        edit.add_argument("id")
        edit.add_argument("version", help="最近一次完整 show 返回的 version")
        if name == "update":
            edit.add_argument("--where", help="项目、工作区或分支定位线索")
            edit.add_argument("--rechecked", action="store_true", help="已根据新定义复核旧状态")
            edit.add_argument("--phase", choices=PHASES, help="没有可计数项时的当前状态")
            steps = edit.add_mutually_exclusive_group()
            steps.add_argument("--step", nargs=2, action="append", metavar=("状态", "名称"),
                               help="逐项传入完整有序步骤，省略则沿用原步骤")
            steps.add_argument("--clear-steps", action="store_true", help="清空本地步骤，保留子任务")
        if name == "parent":
            edit.add_argument("parent", help="新父任务 ID，传 - 解除关联")
            edit.add_argument("--for-step", help="对应的父任务步骤名，默认同标题")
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
    elif args.command == "progress":
        progress(args)
    else:
        change(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(f"错误：{error}")
