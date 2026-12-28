#!/usr/bin/env python3
"""个人加班助手。脚本只负责查询、核对和本机记录，不提交审批。"""
import argparse
from contextlib import contextmanager
from datetime import timedelta
import getpass
import json
import os
from pathlib import Path
import sys
import tempfile
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parent))
import attendance as att
import vault
from vault import Problem
from work_endpoint import ORIGIN


def runtime():
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        if not local or not Path(local).is_absolute():
            raise Problem("当前账户缺少本机应用数据目录。")
        return Path(local) / "GamsGo" / "my-overtime"
    return Path.home() / "Library" / "Application Support" / "gamsgo-my-overtime"


@contextmanager
def ledger(uid, write=False):
    directory = runtime()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if directory.is_symlink():
        raise Problem("记录目录不能是符号链接。")
    if os.name != "nt":
        directory.chmod(0o700)
    path = directory / ("%d.json" % uid)
    with (directory / ("%d.lock" % uid)).open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            if lock.tell() == 0:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        history = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if not isinstance(history, dict) or any(
            not isinstance(v, dict) or v.get("status") not in ("uncertain", "submitted", "manual")
            or not isinstance(v.get("review_id"), str) for v in history.values()
        ):
            raise Problem("本机进度异常，先核实钉钉记录。")
        yield history
        if write:
            fd, temp = tempfile.mkstemp(dir=str(directory))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as out:
                    json.dump(history, out)
                    out.flush()
                    os.fsync(out.fileno())
                os.replace(temp, path)
            finally:
                if os.path.exists(temp):
                    os.unlink(temp)


def setup():
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise Problem("只允许本人在本机独立终端中配置。请勿把凭据发给 AI 或通过管道传入。")
    print("连接个人 Work 账号。只在自己的电脑操作。")
    print("请到 Work 的「API 接入」复制自己的个人 API Token，首次打开该页可能生成个人凭据。")
    print("这枚凭据可能有其他权限。仅在此窗口输入，不发给聊天助手。")
    print("按回车后会向 %s 查询本人昨日考勤以核对账号，不提交任何审批。" % ORIGIN)
    day = (att.today() - timedelta(days=1)).isoformat()
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        token = vault.valid_token(getpass.getpass("个人 API Token（输入隐藏）> ").strip())
    uid, name, _ = att.identity(att.read(token, day, day), day, day)
    print("Work 返回的本人账号为「%s」。请核对姓名。" % name)
    if input("确认是本人并将凭据保存到系统凭据库、替换本工具此前绑定？输入 YES 继续，其他键取消 > ").strip() != "YES":
        raise Problem("已取消，未保存新凭据。")
    vault.save(token, uid)
    return {"message": "连接成功。可在 Codex 新对话中说「帮我查上个月的加班候选」。"}


def query(start, end):
    att.dates(start, end)
    token, uid = vault.load()
    payload = att.read(token, start, end)
    with ledger(uid) as history:
        return att.report(payload, start, end, uid, history)


def reserve(day, review_id, unsubmitted, approved):
    if not unsubmitted or not approved:
        raise Problem("缺少本人对该日未提交和准确清单提交的两项明确确认。")
    return _mark_candidate(day, review_id, "uncertain")


def remember_manual(day, review_id, reported):
    if not reported:
        raise Problem("须由本人明确说明该日已经手动提交。")
    return _mark_candidate(day, review_id, "manual")


def _mark_candidate(day, review_id, status):
    att.dates(day, day)
    token, uid = vault.load()
    payload = att.read(token, day, day)
    with ledger(uid, write=True) as history:
        if day in history:
            raise Problem("本机已有该日记录，请核实原申请，不能再次操作。")
        preview = att.report(payload, day, day, uid, history)
        row = preview["days"][0]
        if not review_id or row.get("review_id") != review_id or row["status"] != "candidate":
            raise Problem("清单已变化或该日需要人工核实，请重新展示和确认。")
        history[day] = {"status": status, "review_id": review_id}
        if status == "manual":
            return {"date": day, "status": "manual", "message": "已按本人说明在本机排除，未核验钉钉审批结果。"}
        return {"employee": preview["employee"], "date": day, "review_id": review_id,
                "start": row["claim_start"], "end": row["claim_end"], "minutes": row["claimable_minutes"],
                "status": "uncertain", "message": "已锁定本机日期，尚无提交结果。仅在已获授权且表单完全一致时操作一次。"}


def resolve(day, review_id, outcome):
    att.parse_day(day)
    _, uid = vault.load()
    with ledger(uid, write=True) as history:
        record = history.get(day, {})
        correcting = record.get("status") == "manual" and outcome == "verified-not-sent"
        if (not review_id or record.get("review_id") != review_id
                or (record.get("status") != "uncertain" and not correcting)):
            raise Problem("没有匹配的待核实记录，不能覆盖其他日期或已完成的申请。")
        if outcome == "verified-not-sent":
            del history[day]
        elif outcome in ("submitted", "manual"):
            record["status"] = outcome
        else:
            raise Problem("未知结果。")
    return {"date": day, "outcome": outcome, "message": "仅更新本机记录，未修改钉钉。"}


def sample():
    start, end = "2026-07-01", "2026-07-05"
    days = []
    for s, first, last in (("01", "09:00", "19:00"), ("02", "09:01", "19:29"),
                           ("03", "09:18", None), ("04", "10:10", "13:05")):
        d = "2026-07-" + s
        days.append({"work_date": d, "first_punch_at": d+" "+first,
                     "last_punch_at": d+" "+last if last else None,
                     "snapshot_exists": True, "punch_fact_collected": True, "punch_state": "present",
                     "evidence_state": "final", "leave_state": "none", "source_status": "final"})
    return {"success": True, "data": {"api_version": "v1", "timezone": "Asia/Shanghai",
            "range": {"start": start, "end": end}, "filters": {"department_id": None, "subject_key": "user:1"},
            "pagination": {"total": 1, "has_more": False},
            "attendance": [{"member": {"user_id": 1, "subject_key": "user:1",
                            "name": "模拟员工", "dingtalk_bound": True}, "days": days}]}}


def demo():
    p = sample()
    r = p["data"]["range"]
    result = att.report(p, r["start"], r["end"], 1, {}, demo=True)
    for day in result["days"]:
        day.pop("review_id", None)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="我的加班申请 · 只查本人")
    actions = parser.add_subparsers(dest="action", required=True)
    for name in ("demo", "setup", "check", "forget"):
        actions.add_parser(name)
    p = actions.add_parser("preview")
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    for name in ("reserve", "resolve", "remember-manual"):
        p = actions.add_parser(name)
        p.add_argument("--date", required=True)
        p.add_argument("--review-id", required=True)
        if name == "reserve":
            p.add_argument("--unsubmitted", action="store_true")
            p.add_argument("--approved", action="store_true")
        elif name == "remember-manual":
            p.add_argument("--reported", action="store_true")
        else:
            p.add_argument("--outcome", choices=["submitted", "manual", "verified-not-sent"], required=True)
    opts = parser.parse_args(argv)
    if opts.action == "demo":
        return demo()
    if opts.action == "check":
        if demo()["estimated_minutes"] != 235:
            raise Problem("离线自检未通过。")
        return {"offline": True, "calendar": att.TABLE["version"], "message": "模拟计算通过。未访问 Work、凭据库或钉钉。"}
    if opts.action == "setup":
        return setup()
    if opts.action == "forget":
        if sys.stdin.isatty() and input("仅删除本工具的本机凭据，保留防重记录。输入 DELETE 确认 > ") == "DELETE":
            vault.store("delete")
            return {"message": "已解除本机绑定，Work 个人 Token 本身未重置。"}
        raise Problem("已取消操作。")
    if opts.action == "preview":
        return query(opts.start, opts.end)
    if opts.action == "reserve":
        return reserve(opts.date, opts.review_id, opts.unsubmitted, opts.approved)
    if opts.action == "remember-manual":
        return remember_manual(opts.date, opts.review_id, opts.reported)
    return resolve(opts.date, opts.review_id, opts.outcome)


def run():
    try:
        print(json.dumps(main(), ensure_ascii=False, indent=2))
        return 0
    except Problem as exc:
        print(str(exc), file=sys.stderr)
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        print("配置中止或当前窗口无法安全隐藏输入。", file=sys.stderr)
    except Exception:
        print("未能完成操作。请检查本机进度文件、并发操作和运行环境。若已点提交，先核实钉钉记录。", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(run())
