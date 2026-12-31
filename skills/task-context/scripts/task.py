#!/usr/bin/env python3
"""在 WSL 本地查找和维护任务。正文从标准输入读取，版本由文件内容计算。"""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
from graphlib import CycleError, TopologicalSorter
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

# -I 运行时也从技能自身目录加载，不依赖调用方的工作区。
if __name__ == "__main__":
    sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import gg_work
sys.path.pop(0)


ROOT = Path.home() / ".local/share/agent-tasks"
TASK_ID = re.compile(r"[0-9a-f]{16}")
ORIGINAL = "## 创建时的定义"
ORIGINAL_SEPARATOR = f"\n\n{ORIGINAL}\n\n"
ACTIVE = "进行中"
CLOSED = ("已完成", "已取消")
PHASES = ("未开始", ACTIVE, "待确认", "阻塞")
STEP_PHASES = (*PHASES, "已完成")
STAGES = ("需求讨论", "Spec", "实施计划", "实施与验证", "审查", "交付与验收")
TICKET_ID = re.compile(r"T(?:0[1-9]|[1-9][0-9]+)")
TICKET_PHASES = (*STEP_PHASES, "已取消")
CHANGE_FIELDS = ("change", "reason", "decision", "impact")
WORKSPACE_FIELDS = ("repository", "worktree", "branch")
REPOSITORY = re.compile(r"[\w.-]+(?:/[\w.-]+)*")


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


def references(steps, key="task_id"):
    return [step[key] for step in steps if isinstance(step, dict) and key in step]


def ordinary_steps(steps):
    """忽略顺序，保留普通步骤的名称、状态和重复次数。"""
    return sorted(step for step in steps if isinstance(step, list))


def validate_steps(steps):
    check(isinstance(steps, list), "步骤须为有序列表")
    for step in steps:
        if isinstance(step, dict):
            if "ticket_id" in step:
                ticket = step["ticket_id"]
                check(len(step) == 1 and isinstance(ticket, str) and TICKET_ID.fullmatch(ticket), "无效的 Ticket 引用")
                continue
            child = step.get("task_id")
            check(len(step) == 1 and isinstance(child, str) and TASK_ID.fullmatch(child), "子任务引用须为完整 ID")
            continue
        check(isinstance(step, list) and len(step) == 2, "每步须有状态和名称")
        phase, name = step
        check(phase in STEP_PHASES, f"步骤状态须为 {'、'.join(STEP_PHASES)}")
        check(isinstance(name, str) and name.strip(), "请提供有效步骤名")
    ids = references(steps)
    check(len(ids) == len(set(ids)), "子任务不能重复引用")
    tickets = references(steps, "ticket_id")
    check(len(tickets) == len(set(tickets)), "Ticket 不能重复引用")


def validate_ticket(meta):
    check(meta.keys() <= {"title", "phase", "after", "spec", "revision", "note", "evidence"},
          "Ticket 字段有误")
    check(meta.get("title", "").strip() and meta.get("phase") in TICKET_PHASES, "需要标题和有效的 Ticket 状态")
    check(re.fullmatch(r"[1-9]\d*", meta.get("spec", "")), "缺少 Ticket 对应的 Spec 版本")
    after = meta.get("after")
    check(isinstance(after, list) and all(isinstance(t, str) and TICKET_ID.fullmatch(t) for t in after)
          and len(set(after)) == len(after), "请提供不重复的前置 Ticket ID")
    if meta["phase"] == "已完成":
        check(meta.get("evidence", "").strip(), "完成 Ticket 需要 --evidence 验证证据")
    if meta["phase"] in ("阻塞", "待确认", "已取消"):
        check(meta.get("note", "").strip(), "请用 --note 说明阻塞、待决事项或取消原因")


def validate_graph(tickets):
    graph = TopologicalSorter()
    for key, ticket in tickets.items():
        validate_ticket(ticket)
        for dep in ticket["after"]:
            check(dep in tickets, f"{key} 的前置 Ticket {dep} 不存在")
            phase = tickets[dep]["phase"]
            check(phase != "已取消" or ticket["phase"] == "已取消", f"请先调整 {key} 对 {dep} 的依赖")
            if ticket["phase"] in (ACTIVE, "已完成"):
                check(phase == "已完成", f"{key} 的前置 Ticket {dep} 尚未完成")
        graph.add(key, *ticket["after"])
    try:
        graph.prepare()
    except CycleError as exc:
        raise ValueError("Ticket 依赖成环：" + " → ".join(exc.args[1])) from exc


def read_file(path, header_only=False):
    """查找只读首行。缺少状态是合法的，损坏的文件不能当作空白记录。"""
    try:
        check(stat.S_ISREG(path.lstat().st_mode), f"需要非链接的普通文件：{path}")
        with path.open(encoding="utf-8", newline="") as stream:
            line = stream.readline()
            body = "" if header_only else stream.read()
    except FileNotFoundError:
        if path.name in ("state.md", "discussion.md"):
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
    check(all(isinstance(v, str) for k, v in meta.items() if k not in ("steps", "after")), error)
    if path.name == "definition.md" or path.parent.name == "revisions":
        check(not {"parent_id", "parent_step"}.intersection(meta), f"旧版父子关系需先迁移：{path}")
        keys = {"title", "project", "status", "revision"}
        if "spec" in meta:
            keys.update(("spec", "recorded_at"))
            check(re.fullmatch(r"[1-9]\d*", meta["spec"]) and meta.get("recorded_at"), error)
            if meta["spec"] != "1":
                keys.update(CHANGE_FIELDS)
                check(all(meta.get(key, "").strip() for key in CHANGE_FIELDS), error)
        check(meta.keys() <= keys, error)
        check(meta.get("title", "").strip() and meta.get("status") in (ACTIVE, *CLOSED), error)
    elif path.name == "discussion.md":
        check(meta.keys() == {"revision"}, error)
    elif path.parent.name == "tickets":
        validate_ticket(meta)
    else:
        check(meta.keys() <= {"based_on", "parent_basis", "where", "revision", "steps", "phase", "stage"}, error)
        check(re.fullmatch(r"[0-9a-f]{24}", meta.get("based_on", "")), error)
        if "parent_basis" in meta:
            check(re.fullmatch(r"[0-9a-f]{16}@[1-9]\d*", meta["parent_basis"]), error)
        check(meta.get("phase", ACTIVE) in PHASES, error)
        check("stage" not in meta or meta["stage"] in STAGES, error)
        validate_steps(meta.get("steps", []))
    check(re.fullmatch(r"[0-9a-f]{16}", meta.get("revision", "")), error)
    if header_only:
        return meta, "", None
    # 只有计划引用时，状态可没有额外的文字说明。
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
    atomic_write(path, text)


def atomic_write(path, text):
    temp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with temp:
            temp.write(text.encode())
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def unique_fields(pairs):
    fields = dict(pairs)
    check(len(fields) == len(pairs), "关联 JSON 字段不能重复")
    return fields


def workspace_json(text):
    return json.loads(text, object_pairs_hook=unique_fields)


def validate_workspaces(items):
    check(isinstance(items, list), "workspaces 须为列表")
    seen = set()
    for item in items:
        check(isinstance(item, dict) and "repository" in item and item.keys() <= set(WORKSPACE_FIELDS),
              "工作区须包含 repository，可选 worktree 和 branch")
        check(all(isinstance(v, str) and v and v == v.strip() and v.isprintable() for v in item.values()),
              "工作区字段须为非空文本，未知字段请省略")
        repo = item["repository"]
        check(REPOSITORY.fullmatch(repo) and not {".", ".."}.intersection(repo.split("/")),
              "请使用稳定仓库标识，不要填路径、远端 URL 或凭据")
        if "worktree" in item:
            path = Path(item["worktree"])
            check(path.is_absolute() and ".." not in path.parts and str(path) == item["worktree"],
                  "worktree 须为工作树根目录的规范绝对路径")
        if "branch" in item:
            branch = item["branch"]
            check(not branch.startswith(("-", "refs/")) and branch != "HEAD" and not branch.endswith(".")
                  and not re.search(r"[ ~^:?*[\]\\]|\.\.|@\{", branch)
                  and all(part and not part.startswith(".") and not part.endswith(".lock")
                          for part in branch.split("/")), "branch 须为有效的目标分支短名")
        key = tuple(item.get(k) for k in WORKSPACE_FIELDS)
        check(key not in seen, "工作区不能重复")
        seen.add(key)


def read_associations(path, key, empty, validate):
    try:
        check(stat.S_ISREG(path.lstat().st_mode), f"需要非链接的普通文件：{path}")
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_fields)
    except FileNotFoundError:
        return empty, None
    check(isinstance(data, dict) and data.keys() == {"revision", key}
          and isinstance(data["revision"], str) and re.fullmatch(r"[0-9a-f]{16}", data["revision"]),
          f"关联记录格式有误：{path}")
    validate(data[key])
    return data[key], version(path, data, "")


def read_workspaces(directory):
    return read_associations(directory / "workspaces.json", "workspaces", [], validate_workspaces)


def read_gg_work(directory):
    return read_associations(directory / "gg-work.json", "gg_work", {}, gg_work.validate_links)


def write_workspaces(directory, items):
    validate_workspaces(items)
    # 清空也保留修订号，避免关联改回原状后旧版本重新有效。
    data = dict(revision=secrets.token_hex(8), workspaces=items)
    atomic_write(directory / "workspaces.json", json.dumps(data, ensure_ascii=False) + "\n")


def write_gg_work(directory, links):
    gg_work.validate_links(links)
    data = dict(revision=secrets.token_hex(8), gg_work=links)
    atomic_write(directory / "gg-work.json", json.dumps(data, ensure_ascii=False) + "\n")


def repository_name(origin, common, repositories):
    """只提取仓库名。不同协议和工作树别名不影响同源副本的建议标识。"""
    if origin:
        if "://" in origin:
            url = urlsplit(origin)
            host, path = url.hostname, url.path
        else:
            server, _, path = origin.rpartition(":")
            host = server.rsplit("@", 1)[-1].lower()
        if host:
            scoped = host + "/" + path.strip("/").removesuffix(".git")
            if scoped in repositories:
                return scoped
        name = Path(path).name.removesuffix(".git")
    else:
        git_dir = Path(common)
        name = git_dir.parent.name if git_dir.name == ".git" else git_dir.name.removesuffix(".git")
    check(REPOSITORY.fullmatch(name) and name not in (".", ".."), "请人工核对仓库标识")
    return name


def current_workspace(repositories=()):
    def git(*args, optional=False):
        result = subprocess.run(["git", *args], capture_output=True, text=True, timeout=3)
        if optional and result.returncode == 1:
            return ""
        result.check_returncode()
        return result.stdout.removesuffix("\n")

    root, common = git("rev-parse", "--show-toplevel", "--path-format=absolute", "--git-common-dir").splitlines()
    origin = git("config", "--get", "remote.origin.url", optional=True)
    head = git("symbolic-ref", "--quiet", "HEAD", optional=True)
    return dict(repository=repository_name(origin, common, repositories), worktree=root,
                branch=head.removeprefix("refs/heads/") or None)


def matches(item, filters):
    return all(item.get(k) == v for k, v in filters.items())


def check_workspace(header):
    if not header["workspaces"]:
        return
    try:
        current = current_workspace({item["repository"] for item in header["workspaces"]})
    except (OSError, ValueError, subprocess.SubprocessError):
        header["workspace_warning"] = "无法核实当前 Git 环境，请核对任务关联"
        return
    header["current_workspace"] = current
    if not any(matches(current, item) for item in header["workspaces"]):
        header["workspace_warning"] = "当前 Git 环境与任务关联不符，请核对仓库、工作树和目标分支"


def subdir(directory, name, *, create=False):
    path = directory / name
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
    check(not path.is_symlink() and path.is_dir(), f"需要非链接的目录：{path}")
    return path


def read_work(directory):
    """讨论和 Ticket 可独立改写，纳入同一个乐观锁。旧任务保持原版本格式。"""
    info, notes, sv = read_file(directory / "state.md")
    _, discussion, mv = read_file(directory / "discussion.md")
    tickets, versions = {}, {}
    for key in references(info.get("steps", []), "ticket_id"):
        meta, _, tv = read_file(subdir(directory, "tickets") / f"{key}.md")
        meta.pop("revision")
        tickets[key] = meta
        versions[key] = tv
    if versions:
        validate_graph(tickets)
    if versions or discussion:
        sv = version(directory / "state.md", versions, [sv, mv])
    workspaces, wv = read_workspaces(directory)
    if wv:
        sv = version(directory / "workspaces.json", {}, [sv, wv])
    links, gv = read_gg_work(directory)
    if gv:
        sv = version(directory / "gg-work.json", {}, [sv, gv])
    return info, notes, sv, tickets, discussion, workspaces, links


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
                                  where=state.get("where", ""), status=meta["status"],
                                  workspaces=read_workspaces(directory)[0])
        links, _ = read_gg_work(directory)
        if links:
            records[path.name]["gg_work"] = list(links)
        for child in references(state.get("steps", [])):
            check(child not in parents, f"子任务 {child} 存在多个父任务")
            parents[child] = path.name
    return records, parents


def find(terms, filters, refs):
    gg_work.validate_refs(refs)
    if not ROOT.exists():
        return
    with locked(ROOT, shared=True):
        records, parents = task_index()
    for task_id, fields in records.items():
        items = fields["workspaces"]
        if filters and not any(matches(item, filters) for item in items):
            continue
        linked = fields.get("gg_work", [])
        if not all(ref in linked for ref in refs):
            continue
        words = [fields[k] for k in ("id", "title", "project", "where")]
        words.extend(linked)
        words.extend(value for item in items for value in item.values())
        context = " ".join(words).casefold()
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


def parent_spec(parent_id):
    """绑定父任务 ID，避免改挂后把同号 Spec 当作原有依据。"""
    if parent_id:
        meta, _, _ = read_file(task_dir(parent_id) / "definition.md", header_only=True)
        if "spec" in meta:
            return f"{parent_id}@{meta['spec']}"
    return None


def snapshot(directory, parents):
    meta, body, dv = read_file(directory / "definition.md")
    state, progress, sv, tickets, discussion, workspaces, links = read_work(directory)
    stale = bool(state) and state["based_on"] != dv
    meta.pop("revision")
    state.pop("revision", None)
    header = dict(id=directory.name, **meta, version=f"{dv}:{sv}", stale=stale, workspaces=workspaces, **state)
    if links:
        header["gg_work"] = list(links)
        header["gg_work_checked_at"] = {ref: row and row["generated_at"] for ref, row in links.items()}
    if tickets:
        header["tickets"] = tickets
    if discussion:
        header["discussion"] = True
    if directory.name in parents:
        header["parent_id"] = parents[directory.name]
        current = parent_spec(header["parent_id"])
        if current:
            header["parent_spec"] = current
    if meta["status"] == ACTIVE and "parent_basis" in state and state["parent_basis"] != header.get("parent_spec"):
        header["parent_review"] = True
    return header, body, progress, discussion


def spec_fields(number):
    return dict(spec=str(number), recorded_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))


def revision(directory, number):
    path = subdir(directory, "revisions") / f"v{number}.md"
    meta, body, _ = read_file(path)
    check(meta.get("spec") == str(number), f"Spec 历史版本不匹配：{path}")
    return meta, body


def history(args):
    directory = task_dir(args.id)
    with locked(directory, shared=True):
        current, body, _ = read_file(directory / "definition.md")
        check("spec" in current, "该任务尚无正式 Spec")
        latest = int(current["spec"])
        check(args.spec is None or 1 <= args.spec <= latest, "没有指定的 Spec 版本")
        for n in ([args.spec] if args.spec else range(1, latest + 1)):
            meta, text = (current, body) if n == latest else revision(directory, n)
            emit(**{k: meta[k] for k in ("spec", "recorded_at", *CHANGE_FIELDS) if k in meta})
            if args.spec:
                print(text.partition(ORIGINAL_SEPARATOR)[0])


def create(args):
    check(args.title.strip(), "标题不能为空")
    gg_work.validate_refs(args.gg_work)
    body = definition_body()
    meta = dict(title=args.title, project=args.project, status=ACTIVE)
    if args.spec:
        meta.update(spec_fields(1))
    task_id = secrets.token_hex(8)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    with locked(ROOT):
        # 目录与初始定义一同可见，查找不会遇到创建到一半的任务。
        with tempfile.TemporaryDirectory(dir=ROOT) as temp:
            write_file(Path(temp) / "definition.md", meta, body)
            if args.workspace:
                write_workspaces(Path(temp), args.workspace)
            if args.gg_work:
                write_gg_work(Path(temp), dict.fromkeys(args.gg_work))
            os.rename(temp, ROOT / task_id)
    emit(id=task_id, **meta)


def show_ticket_definition(directory, key):
    # 只查计划引用和指定契约，避免把交接、实施结论或其他 Ticket 带入独立审查。
    with locked(ROOT, shared=True), locked(directory, shared=True):
        state, _, _ = read_file(directory / "state.md", header_only=True)
        check(key in references(state.get("steps", []), "ticket_id"), "计划中没有指定的 Ticket")
        meta, _, _ = read_file(directory / "definition.md", header_only=True)
        check("spec" in meta, "Ticket 所属任务缺少正式 Spec，请核对任务定义")
        ticket, body, _ = read_file(subdir(directory, "tickets") / f"{key}.md")
    contract = {field: ticket[field] for field in ("title", "spec", "after")}
    emit(id=directory.name, spec=meta["spec"], ticket_id=key, ticket=contract)
    print(body)


def show(args):
    directory = task_dir(args.id)
    if args.definition_only:
        if args.ticket is not None:
            return show_ticket_definition(directory, args.ticket)
        meta, body, _ = read_file(directory / "definition.md")
        meta.pop("revision")
        header = dict(id=args.id, **meta)
        progress = ""
    else:
        with locked(ROOT, shared=True), locked(directory, shared=True):
            _, parents = task_index()
            header, body, progress, discussion = snapshot(directory, parents)
            fields = ("id", "status", "version", "spec", "stale", "parent_id", "parent_spec",
                      "parent_basis", "parent_review")
            if args.discussion or args.ticket is not None:
                view = {k: header[k] for k in fields if k in header}
                if args.discussion:
                    check(discussion, "该任务没有独立的决策地图")
                    emit(**view)
                    print(discussion)
                else:
                    check(args.ticket in header.get("tickets", {}), "计划中没有指定的 Ticket")
                    _, text, _ = read_file(subdir(directory, "tickets") / f"{args.ticket}.md")
                    emit(**view, ticket_id=args.ticket, ticket=header["tickets"][args.ticket])
                    print(text)
                return
        check_workspace(header)
        if args.brief:
            fields += ("title", "project", "stage", "workspaces", "current_workspace", "workspace_warning")
            fields += ("gg_work", "gg_work_checked_at")
            emit(**{k: header[k] for k in fields if k in header})
            return
    emit(**header)
    if args.current_only:
        body = body.partition(ORIGINAL_SEPARATOR)[0]
    print(body if args.definition_only else "## 当前定义\n\n" + body)
    if progress:
        if header["status"] != ACTIVE:
            print("\n## 历史状态（以用户收尾决定为准）")
        elif header["stale"]:
            print("\n## 待复核状态（可接续复核，旧结论须核实后再使用）")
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
    row = {k: header[k] for k in ("id", "title", "status", "parent_id", "stage", "spec") if k in header}
    items = []
    tickets = header.get("tickets", {})
    if header.get("parent_review"):
        # 先核对共享约束。保留本任务的进度和证据，暂不推荐开工项。
        row["parent_review"] = True
    elif tickets and not header["stale"] and header["status"] == ACTIVE:
        row["ready"] = []
    for step in header.get("steps", []):
        if isinstance(step, list):
            if not header["stale"]:
                items.append(dict(phase=step[0], name=step[1]))
            continue
        if "ticket_id" in step:
            key = step["ticket_id"]
            ticket = tickets[key]
            if ticket["phase"] == "已取消":
                row.setdefault("cancelled", []).append(dict(id=key, title=ticket["title"]))
            elif not header["stale"]:
                waiting = [dep for dep in ticket["after"] if tickets[dep]["phase"] != "已完成"]
                item = dict(id=key, title=ticket["title"], phase=ticket["phase"])
                if waiting:
                    item["waiting_for"] = waiting
                elif ticket["phase"] == "未开始" and "ready" in row:
                    row["ready"].append(key)
                items.append(item)
            continue
        child = summaries[step["task_id"]]
        if child["status"] == "已取消":
            row.setdefault("cancelled", []).append(dict(id=child["id"], title=child["title"]))
            continue
        fields = ("id", "title", "stage", "phase", "done", "total", "stale", "parent_review")
        items.append({k: child[k] for k in fields if k in child})

    row["phase"] = header["status"]
    if header["stale"]:
        row["stale"] = True
    elif items:
        remaining = [item["phase"] for item in items if item["phase"] != "已完成"]
        row.update(done=len(items) - len(remaining), total=len(items))
        if header["status"] == ACTIVE:
            row["phase"] = header.get("phase", plan_phase(remaining, row["done"]))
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
            directory = task_dir(task_id)
            with locked(directory, shared=True):
                header, _, _, _ = snapshot(directory, parents)
            headers[task_id] = header
            order.extend(references(header.get("steps", [])))
        rows = {}
        for task_id in reversed(order):
            rows[task_id] = summarize(headers[task_id], rows)
    for task_id in order if args.tree else [args.id]:
        emit(**rows[task_id])


def editable(directory, expected):
    meta, current, dv = read_file(directory / "definition.md")
    info, notes, sv, tickets, _, _, _ = read_work(directory)
    check(expected == f"{dv}:{sv}", "版本冲突，重读定义和状态后再合并")
    check(meta["status"] == ACTIVE, "任务已结束，不能继续写入")
    return meta, current, dv, info, notes, tickets


def plan(task_id, expected):
    directory = task_dir(task_id)
    _, _, dv, info, notes, _ = editable(directory, expected)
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


def save_definition(directory, args, meta, current, body):
    previous, _, original = current.partition(ORIGINAL_SEPARATOR)
    if args.command == "publish":
        check("spec" not in meta, "已有正式 Spec，请按用户明确指令使用 revise")
        meta.update(spec_fields(1))
    elif "spec" in meta:
        changes = {key: getattr(args, key) for key in CHANGE_FIELDS}
        check(all(value and value.strip() for value in changes.values()),
              "修订 Spec 须提供 --change、--reason、--decision、--impact")
        check(previous != body, "当前 Spec 内容未变化")
        number = int(meta["spec"])
        # 先保存旧版，再原子替换当前定义。历史查询只认当前版本号之前的归档。
        archive = subdir(directory, "revisions", create=True) / f"v{number}.md"
        if archive.exists() or archive.is_symlink():
            saved, text = revision(directory, number)
            check(text == current and all(saved.get(k) == v for k, v in meta.items() if k != "revision"),
                  "已有归档与当前 Spec 不一致，请先核对")
        else:
            write_file(archive, meta, current)
        meta.update(spec_fields(number + 1), **changes)
    else:
        check(all(getattr(args, key) is None for key in CHANGE_FIELDS), "尚无正式 Spec，请先使用 publish")
    original = original or previous
    if original != body:
        body += ORIGINAL_SEPARATOR + original
    write_file(directory / "definition.md", meta, body)


def save_ticket(directory, args, spec, body, dv, info, notes, tickets):
    key = args.ticket_id
    check(spec, "先生成正式 Spec，再拆分实施 Ticket")
    check(TICKET_ID.fullmatch(key), "Ticket ID 从 T01 起，如 T01、T02、T100")
    check(all(isinstance(step, dict) for step in info.get("steps", [])), "请先核对并清理旧普通步骤")
    new = key not in tickets
    if new:
        check(body and args.title, "新增 Ticket 需要 --title 和交付、验收及验证说明正文")
        ticket = dict(phase="未开始", after=[])
    else:
        ticket = tickets[key]
        check(ticket["phase"] != "已取消", "已取消的 Ticket 仅供回顾，请使用新 ID")
    phase = args.phase or ticket["phase"]
    if phase != ticket["phase"]:
        ticket.pop("note", None)
        ticket.pop("evidence", None)
    if phase == "已完成" and (body or args.phase or ticket.get("spec") != spec):
        check(args.evidence, "确认完成或改变交付依据须提供验证证据，或先重新打开")
    ticket.update(spec=spec, phase=phase)
    for field in ("title", "after", "note", "evidence"):
        value = getattr(args, field)
        if value is not None:
            ticket[field] = value
    tickets[key] = ticket
    validate_graph(tickets)
    path = subdir(directory, "tickets", create=new) / f"{key}.md"
    if not new:
        write_file(path, ticket, body or read_file(path)[1])
        return
    check(not path.exists() and not path.is_symlink(), f"发现未关联的 Ticket 文件，请先核对：{path}")
    info.setdefault("steps", []).append({"ticket_id": key})
    info.setdefault("based_on", dv)  # 修改计划不能替代对旧状态的复核。
    info.pop("phase", None)
    write_file(path, ticket, body)
    try:
        write_file(directory / "state.md", info, notes)
    except OSError:
        path.unlink()
        raise


def update_state(args, info, dv, spec, tickets):
    stale = bool(info) and info["based_on"] != dv
    if args.keep_stale:
        check(stale, "仅在状态待复核时用 --keep-stale 保存交接")
        check(not (args.rechecked or args.stage or args.phase or args.step or args.clear_steps
                   or args.where is not None or args.parent_spec is not None or args.clear_parent_spec),
              "--keep-stale 只能替换交接正文")
        return
    if stale:
        check(args.rechecked, "定义或归属已变化，交接用 --keep-stale，完成复核后用 --rechecked")
        # 旧版的审查或待验收阶段可能已经失效，复核时重新指定。
        if info.pop("stage", None):
            info.pop("phase", None)
    if args.parent_spec is not None:
        _, parents = task_index()
        check(args.parent_spec == parent_spec(parents.get(args.id)), "请核实当前父任务及其正式 Spec 版本")
        info["parent_basis"] = args.parent_spec
    elif args.clear_parent_spec:
        info.pop("parent_basis", None)
    if args.where is not None:
        info["where"] = args.where
    if args.stage:
        info["stage"] = args.stage
        info.pop("phase", None)
    if args.step:
        kinds = {"子任务": "task_id", "Ticket": "ticket_id"}
        steps = [{kinds[phase]: name} if phase in kinds else [phase, name] for phase, name in args.step]
        validate_steps(steps)
        previous = info.get("steps", [])
        check(set(references(steps)) == set(references(previous)),
              "进度更新必须保留全部子任务，变更关联请使用 link 或 unlink")
        check(set(references(steps, "ticket_id")) == set(tickets), "请保留全部 Ticket 引用，变更使用 ticket")
        # 两类引用已核对一致。普通步骤也只换顺序时，保留阶段的显式状态。
        if not info.get("stage") or ordinary_steps(steps) != ordinary_steps(previous):
            info.pop("phase", None)
        info["steps"] = steps
    elif args.clear_steps:
        info["steps"] = [s for s in info.get("steps", []) if isinstance(s, dict)]
    if spec:
        check(all(isinstance(step, dict) for step in info.get("steps", [])),
              "正式计划只含 Ticket 和子任务，请先核对旧步骤并用 --clear-steps 清理")
    if args.phase:
        if not info.get("stage"):
            for step in info.get("steps", []):
                check(isinstance(step, dict), "已有步骤时请更新步骤状态，或用 --clear-steps 清空普通步骤")
                if "ticket_id" in step:
                    check(tickets[step["ticket_id"]]["phase"] == "已取消", "请更新 Ticket 或指定工作阶段")
                else:
                    child, _, _ = read_file(task_dir(step["task_id"]) / "definition.md", header_only=True)
                    check(child["status"] == "已取消", "仍有计入进度的子任务，请按计划汇总")
        info["phase"] = args.phase
    info["based_on"] = dv


def change_gg_work(directory, args):
    links, _ = read_gg_work(directory)
    check(args.add or args.remove or args.clear, "请指定 --add、--remove 或 --clear")
    check(not args.clear or not (args.add or args.remove), "--clear 不能与增删编号同用")
    gg_work.validate_refs(args.add + args.remove)
    for ref in args.remove:
        check(ref in links, f"任务未关联 {ref}")
        del links[ref]
    for ref in args.add:
        check(ref not in links, f"任务已关联 {ref}")
        links[ref] = None
    write_gg_work(directory, {} if args.clear else links)


def check_gg_work(args):
    directory = task_dir(args.id)
    with locked(ROOT, shared=True), locked(directory, shared=True):
        header, _, _, _ = snapshot(directory, {})
        expected = header["version"]
        check(header["status"] == ACTIVE, "任务已结束，仅回顾本地记录")
        check(args.record is None or args.record == expected, "版本冲突，请重读任务")
        links, _ = read_gg_work(directory)
        refs = args.gg_work or list(links)
        gg_work.validate_refs(refs)
        check(refs and all(ref in links for ref in refs), "请核对任务已关联的 GG Work 编号")

    # 串行拉取，期间不占任务锁。整批成功后重验版本，失败不推进任何对象的比对记录。
    current = {ref: gg_work.fetch(ref) for ref in refs}
    results = {ref: gg_work.compare(links[ref], current[ref]) for ref in refs}
    save = args.record is not None
    with locked(ROOT, shared=True), locked(directory, shared=not save):
        editable(directory, expected)
        if save:
            write_gg_work(directory, {**links, **current})
    emit(id=args.id, based_on_version=expected, recorded=save, results=results)


def change(args):
    directory = task_dir(args.id)
    if args.command in ("publish", "revise"):
        body = definition_body()
    elif args.command in ("update", "discussion"):
        body = input_body()
    elif args.command == "ticket":
        body = "" if sys.stdin.isatty() else sys.stdin.read().strip()

    # 确认共享契约时，避免父任务在版本核对和保存之间修订。
    exclusive = args.command == "close" or (args.command == "update" and args.parent_spec is not None)
    with locked(ROOT, shared=not exclusive), locked(directory):
        definition = directory / "definition.md"
        state = directory / "state.md"
        meta, current, dv, info, notes, tickets = editable(directory, args.version)
        if args.command == "update":
            update_state(args, info, dv, meta.get("spec"), tickets)
            write_file(state, info, body)
        elif args.command == "workspaces":
            write_workspaces(directory, args.workspace or [])
        elif args.command == "gg-work":
            change_gg_work(directory, args)
        elif args.command == "discussion":
            check("spec" not in meta, "Spec 已生成，原决策地图仅供回顾")
            write_file(directory / "discussion.md", {}, body)
        elif args.command == "ticket":
            save_ticket(directory, args, meta.get("spec"), body, dv, info, notes, tickets)
        elif args.command in ("publish", "revise"):
            save_definition(directory, args, meta, current, body)
        elif args.command == "close":
            meta["status"] = args.result
            write_file(definition, meta, current)
    emit(id=args.id, status=meta["status"])


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    search = commands.add_parser("find", help="按关键词和同一工作区的精确条件筛选", allow_abbrev=False)
    search.add_argument("terms", nargs="*")
    for field in WORKSPACE_FIELDS:
        search.add_argument("--" + field, help="精确匹配 " + field)
    new = commands.add_parser("create", help="按用户要求建任务，标准输入提供定义")
    new.add_argument("title")
    new.add_argument("--project", default="")
    new.add_argument("--spec", action="store_true", help="讨论已完成，正文直接作为正式 Spec v1")
    spaces = commands.add_parser("workspaces", help="全量替换工作区关联，不修改任务正文和进度", allow_abbrev=False)
    spaces.add_argument("id")
    spaces.add_argument("version")
    replace = spaces.add_mutually_exclusive_group(required=True)
    replace.add_argument("--clear", action="store_true", help="移除所有工作区关联")
    for command in (new, replace):
        command.add_argument("--workspace", action="append", type=workspace_json, metavar="JSON",
                             help="逐项提供 repository、可选 worktree 和 branch，可重复")
    work = commands.add_parser("gg-work", help="增删本地 GG Work 关联，不访问远端", allow_abbrev=False)
    work.add_argument("id")
    work.add_argument("version")
    work.add_argument("--add", action="append", default=[], metavar="编号", help="追加关联，可重复")
    work.add_argument("--remove", action="append", default=[], metavar="编号", help="解除指定关联，可重复")
    work.add_argument("--clear", action="store_true", help="解除此任务的全部 GG Work 关联")
    remote = commands.add_parser("check-gg-work", help="只读核对关联对象的远端变化", allow_abbrev=False)
    remote.add_argument("id")
    remote.add_argument("--record", metavar="VERSION", help="同时更新本地比对记录，需任务当前版本")
    for command in (new, search, remote):
        command.add_argument("--gg-work", action="append", default=[], metavar="编号",
                             help="精确指定 REQ-123 或 BUG-456，可重复")
    for name, help_text in (("link", "追加子任务或原位替换普通步骤"), ("unlink", "解除子任务关联")):
        link = commands.add_parser(name, help=help_text, allow_abbrev=False)
        link.add_argument("id", help="父任务 ID")
        link.add_argument("version", help="父任务当前版本")
        link.add_argument("child", help="子任务 ID")
        if name == "link":
            link.add_argument("--replace", type=int, help="按完整计划中的位置替换普通步骤，从 1 开始")
            link.add_argument("--from", dest="source", nargs=2, metavar=("原父ID", "原父版本"), help="改挂已有子任务")
    summary = commands.add_parser("progress", help="按本层 Ticket 和子任务汇总进度")
    summary.add_argument("id")
    summary.add_argument("--tree", action="store_true", help="逐层展开后代任务")
    view = commands.add_parser("show", help="读取定义、状态和写入所需的双版本")
    view.add_argument("id")
    view.add_argument("--definition-only", action="store_true", help="仅输出任务定义或指定 Ticket 的契约")
    scope = view.add_mutually_exclusive_group()
    scope.add_argument("--brief", action="store_true", help="仅返回任务标识、阶段、版本、复核标记和工作区")
    scope.add_argument("--discussion", action="store_true", help="仅读决策地图")
    scope.add_argument("--ticket", help="读取指定 Ticket，加 --definition-only 略去执行状态和证据")
    view.add_argument("--current-only", action="store_true", help="省略创建时的定义，可与 --definition-only 合用")
    log = commands.add_parser("history", help="查看逐次 Spec 变更或指定版本")
    log.add_argument("id")
    log.add_argument("--spec", type=int, metavar="N")
    for name, help_text in (("update", "替换工作状态"), ("revise", "按用户决定修订定义或 Spec"),
                            ("publish", "将已讨论完成的方案首次写为 Spec"), ("discussion", "替换决策地图"),
                            ("ticket", "新增或更新实施 Ticket"),
                            ("close", "按用户决定结束任务")):
        edit = commands.add_parser(name, help=help_text, allow_abbrev=False)
        edit.add_argument("id")
        edit.add_argument("version", help="最近一次读取当前定义和状态的 show 返回的 version")
        if name == "update":
            edit.add_argument("--where", help="项目、工作区或分支定位线索")
            edit.add_argument("--keep-stale", action="store_true", help="仅替换待复核的交接正文，保留原依据")
            edit.add_argument("--rechecked", action="store_true", help="已根据新定义复核旧状态")
            parent = edit.add_mutually_exclusive_group()
            parent.add_argument("--parent-spec", metavar="父ID@版本", help="记录已核对的共享契约依据")
            parent.add_argument("--clear-parent-spec", action="store_true", help="确认不再依赖父任务 Spec")
            edit.add_argument("--stage", choices=STAGES, help="当前开发阶段")
            edit.add_argument("--phase", choices=PHASES, help="当前阶段或没有可计数项时的工作状态")
            steps = edit.add_mutually_exclusive_group()
            steps.add_argument("--step", nargs=2, action="append", metavar=("状态", "名称"),
                               help="按顺序列全 --step Ticket T01、--step 子任务 ID 或普通任务步骤")
            steps.add_argument("--clear-steps", action="store_true", help="仅清理普通步骤，保留全部引用")
        if name == "revise":
            edit.add_argument("--change", help="变更前后差异")
            edit.add_argument("--reason", help="变更原因")
            edit.add_argument("--decision", help="用户明确指令的依据")
            edit.add_argument("--impact", help="受影响的计划、契约和验证")
        if name == "ticket":
            edit.add_argument("ticket_id")
            edit.add_argument("--title")
            edit.add_argument("--phase", choices=TICKET_PHASES)
            edit.add_argument("--note", help="阻塞、待决事项或取消原因")
            edit.add_argument("--evidence", help="技术完成的验证证据")
            deps = edit.add_mutually_exclusive_group()
            deps.add_argument("--after", nargs="+", help="替换前置 Ticket 列表")
            deps.add_argument("--clear-after", dest="after", action="store_const", const=[], help="移除全部依赖")
        if name == "close":
            edit.add_argument("result", choices=CLOSED)
    args = parser.parse_args()
    check(ROOT.is_absolute() and not ROOT.is_symlink(), f"任务根目录无效：{ROOT}")
    if args.command == "find":
        find(args.terms, {k: getattr(args, k) for k in WORKSPACE_FIELDS if getattr(args, k) is not None},
             args.gg_work)
    elif args.command == "create":
        create(args)
    elif args.command == "show":
        if args.brief and (args.definition_only or args.current_only):
            view.error("--brief 不能与 --definition-only 或 --current-only 同用")
        if args.definition_only and args.discussion:
            view.error("--definition-only 不能与 --discussion 同用")
        show(args)
    elif args.command == "check-gg-work":
        check_gg_work(args)
    elif args.command == "progress":
        progress(args)
    elif args.command == "history":
        history(args)
    elif args.command in ("link", "unlink"):
        change_link(args)
    else:
        change(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        sys.exit(f"错误：{error}")
