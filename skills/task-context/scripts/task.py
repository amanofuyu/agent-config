#!/usr/bin/env python3
"""在 WSL 本地查找和维护任务。正文从标准输入读取，版本由文件内容计算。"""

import argparse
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
ORIGINAL_SEPARATOR = f"\n\n{ORIGINAL}\n\n"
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


def references(steps):
    return [step["task_id"] for step in steps if isinstance(step, dict)]


def validate_steps(steps):
    check(isinstance(steps, list), "步骤须为有序列表")
    for step in steps:
        if isinstance(step, dict):
            child = step.get("task_id")
            check(len(step) == 1 and isinstance(child, str) and TASK_ID.fullmatch(child), "子任务引用须为完整 ID")
            continue
        check(isinstance(step, list) and len(step) == 2, "每步须有状态和名称")
        phase, name = step
        check(phase in STEP_PHASES, f"步骤状态须为 {'、'.join(STEP_PHASES)}")
        check(isinstance(name, str) and name.strip(), "请提供有效步骤名")
    ids = references(steps)
    check(len(ids) == len(set(ids)), "子任务不能重复引用")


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
        check(not {"parent_id", "parent_step"}.intersection(meta), f"旧版父子关系需先迁移：{path}")
        check(meta.keys() <= {"title", "project", "status", "revision"}, error)
        check(meta.get("title", "").strip() and meta.get("status") in (ACTIVE, *CLOSED), error)
    else:
        check(meta.keys() <= {"based_on", "where", "revision", "steps", "phase"}, error)
        check(re.fullmatch(r"[0-9a-f]{24}", meta.get("based_on", "")), error)
        check(meta.get("phase", ACTIVE) in PHASES, error)
        validate_steps(meta.get("steps", []))
    check(re.fullmatch(r"[0-9a-f]{16}", meta.get("revision", "")), error)
    if header_only:
        return meta, "", None
    # 只有子任务计划时，状态可没有额外的文字说明。
    check(body.strip() or ("steps" in meta and body == "\n\n"), error)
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


def task_index():
    """只读首行，反查归属。先检查定义，避免漏算尚未迁移的旧版子任务。"""
    records, parents = {}, {}
    for path in sorted(ROOT.iterdir()):
        if not TASK_ID.fullmatch(path.name):
            continue
        directory = task_dir(path.name)
        meta, _, _ = read_file(directory / "definition.md", header_only=True)
        state, _, _ = read_file(directory / "state.md", header_only=True)
        records[path.name] = dict(id=path.name, title=meta["title"], project=meta.get("project", ""),
                                  where=state.get("where", ""), status=meta["status"])
        for child in references(state.get("steps", [])):
            check(child not in parents, f"子任务 {child} 存在多个父任务")
            parents[child] = path.name
    return records, parents


def find(terms):
    if not ROOT.exists():
        return
    with locked(ROOT, shared=True):
        records, parents = task_index()
    for task_id, fields in records.items():
        context = " ".join(fields[k] for k in ("id", "title", "project", "where")).casefold()
        if all(term.casefold() in context for term in terms):
            if task_id in parents:
                fields["parent_id"] = parents[task_id]
            emit(**fields)


def input_body():
    body = sys.stdin.read().strip()
    check(body, "请从标准输入提供非空 Markdown 正文")
    return body


def definition_body():
    body = input_body()
    check(ORIGINAL not in body.splitlines(), f"请只提供当前定义，保留标题由脚本管理：{ORIGINAL}")
    return body


def snapshot(directory, parents):
    definition = directory / "definition.md"
    before = read_file(definition)
    state, progress, sv = read_file(directory / "state.md")
    check(read_file(definition) == before, "读取期间定义已变化，请重读")
    meta, body, dv = before
    stale = bool(state) and state["based_on"] != dv
    meta.pop("revision")
    state.pop("revision", None)
    header = dict(id=directory.name, **meta, version=f"{dv}:{sv}", stale=stale, **state)
    if directory.name in parents:
        header["parent_id"] = parents[directory.name]
    return header, body, progress


def create(args):
    check(args.title.strip(), "标题不能为空")
    body = definition_body()
    meta = dict(title=args.title, project=args.project, status=ACTIVE)
    task_id = secrets.token_hex(8)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    with locked(ROOT):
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
        header = dict(id=args.id, **meta)
        progress = ""
    else:
        with locked(ROOT, shared=True):
            _, parents = task_index()
            header, body, progress = snapshot(directory, parents)
    emit(**header)
    if args.current_only:
        body = body.partition(ORIGINAL_SEPARATOR)[0]
    print(body if args.definition_only else "## 当前定义\n\n" + body)
    if progress:
        if header["status"] != ACTIVE:
            print("\n## 历史状态（以用户收尾决定为准）")
        elif header["stale"]:
            print("\n## 旧状态（定义或归属已变化，按影响复核后再使用）")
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


def summarize(header, summaries):
    row = {k: header[k] for k in ("id", "title", "status", "parent_id") if k in header}
    items = []
    for step in header.get("steps", []):
        if isinstance(step, list):
            if not header["stale"]:
                items.append(dict(phase=step[0], name=step[1]))
            continue
        child = summaries[step["task_id"]]
        if child["status"] == "已取消":
            row.setdefault("cancelled", []).append(dict(id=child["id"], title=child["title"]))
            continue
        items.append({k: child[k] for k in ("id", "title", "phase", "done", "total", "stale") if k in child})

    row["phase"] = header["status"]
    if header["stale"]:
        row["stale"] = True
    elif items:
        remaining = [item["phase"] for item in items if item["phase"] != "已完成"]
        row.update(done=len(items) - len(remaining), total=len(items))
        if header["status"] == ACTIVE:
            row["phase"] = plan_phase(remaining, row["done"])
    elif header["status"] == ACTIVE:
        row["phase"] = header.get("phase", ACTIVE)
    row["items"] = items
    return row


def progress(args):
    task_dir(args.id)
    with locked(ROOT, shared=True):
        _, parents = task_index()
        # 按计划顺序逐层读取，逆序汇总。子任务只占父级一项。
        order = [args.id]
        headers = {}
        for task_id in order:
            check(task_id not in headers, "任务引用存在环")
            header, _, _ = snapshot(task_dir(task_id), parents)
            headers[task_id] = header
            order.extend(references(header.get("steps", [])))
        rows = {}
        for task_id in reversed(order):
            rows[task_id] = summarize(headers[task_id], rows)
    for task_id in order if args.tree else [args.id]:
        emit(**rows[task_id])


def editable(directory, expected):
    meta, current, dv = read_file(directory / "definition.md")
    info, notes, sv = read_file(directory / "state.md")
    check(expected == f"{dv}:{sv}", "版本冲突，重读定义和状态后再合并")
    check(meta["status"] == ACTIVE, "任务已结束，不能继续写入")
    return meta, current, dv, info, notes


def plan(task_id, expected):
    directory = task_dir(task_id)
    _, _, dv, info, notes = editable(directory, expected)
    check(not info or info["based_on"] == dv, "请先复核父任务的旧状态和计划")
    info["based_on"] = dv
    info.setdefault("steps", [])
    return directory / "state.md", info, notes


def change_link(args):
    child_path = task_dir(args.child) / "definition.md"
    # 根目录排他锁覆盖全部校验和写入，普通更新只会保留或重排已有引用。
    with locked(ROOT):
        _, parents = task_index()
        child, body, _ = read_file(child_path)
        target, info, notes = plan(args.id, args.version)
        steps = info["steps"]
        source = None
        ref = {"task_id": args.child}
        if args.command == "unlink":
            check(ref in steps, "该子任务不在指定父任务中")
            steps.remove(ref)
        else:
            check(child["status"] == ACTIVE, "不能新关联已结束的子任务")
            old = parents.get(args.child)
            check(old != args.id, "父任务已包含该子任务")
            check(old == (args.source[0] if args.source else None), "归属不符，改挂请指定原父任务及版本")
            seen = {args.child}
            ancestor = args.id
            while ancestor is not None:
                check(ancestor not in seen, "父子关系不能成环")
                seen.add(ancestor)
                ancestor = parents.get(ancestor)
            if args.replace is None:
                steps.append(ref)
            else:
                pos = args.replace - 1
                check(0 <= pos < len(steps) and isinstance(steps[pos], list), "只能替换指定位置的普通步骤")
                steps[pos] = ref
            info.pop("phase", None)
            if args.source:
                source = plan(*args.source)
                source[1]["steps"].remove(ref)

        # 只刷新进行中子任务的修订号，避免改挂后又移回原处时旧版本重新有效。
        if child["status"] == ACTIVE:
            write_file(child_path, child, body)
        if source:
            write_file(*source)
        try:
            write_file(target, info, notes)
        except OSError as exc:
            if args.command == "unlink":
                raise
            raise ValueError(f"新关联未写入，子任务 {args.child} 独立保留，请重读后重新关联：{exc}") from exc
    emit(id=args.id, child=args.child, command=args.command)


def change(args):
    directory = task_dir(args.id)
    if args.command == "revise":
        body = definition_body()
    elif args.command == "update":
        body = input_body()

    # 关系统一加排他锁。不同任务的进展更新可并行，不能与改挂交错。
    with locked(ROOT, shared=args.command != "close"), locked(directory):
        definition = directory / "definition.md"
        state = directory / "state.md"
        meta, current, dv, info, _ = editable(directory, args.version)
        if args.command == "update":
            check(not info or info["based_on"] == dv or args.rechecked,
                  "定义或归属已变化，按影响复核后才能使用 --rechecked")
            if args.where is not None:
                info["where"] = args.where
            if args.step:
                steps = [{"task_id": name} if phase == "子任务" else [phase, name]
                         for phase, name in args.step]
                validate_steps(steps)
                check(set(references(steps)) == set(references(info.get("steps", []))),
                      "进度更新必须保留全部子任务，变更关联请使用 link 或 unlink")
                info.pop("phase", None)
                info["steps"] = steps
            elif args.clear_steps:
                info["steps"] = [s for s in info.get("steps", []) if isinstance(s, dict)]
            if args.phase:
                for step in info.get("steps", []):
                    check(isinstance(step, dict), "已有步骤时请更新步骤状态，或用 --clear-steps 清空普通步骤")
                    path = task_dir(step["task_id"]) / "definition.md"
                    child, _, _ = read_file(path, header_only=True)
                    check(child["status"] == "已取消", "仍有计入进度的子任务，请按计划汇总")
                info["phase"] = args.phase
            info["based_on"] = dv
            write_file(state, info, body)
        elif args.command == "revise":
            # 首次变化才单独保留原始定义，以后只替换当前部分。
            _, _, original = current.partition(ORIGINAL_SEPARATOR)
            original = original or current
            if original != body:
                body += ORIGINAL_SEPARATOR + original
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
    for name, help_text in (("link", "追加子任务或原位替换普通步骤"), ("unlink", "解除子任务关联")):
        link = commands.add_parser(name, help=help_text, allow_abbrev=False)
        link.add_argument("id", help="父任务 ID")
        link.add_argument("version", help="父任务当前版本")
        link.add_argument("child", help="子任务 ID")
        if name == "link":
            link.add_argument("--replace", type=int, help="按完整计划中的位置替换普通步骤，从 1 开始")
            link.add_argument("--from", dest="source", nargs=2, metavar=("原父ID", "原父版本"), help="改挂已有子任务")
    summary = commands.add_parser("progress", help="按直接步骤和子任务汇总进度")
    summary.add_argument("id")
    summary.add_argument("--tree", action="store_true", help="逐层展开后代任务")
    view = commands.add_parser("show", help="读取定义、状态和写入所需的双版本")
    view.add_argument("id")
    view.add_argument("--definition-only", action="store_true", help="仅读定义，不读工作状态")
    view.add_argument("--current-only", action="store_true", help="省略创建时的定义，可与 --definition-only 合用")
    for name, help_text in (("update", "替换工作状态"), ("revise", "按用户决定修订定义"),
                            ("close", "按用户决定结束任务")):
        edit = commands.add_parser(name, help=help_text, allow_abbrev=False)
        edit.add_argument("id")
        edit.add_argument("version", help="最近一次读取当前定义和状态的 show 返回的 version")
        if name == "update":
            edit.add_argument("--where", help="项目、工作区或分支定位线索")
            edit.add_argument("--rechecked", action="store_true", help="已根据新定义复核旧状态")
            edit.add_argument("--phase", choices=PHASES, help="没有可计数项时的当前状态")
            steps = edit.add_mutually_exclusive_group()
            steps.add_argument("--step", nargs=2, action="append", metavar=("状态", "名称"),
                               help="传入完整有序步骤，引用写作 --step 子任务 ID，省略则沿用原计划")
            steps.add_argument("--clear-steps", action="store_true", help="清空本地步骤，保留子任务")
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
    elif args.command in ("link", "unlink"):
        change_link(args)
    else:
        change(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(f"错误：{error}")
