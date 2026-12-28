"""只读查询 Work 本人考勤快照，使用默认查询对象并拒绝重定向。"""
import hashlib
import http.client
import json
from datetime import date, datetime, timedelta
from pathlib import Path
import re
import ssl
from urllib.parse import urlencode, urlsplit

from overtime_core import BEIJING_TZ, parse_datetime, calculate_day
from vault import Problem, valid_token
from work_endpoint import ORIGIN

TABLE = json.loads(Path(__file__).with_name("calendar.json").read_text(encoding="utf-8"))
MAX_BYTES = 3_000_000


def today():
    return datetime.now(BEIJING_TZ).date()


def parse_day(text):
    try:
        parsed = date.fromisoformat(text)
        if parsed.isoformat() == text:
            return parsed
    except (ValueError, TypeError):
        pass
    raise Problem("请使用 YYYY-MM-DD 格式的日期。")


def day_type(d):
    if d.year not in TABLE["covered_years"]:
        raise Problem("该年份尚无审核过的调休表，请更新日历。")
    key = d.isoformat()
    working = key in TABLE["workdays"] or (d.weekday() < 5 and key not in TABLE["holidays"])
    return "workday" if working else "rest_day"


def dates(start, end):
    first, last = parse_day(start), parse_day(end)
    count = (last - first).days + 1
    if not 1 <= count <= 90:
        raise Problem("日期须按先后顺序，单次最多 90 天。")
    if last >= today():
        raise Problem("Work 只提供北京时间昨天及之前的数据。今天不能计为无加班。")
    day_type(first)
    day_type(last)
    return [(first + timedelta(days=n)).isoformat() for n in range(count)]


def read(token, start, end):
    dates(start, end)
    address = urlsplit(ORIGIN)
    if address.scheme != "https" or address.netloc != address.hostname or address.path:
        raise Problem("Work 接口地址异常，请核对本技能的 scripts/work_endpoint.py。")
    path = "/api/data/v1/attendance?" + urlencode({"start": start, "end": end})
    connection = http.client.HTTPSConnection(address.hostname, timeout=18,
                                               context=ssl.create_default_context())
    try:
        connection.request("GET", path, headers={"Authorization": "Bearer " + valid_token(token),
                                                 "Accept": "application/json"})
        res = connection.getresponse()
        # 不跟随重定向，报错时不输出远端响应正文或响应头。
        if res.status != 200:
            hint = {
                401: "请检查本人个人 API Token 是否有效，重新连接即可，无需重置 Token。",
                403: "Work 未授权查看本人考勤。请核实考勤查看权限和本人数据范围，勿借用他人 Token。",
                429: "请求过于频繁，请稍后再试。",
                400: "请核实日期范围，单次最多 90 天且不含今天。",
            }.get(res.status, "拒绝跳转，请核实办公网络、VPN 和 Work 数据接口。" if
                  300 <= res.status < 400 else "请稍后检查 Work 数据接口。")
            raise Problem("Work HTTP %d。%s" % (res.status, hint))
        body = res.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise Problem("Work 返回数据超出预期，请缩短范围。")
        return json.loads(body.decode("utf-8-sig"))
    except (ssl.SSLError, OSError, http.client.HTTPException):
        raise Problem("连接 Work 失败。请检查办公网络或 VPN、系统时间和证书，不要关闭证书验证。") from None
    except (ValueError, RecursionError):
        raise Problem("未收到 Work 数据。请确认数据接口可用。") from None
    finally:
        connection.close()


def identity(payload, start, end, expected_uid=None):
    try:
        data = payload["data"]
        items = data["attendance"]
        filters = data["filters"]
        window = data["range"]
        page = data["pagination"]
        if not (payload["success"] is True and data["api_version"] == "v1"
                and data["timezone"] == "Asia/Shanghai"
                and window["start"] == start and window["end"] == end
                and filters["department_id"] is None and isinstance(items, list)
                and len(items) == 1 and page["total"] == 1 and page["has_more"] is False):
            raise Problem("Work 返回的人员范围、日期或版本不符，已停止。")
        person = items[0]["member"]
        uid = person["user_id"]
        key = person["subject_key"]
        name = person["name"]
        if type(uid) is not int or uid <= 0 or (expected_uid is not None and uid != expected_uid):
            raise Problem("返回账号与本机绑定不符，请本人重新连接。")
        allowed = {"user:%d" % uid}
        directory = person.get("directory_person_id")
        if type(directory) is int and directory > 0:
            allowed.add("directory:%d" % directory)
        if (key not in allowed or filters["subject_key"] != key or not isinstance(name, str)
                or not name.strip() or len(name) > 100 or not name.isprintable()):
            raise Problem("无法唯一确认本人，已停止。")
        if person["dingtalk_bound"] is not True:
            raise Problem("本人尚未绑定钉钉，请联系 Work 管理员核实。")
        if not isinstance(items[0]["days"], list):
            raise TypeError
        return uid, name.strip(), items[0]["days"]
    except (TypeError, KeyError, IndexError):
        raise Problem("Work 返回缺少必要的身份或考勤字段，已停止。") from None


def one_day(s, row):
    out = {"date": s, "day_type": day_type(parse_day(s)), "status": "review",
           "message": "缺当日数据，请核对", "duplicate_status": "unchecked", "can_submit": False}
    if not row:
        return out
    if (row.get("snapshot_exists") is not True or row.get("evidence_state") != "final"
            or row.get("last_attempt_status") in ("failed", "deferred")
            or row.get("source_status") not in ("final", "partial")):
        return dict(out, message="考勤证据不全或同步未完成")
    if row.get("punch_state") == "absent" and not any(row.get(k) for k in ("first_punch_at","last_punch_at")):
        return dict(out, status="no_punch", message="记录显示无打卡")
    if row.get("punch_state") != "present" or row.get("punch_fact_collected") is not True:
        return dict(out, message="缺少已确认的打卡证据")
    try:
        values = [row.get("first_punch_at"), row.get("last_punch_at")]
        if not all(isinstance(v, str) and re.match(r"^\d{4}-\d\d-\d\d[ T]\d\d:\d\d", v)
                   for v in values):
            raise ValueError
        first, last = map(parse_datetime, values)
        if first.date().isoformat() != s or last.date().isoformat() != s or first >= last:
            raise ValueError
    except (ValueError, OverflowError):
        return dict(out, message="缺卡、同分钟、时间倒置或跨日，需人工核实")
    result = calculate_day(s, (first, last), out["day_type"])
    for field in ("first_punch", "last_punch", "shift", "late", "claim_start", "claim_end", "claimable_minutes"):
        out[field] = result[field]
    if row.get("leave_state") not in ("none",) or row.get("leave_approvals") or row.get("leave_days"):
        return dict(out, message="请假或状态不明，按实际班次人工核实")
    if row.get("source_status") == "partial":
        out["warning"] = "已确认打卡，请假信息可能不完整，需确认实际班次与请假情况"
    if not result["meets_duration"]:
        return dict(out, status="short", message="不足 60 分钟")
    return dict(out, status="candidate", message="待本人确认未提交，OA 核算可能扣休")


def report(payload, start, end, expected_uid, history, demo=False):
    sequence = dates(start, end)
    uid, name, rows = identity(payload, start, end, expected_uid)
    by_date = {}
    for row in rows:
        key = row.get("work_date") if isinstance(row, dict) else None
        if not isinstance(key, str) or key not in sequence or key in by_date:
            raise Problem("日期缺失、越界或重复，不能可靠计算。")
        by_date[key] = row
    items = []
    for s in sequence:
        item = one_day(s, by_date.get(s))
        if s in history:
            item.update(status=history[s]["status"], message="此日本机已有记录，禁止重复提交")
            if item["status"] in ("uncertain", "manual"):
                item["review_id"] = history[s]["review_id"]
        if item["status"] == "candidate":
            evidence = json.dumps([uid, name, item, TABLE["version"], demo], sort_keys=True)
            item["review_id"] = hashlib.sha256(evidence.encode()).hexdigest()[:24]
        items.append(item)
    candidates = [v for v in items if v["status"] == "candidate"]
    return {"employee": name, "source": "模拟数据" if demo else "Work 本人考勤，仅首末卡",
            "start": start, "end": end, "missing_dates": sorted(set(sequence) - by_date.keys()),
            "count": len(candidates), "estimated_minutes": sum(v["claimable_minutes"] for v in candidates),
            "duplicate_check": "未进行钉钉逐日查重", "days": items}
