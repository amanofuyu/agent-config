#!/usr/bin/env python3
"""根据 GamsGo 打卡记录计算加班时长。"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterable


BEIJING_TZ = timezone(timedelta(hours=8))
MIN_CLAIM_MINUTES = 60
EARLY_SHIFT_CUTOFF = time(9, 0)
LATE_CUTOFF = time(9, 30)
EARLY_SHIFT_END = time(18, 0)
NORMAL_SHIFT_END = time(18, 30)
VALID_DAY_TYPES = {"workday", "rest_day"}
VALID_DUPLICATE_STATUSES = {
    "unchecked",
    "clear",
    "existing",
    "operator_confirmed",
}


class OvertimeInputError(ValueError):
    """加班候选的输入数据不完整或相互矛盾。"""


def parse_datetime(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)):
        timestamp = float(value)
        if timestamp > 10_000_000_000:
            timestamp /= 1000
        parsed = datetime.fromtimestamp(timestamp, BEIJING_TZ)
    else:
        text = str(value or "").strip()
        if not text:
            raise OvertimeInputError("打卡时间不能为空")
        if text.endswith("Z"):
            text = f"{text[:-1]}+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError as error:
            raise OvertimeInputError(f"无法识别打卡时间：{value}") from error

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=BEIJING_TZ)
    else:
        parsed = parsed.astimezone(BEIJING_TZ)
    return parsed.replace(second=0, microsecond=0)


def parse_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.astimezone(BEIJING_TZ).date() if value.tzinfo else value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError as error:
        raise OvertimeInputError(f"无法识别日期：{value}") from error


def normalize_punches(values: Iterable[Any]) -> list[datetime]:
    unique = {parse_datetime(value) for value in values or []}
    return sorted(unique)


def select_shift(first_punch: datetime) -> dict[str, Any]:
    punch_time = first_punch.timetz().replace(tzinfo=None)
    if punch_time <= EARLY_SHIFT_CUTOFF:
        return {
            "shift": "09:00-18:00",
            "scheduled_end": EARLY_SHIFT_END,
            "late": False,
        }
    return {
        "shift": "09:30-18:30",
        "scheduled_end": NORMAL_SHIFT_END,
        "late": punch_time > LATE_CUTOFF,
    }


def _format_datetime(value: datetime | None) -> str:
    return value.astimezone(BEIJING_TZ).strftime("%Y-%m-%d %H:%M") if value else ""


def _duration_text(minutes: int) -> str:
    hours, remainder = divmod(max(0, int(minutes)), 60)
    return f"{hours}小时{remainder}分钟" if remainder else f"{hours}小时"


def calculate_day(
    work_date: Any,
    punches: Iterable[Any],
    day_type: str,
    duplicate_status: str = "unchecked",
    existing_overtime_minutes: int = 0,
) -> dict[str, Any]:
    day = parse_date(work_date)
    if day_type not in VALID_DAY_TYPES:
        raise OvertimeInputError(f"不支持的日期类型：{day_type}")
    if duplicate_status not in VALID_DUPLICATE_STATUSES:
        raise OvertimeInputError(f"不支持的重复检查状态：{duplicate_status}")

    normalized = normalize_punches(punches)
    result: dict[str, Any] = {
        "date": day.isoformat(),
        "day_type": day_type,
        "punches": [_format_datetime(value) for value in normalized],
        "first_punch": _format_datetime(normalized[0]) if normalized else "",
        "last_punch": _format_datetime(normalized[-1]) if normalized else "",
        "shift": "",
        "scheduled_end": "",
        "late": False,
        "claim_start": "",
        "claim_end": "",
        "claimable_minutes": 0,
        "claimable_text": "0小时",
        "meets_duration": False,
        "duplicate_status": duplicate_status,
        "existing_overtime_minutes": max(0, int(existing_overtime_minutes or 0)),
        "can_submit": False,
        "suggested_action": "manual_review",
        "review_reason": "",
    }

    if len(normalized) < 2:
        result["review_reason"] = "缺少可确认的上班卡或下班卡"
        return result

    first_punch = normalized[0]
    last_punch = normalized[-1]
    if day_type == "workday":
        shift = select_shift(first_punch)
        scheduled_end = datetime.combine(day, shift["scheduled_end"], tzinfo=BEIJING_TZ)
        claim_start = scheduled_end
        result.update(
            {
                "shift": shift["shift"],
                "scheduled_end": _format_datetime(scheduled_end),
                "late": bool(shift["late"]),
            }
        )
    else:
        claim_start = first_punch
        result["shift"] = "休息日"

    duration_minutes = max(0, int((last_punch - claim_start).total_seconds() // 60))
    meets_duration = duration_minutes >= MIN_CLAIM_MINUTES
    result.update(
        {
            "claim_start": _format_datetime(claim_start),
            "claim_end": _format_datetime(last_punch),
            "claimable_minutes": duration_minutes,
            "claimable_text": _duration_text(duration_minutes),
            "meets_duration": meets_duration,
        }
    )

    if not meets_duration:
        result["suggested_action"] = "ignore_short"
        result["review_reason"] = "不足60分钟"
    elif duplicate_status == "existing":
        result["suggested_action"] = "skip_existing"
        result["review_reason"] = "已检测到加班记录"
    elif duplicate_status == "unchecked":
        result["suggested_action"] = "check_duplicate"
        result["review_reason"] = "提交前必须完成已有加班检查"
    elif duplicate_status in {"clear", "operator_confirmed"}:
        result["can_submit"] = True
        result["suggested_action"] = (
            "submit_candidate_operator_confirmed"
            if duplicate_status == "operator_confirmed"
            else "submit_candidate"
        )
        if duplicate_status == "operator_confirmed":
            result["review_reason"] = "操作人已明确确认该日期未提交过加班"
    return result


def summarize_candidates(days: Iterable[dict[str, Any]]) -> dict[str, Any]:
    items = list(days)
    ready = [item for item in items if item.get("can_submit")]
    unchecked = [
        item
        for item in items
        if item.get("meets_duration") and item.get("duplicate_status") == "unchecked"
    ]
    existing = [
        item
        for item in items
        if item.get("meets_duration") and item.get("duplicate_status") == "existing"
    ]
    operator_confirmed = [
        item
        for item in items
        if item.get("meets_duration")
        and item.get("duplicate_status") == "operator_confirmed"
    ]
    manual = [item for item in items if item.get("suggested_action") == "manual_review"]
    ready_minutes = sum(int(item.get("claimable_minutes") or 0) for item in ready)
    return {
        "day_count": len(items),
        "submit_ready_count": len(ready),
        "submit_ready_minutes": ready_minutes,
        "submit_ready_text": _duration_text(ready_minutes),
        "duplicate_unchecked_count": len(unchecked),
        "existing_overtime_count": len(existing),
        "operator_confirmed_count": len(operator_confirmed),
        "manual_review_count": len(manual),
        "late_day_count": sum(1 for item in items if item.get("late")),
        "workday_ready_count": sum(
            1 for item in ready if item.get("day_type") == "workday"
        ),
        "rest_day_ready_count": sum(
            1 for item in ready if item.get("day_type") == "rest_day"
        ),
    }


def calculate_payload(payload: dict[str, Any]) -> dict[str, Any]:
    raw_days = payload.get("days")
    if not isinstance(raw_days, list):
        raise OvertimeInputError("输入必须包含 days 数组")
    start_text = str(payload.get("start_date") or "").strip()
    end_text = str(payload.get("end_date") or "").strip()
    if bool(start_text) != bool(end_text):
        raise OvertimeInputError("start_date 和 end_date 必须同时提供")

    input_dates = [parse_date(item.get("date")) for item in raw_days]
    if len(input_dates) != len(set(input_dates)):
        raise OvertimeInputError("days 中存在重复日期")

    missing_dates: list[str] = []
    if start_text and end_text:
        start_date = parse_date(start_text)
        end_date = parse_date(end_text)
        if end_date < start_date:
            raise OvertimeInputError("结束日期不能早于开始日期")
        outside = [
            day.isoformat()
            for day in input_dates
            if day < start_date or day > end_date
        ]
        if outside:
            raise OvertimeInputError(
                f"days 包含范围外日期：{', '.join(sorted(outside))}"
            )
        expected: set[date] = set()
        current = start_date
        while current <= end_date:
            expected.add(current)
            current += timedelta(days=1)
        missing_dates = sorted(day.isoformat() for day in expected - set(input_dates))

    days = [
        calculate_day(
            item.get("date"),
            item.get("punches") or [],
            item.get("day_type") or "",
            item.get("duplicate_status") or "unchecked",
            item.get("existing_overtime_minutes") or 0,
        )
        for item in raw_days
    ]
    return {
        "employee": str(payload.get("employee") or "").strip(),
        "start_date": start_text,
        "end_date": end_text,
        "coverage_complete": not missing_dates,
        "missing_dates": missing_dates,
        "days": days,
        "summary": summarize_candidates(days),
    }
