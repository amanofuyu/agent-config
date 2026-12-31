"""本地任务仅通过已安装的 GG Work 详情命令比对已关联对象。"""

from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys


REF = re.compile(r"(REQ|BUG)-([1-9][0-9]*)")
STATUSES = {
    "REQ": "构思中 等待处理 等待开发 开发中 联调中 等待测试 测试中 测试完成 已上线 搁置".split(),
    "BUG": "等待确认 修复中 已修复 验证完成 已关闭 已驳回".split(),
}
# 只持久化比对所需的摘要，不保存远端正文、链接和人员资料。
GROUPS = {
    "content": ("title", "description", "documents", "attachments", "external_demands", "content_guide",
                "fix_note", "reject_reason", "bounce_reason", "linked_test_case", "linked_test_case_state"),
    "people": ("owner", "participants", "assignee", "verifier"),
    "comments": ("comments",),
    "planning": ("priority", "severity", "plan_test_date", "plan_release_date", "actual_release_date",
                 "branch_name", "is_resident", "module", "environment"),
}


def validate_refs(refs):
    for ref in refs:
        if not isinstance(ref, str) or not REF.fullmatch(ref):
            raise ValueError("GG Work 关联须为完整编号，如 REQ-123 或 BUG-456")
    if len(set(refs)) != len(refs):
        raise ValueError("GG Work 编号不能重复")


def count(number):
    return type(number) is int and number >= 0


def timestamp(value):
    if not isinstance(value, str):
        return False
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").isoformat(" ") == value
    except ValueError:
        return False


def valid_snapshot(kind, row):
    fields = {"generated_at", "status", "updated_at", "status_changed_at", "comment_count", "digests"}
    fields.update(("bug_total", "bug_unresolved") if kind == "REQ" else ("requirement_id", "is_my_turn", "reopen_count"))
    if not isinstance(row, dict) or row.keys() != fields:
        return False
    digests = row["digests"]
    if not (timestamp(row["generated_at"]) and timestamp(row["updated_at"])
            and (row["status_changed_at"] is None or timestamp(row["status_changed_at"]))
            and row["status"] in STATUSES[kind] and count(row["comment_count"])
            and isinstance(digests, dict) and digests.keys() == GROUPS.keys()
            and all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in digests.values())):
        return False
    if kind == "REQ":
        return count(row["bug_total"]) and count(row["bug_unresolved"]) and row["bug_unresolved"] <= row["bug_total"]
    return (count(row["requirement_id"]) and row["requirement_id"] > 0
            and isinstance(row["is_my_turn"], bool) and count(row["reopen_count"]))


def validate_links(links):
    if not isinstance(links, dict):
        raise ValueError("GG Work 关联记录须为对象")
    validate_refs(links)
    for ref, row in links.items():
        if row is not None and not valid_snapshot(ref.split("-")[0], row):
            raise ValueError(f"{ref} 的本地比对记录有误")


def digest(item, fields):
    data = {key: item[key] for key in fields if key in item}
    raw = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def summarize(kind, number, data):
    item = data["item"]
    if type(item["id"]) is not int or str(item["id"]) != number:
        raise ValueError("详情编号不符")
    if not isinstance(item["comments"], list):
        raise ValueError("评论格式有误")
    row = dict(generated_at=data["generated_at"], status=item["status"], updated_at=item["updated_at"],
               status_changed_at=item["status_changed_at"], comment_count=len(item["comments"]),
               digests={key: digest(item, fields) for key, fields in GROUPS.items()})
    if kind == "REQ":
        bugs = item["related_counts"]["bugs"]
        row.update(bug_total=bugs["total"], bug_unresolved=bugs["unresolved"])
    else:
        if item["item_type"] != "缺陷":
            raise ValueError("对象类型不符")
        row.update(requirement_id=item["requirement"]["id"], is_my_turn=item["is_my_turn"],
                   reopen_count=item["reopen_count"])
    if not valid_snapshot(kind, row):
        raise ValueError("详情格式有误")
    return row


def fetch(ref):
    validate_refs([ref])
    kind, number = ref.split("-")
    action = {"REQ": "requirement", "BUG": "bug"}[kind]
    entry = Path.home() / ".agents/skills/gg-work/scripts/work.py"
    if not entry.is_file():
        raise ValueError("未安装 GG Work，无法核对远端，仍可查看本地任务")
    try:
        result = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(entry), action, "--ref", ref],
                                stdin=subprocess.DEVNULL, capture_output=True, timeout=90)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError(f"{ref} 查询未完成，请检查 GG Work 运行环境或网络") from None
    if result.returncode:
        # 不转发可能携带业务数据的原始输出。
        code = re.search(rb"Work HTTP ([0-9]{3})\b", result.stderr)
        hint = f"HTTP {code[1].decode()}" if code else "请检查 GG Work 绑定、网络及权限"
        if code and code[1] == b"429":
            wait = re.search(rb'"retry_after_seconds":\s*([0-9]{1,8})\b', result.stderr)
            hint += f"，请等待 {wait[1].decode()} 秒" if wait else "，已限流，请稍后核对"
        raise ValueError(f"{ref} 查询失败，{hint}")
    try:
        return summarize(kind, number, json.loads(result.stdout))
    except (ValueError, KeyError, TypeError, RecursionError):
        raise ValueError(f"{ref} 详情编号、类型或格式无法核实，请检查原对象") from None


def compare(before, after):
    def visible(row):
        return {k: v for k, v in row.items() if k != "digests"}

    if before is None:
        return dict(result="first", current=visible(after))
    changed = [k for k in after if k not in ("generated_at", "digests") and before[k] != after[k]]
    changed.extend(k for k in GROUPS if before["digests"][k] != after["digests"][k])
    return dict(result="changed" if changed else "unchanged", changed=changed,
                previous=visible(before), current=visible(after))
