"""«ساعة الأسواق الملكية» — v8.24.0, the DST-true market-session clock.

Owner decree (the royal alerts section): market-open/closing alerts that
«يتأقلم مع الشتاء والصيف وبتوقيت مكة» — every session is defined by its
LOCAL wall-clock window in the center's own IANA timezone, so the tz
database shifts the UTC moments automatically at every DST change, forever.
Everything is displayed in Mecca time (Asia/Riyadh, UTC+3, no DST).

Event catalogue (11 honours):
  * weekly_open   — Sunday 17:00 New York (the broker-standard FX week open)
  * weekly_close  — Friday 17:00 New York (the FX week close)
  * daily_capital — the flagship «بداية يوم تداول جديد» capital card at the
    Sydney open (the trading day's FIRST session), Mon–Fri
  * {sydney,tokyo,london,newyork}_{open,close} — the four majors, each in its
    own local business hours (08:00–17:00 / 09:00–18:00 local windows).

Pure functions + no I/O: the worker (background.alerts_loop) computes the
crossings inside (last_check, now] and dedupes by (code, local-date) in
alert_events. A wall-clock hour is never inside a 02:00–03:00 DST transition
window, so ZoneInfo's fold resolution is deterministic here.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc
MECCA = ZoneInfo("Asia/Riyadh")

_WEEKDAYS_AR = ("الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد")

_SESSIONS = (
    {"key": "sydney", "ar": "سيدني", "tz": ZoneInfo("Australia/Sydney"), "open": "08:00", "close": "17:00"},
    {"key": "tokyo", "ar": "طوكيو", "tz": ZoneInfo("Asia/Tokyo"), "open": "09:00", "close": "18:00"},
    {"key": "london", "ar": "لندن", "tz": ZoneInfo("Europe/London"), "open": "08:00", "close": "17:00"},
    {"key": "newyork", "ar": "نيويورك", "tz": ZoneInfo("America/New_York"), "open": "08:00", "close": "17:00"},
)

_WEEK = {"tz": ZoneInfo("America/New_York"), "hhmm": "17:00"}   # Sunday open / Friday close

_AR = {
    "weekly_open": "افتتاح السوق الأسبوعي",
    "weekly_close": "إغلاق السوق الأسبوعي",
    "daily_capital": "بداية يوم تداول جديد",
}
for _s in _SESSIONS:
    _AR[f"{_s['key']}_open"] = f"افتتاح جلسة {_s['ar']}"
    _AR[f"{_s['key']}_close"] = f"إغلاق جلسة {_s['ar']}"

EVENT_CODES = tuple(_AR.keys())


def event_ar(code: str) -> str:
    return _AR.get(str(code or "").lower(), str(code))


def to_mecca(dt_utc: datetime) -> datetime:
    return dt_utc.astimezone(MECCA)


def mecca_line(dt_utc: datetime) -> str:
    """«الأحد 22:00 بتوقيت مكة» — the royal clock voice."""
    m = to_mecca(dt_utc)
    return f"{_WEEKDAYS_AR[m.weekday()]} {m.strftime('%H:%M')} بتوقيت مكة"


def dst_label(tz: ZoneInfo, dt_utc: datetime) -> str:
    """Honest DST voice at the exact moment — the tz database decides."""
    if dt_utc.astimezone(tz).dst() != timedelta(0):
        return "☀️ التوقيت الصيفي مفعّل في المركز"
    return "❄️ التوقيت الشتوي في المركز"


def _occurrence_utc(tz: ZoneInfo, weekday: int, hh: int, mm: int, local_date) -> datetime | None:
    """The UTC moment of a local wall-clock (weekday, hh:mm) on local_date —
    None when that date's weekday does not match."""
    if local_date.weekday() != weekday:
        return None
    local_dt = datetime(local_date.year, local_date.month, local_date.day, hh, mm, tzinfo=tz)
    return local_dt.astimezone(UTC)


def _scan_dates(now_utc: datetime, tz: ZoneInfo, back_days: int = 10):
    """Local dates [now-back .. now] — long enough to survive a weekend of
    downtime without missing (or resurrecting) an occurrence."""
    today_local = now_utc.astimezone(tz).date()
    for d in range(back_days, -1, -1):
        yield today_local - timedelta(days=d)


def _def_events() -> list[dict]:
    out: list[dict] = [
        {"code": "weekly_open", "ar": _AR["weekly_open"], "tz": _WEEK["tz"],
         "weekday": 6, "hhmm": _WEEK["hhmm"]},
        {"code": "weekly_close", "ar": _AR["weekly_close"], "tz": _WEEK["tz"],
         "weekday": 4, "hhmm": _WEEK["hhmm"]},
    ]
    for s in _SESSIONS:
        for kind in ("open", "close"):
            out.append({"code": f"{s['key']}_{kind}", "ar": _AR[f"{s['key']}_{kind}"],
                        "tz": s["tz"], "weekday": None, "hhmm": s[kind]})
    # the flagship daily card rides the Sydney open (the day's first session)
    out.append({"code": "daily_capital", "ar": _AR["daily_capital"], "tz": _SESSIONS[0]["tz"],
                "weekday": None, "hhmm": _SESSIONS[0]["open"]})
    return out


def _hhmm(h: str) -> tuple[int, int]:
    a, b = str(h).split(":")
    return int(a), int(b)


def due_market_events(last_utc: datetime | None, now_utc: datetime) -> list[dict]:
    """Every scheduled occurrence whose UTC moment falls inside (last, now] —
    sorted by moment, each carrying its local date as the dedupe key."""
    if last_utc is None or last_utc >= now_utc:
        return []
    out: list[dict] = []
    for d in _def_events():
        hh, mm = _hhmm(d["hhmm"])
        weekdays = (d["weekday"],) if d["weekday"] is not None else (0, 1, 2, 3, 4)
        for ld in _scan_dates(now_utc, d["tz"]):
            if ld.weekday() not in weekdays:
                continue
            m = _occurrence_utc(d["tz"], ld.weekday(), hh, mm, ld)
            if m is None or not (last_utc < m <= now_utc):
                continue
            out.append({
                "code": d["code"], "ar": d["ar"], "event_date": ld.isoformat(),
                "moment_utc": m, "mecca": mecca_line(m),
                "dst": dst_label(d["tz"], m),
                "tz": d["tz"],
            })
    out.sort(key=lambda e: e["moment_utc"])
    return out


def upcoming_events(now_utc: datetime, n: int = 4) -> list[dict]:
    """The next n scheduled occurrences after now (for the admin centre)."""
    out: list[dict] = []
    for d in _def_events():
        hh, mm = _hhmm(d["hhmm"])
        weekdays = (d["weekday"],) if d["weekday"] is not None else (0, 1, 2, 3, 4)
        tz = d["tz"]
        today = now_utc.astimezone(tz).date()
        for k in range(0, 9):
            ld = today + timedelta(days=k)
            if ld.weekday() not in weekdays:
                continue
            m = _occurrence_utc(tz, ld.weekday(), hh, mm, ld)
            if m is None or m <= now_utc:
                continue
            out.append({
                "code": d["code"], "ar": d["ar"], "moment_utc": m,
                "mecca": mecca_line(m), "dst": dst_label(tz, m),
            })
            break
    out.sort(key=lambda e: e["moment_utc"])
    return out[:n]
