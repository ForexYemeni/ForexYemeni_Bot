"""v8.29.0 — «الاستقبال الرسمي»: the luxurious new-user onboarding tour.

Owner decrees baked into this module:
  * STRATEGIES BY THEIR TRUE IDENTITY — never by success percentages. The
    strategy pages in this flow carry the mechanical truth (state, description,
    HOW-IT-WORKS) and ZERO win-rate/R/rank numbers; live performance stays in
    the signals archive where it belongs.
  * EVERYTHING EDITABLE FROM THE ADMIN ACCOUNT — every stage's title, text,
    photo/video and captions are admin-editable (persisted as JSON over
    code defaults), with a preview-as-user mode and per-user resend.
  * Fully optional (never blocks the main panel), resumable, and the
    completion reward (+N free-trial hours) is granted exactly ONCE.

Live honesty: the only numbers that ever appear here come from LIVE services
(plan_live_scope, the signals archive, the strategy registry) — never baked
into code content.
"""
from __future__ import annotations

import json

from fysb import db
from fysb.config import log

STAGES_COUNT = 7
STORAGE_KEY = "onboard_stages"
ENABLE_KEY = "onboard_enabled"
REWARD_KEY = "onboard_reward_hours"

# step bookkeeping on users.onboard_step: 0 = untouched, 1..7 = reached stage,
# 8 = completed, -1 = skipped. users.onboarded_at = completion timestamp.
STEP_COMPLETED = 8
STEP_SKIPPED = -1

STAGE_TITLES = (
    "الافتتاح الرسمي",
    "كيف يفكر محركك",
    "التحليلات — عينك على السوق",
    "الإشارات — تشريح حي",
    "الاستراتيجيات — الحقيقة الكاملة",
    "باقتك وحقوقك",
    "ابدأ بأمان — أول خطواتك",
)

_DEFAULT_TEXTS = (
    # 1 — الافتتاح الرسمي
    "👑 <b>أهلاً بك في ForexYemeni</b>\n"
    "<blockquote>"
    "▎أنت الآن داخل منصة تحليل وإشارات مبنية على قاعدة واحدة لا تُكسر:\n"
    "▎<b>المحرك يتغذى على شموع سوق حقيقية موثقة — ولا يخترع رقماً أبداً.</b>\n\n"
    "▎🔬 تحليل فوري لأي سوق بشارت فاخر\n"
    "▎📡 إشارات مولدة بمنهجيات تدويل عالمية وتُتتبع لحظياً\n"
    "▎🛡 بوابات صدق مؤسسية تحرس كل حساب وكل إشارة\n"
    "</blockquote>\n"
    "اضغط <b>التالي</b> لتعرف كيف يفكر محركك من الداخل.",

    # 2 — كيف يفكر المحرك
    "🧠 <b>خط إنتاج الإشارة — من البيانات إلى يدك</b>\n"
    "<blockquote>"
    "▎1️⃣ شموع سوق حية موثقة (رفض أي لقطة قديمة — بوابة القِدم)\n"
    "▎2️⃣ حساب على الشموع <b>المغلقة</b> حصراً — قانون عدم إعادة الرسم\n"
    "▎3️⃣ 18 منهجية تتقيّم كل سوق بالتوازي\n"
    "▎4️⃣ بوابة الجودة: لا تخرج إشارة إلا إذا اجتازت شروطها الميكانيكية\n"
    "▎5️⃣ تتبع لحظي: دخول موثق → أهداف → إدارة الوقف — كلها بشموع فعلية\n"
    "</blockquote>\n"
    "وإن تعذر جلب البيانات؟ المحرك <b>يفشل بصدق</b> — لا إشارة من هواء.",

    # 3 — التحليلات
    "🔬 <b>التحليلات — عينك على السوق</b>\n"
    "<blockquote>"
    "▎⚡ <b>تحليل الآن</b>: اختر السوق والإطار واقرأ التحليل الكامل "
    "(الاتجاه، المناطق، السيناريوهات) مع شارت فاخر — في ثوانٍ\n"
    "▎📊 <b>الشارتات الفاخرة</b>: خرائط سعرية بنفس جودة منصات المحترفين\n"
    "▎📡 <b>قنوات التحليل المجدولة</b>: تحليل دوري تلقائي لأي قناة تملكها "
    "بالفترة التي تختارها\n"
    "</blockquote>\n"
    "جرّبها الآن من زر <b>«🔬 تحليل الآن»</b> في لوحتك السفلية.",

    # 4 — الإشارات (يُدمج معها مثال حي ديناميكي)
    "📡 <b>الإشارات — تشريح إشارة حقيقية</b>\n"
    "<blockquote>"
    "▎كل إشارة تحمل: الدخول · وقف الخسارة · ثلاثة أهداف · جودة الإصدار\n"
    "▎وتُحدَّث لك تلقائياً: تفعيل الدخول ببيانات السوق، ثم كل هدف عند تحققه\n"
    "▎مع <b>العائد المستقل لكل هدف (R)</b> والربح النظري بلوتك\n"
    "</blockquote>\n"
    "وبعد الهدف الأول؟ الوقف الافتراضي للمتابعة يُعلن داخل البوت بصدق — "
    "بلا أي ادعاء بتنفيذ لدى وسيطك.\n"
    "{live_example}\n"
    "التزم بقانون الذهب الأول: <b>حجم الصفقة من الوقف، لا من الحماس</b>.",

    # 5 — الاستراتيجيات (يُدمج معها سجل الهويات الحي)
    "🧩 <b>الاستراتيجيات — الحقيقة الكاملة، بلا تجميل</b>\n"
    "<blockquote>"
    "▎هذه المنهجيات الفعّالة في محركك <b>الآن</b> — كل واحدة ببطاقة تعريف "
    "تحكي: ما هي، وكيف يدخلها المحرك ميكانيكياً خطوة بخطوة\n"
    "▎لا نسب ولا وعود هنا — الأداء الحي يعيش في أرشيف الإشارات حيث يمكن "
    "التحقق منه بنفسك\n"
    "</blockquote>\n"
    "{strat_list}\n"
    "اضغط أي استراتيجية لقراءة هويتها الكاملة.",

    # 6 — باقتك وحقوقك (أرقام حية من plan_live_scope)
    "💎 <b>باقتك — ما تملكه بالضبط الآن</b>\n"
    "{plan_block}\n"
    "<blockquote>"
    "▎ما يظهر أعلاه هو <b>النطاق الحي الفعلي</b> لما يمكنك استخدامه فوراً — "
    "كل ما تفعله الإدارة من فتح/إغلاق ينعكس هنا لحظياً وبصدق\n"
    "</blockquote>",

    # 7 — ابدأ بأمان
    "🏁 <b>ابدأ بأمان — أول خطواتك</b>\n"
    "<blockquote>"
    "▎1️⃣ افتح <b>🧪 حسابك التجريبي</b> — رصيد تدريبي يحاكي السوق الحقيقي\n"
    "▎2️⃣ فعّل <b>📡 الإشارات التلقائية</b> من لوحتك — الإشارات تصلك لحظة ولادتها\n"
    "▎3️⃣ اقرأ بطاقة كل إشارة <b>قبل التنفيذ</b> — الدخول والوقف والأهداف والحجم الآمن\n"
    "</blockquote>\n"
    "⚖️ <b>قانون رأس المال:</b> المخاطرة العاقلة 1-2% من الحساب في الصفقة — "
    "البوت يعطيك الحساب، والانضباط يعطيك البقاء.\n"
    "{reward_line}",
)


def _default_stages() -> list[dict]:
    return [
        {"n": i + 1, "title": STAGE_TITLES[i], "text": _DEFAULT_TEXTS[i],
         "media_type": "", "media_file_id": "", "media_caption": ""}
        for i in range(STAGES_COUNT)
    ]


def enabled() -> bool:
    return (db.get_setting(ENABLE_KEY, "1") or "1") == "1"


def set_enabled(v: bool) -> None:
    db.set_setting(ENABLE_KEY, "1" if v else "0")


def reward_hours() -> int:
    try:
        return max(0, int(float(db.get_setting(REWARD_KEY, "12") or "12")))
    except Exception:
        return 12


def set_reward_hours(h: int) -> None:
    db.set_setting(REWARD_KEY, max(0, int(h)))


def get_stages() -> list[dict]:
    """Merged view: admin edits (JSON) layered over code defaults."""
    base = {s["n"]: s for s in _default_stages()}
    raw_str = db.get_setting(STORAGE_KEY, "") or ""
    if raw_str.strip():
        try:
            raw = json.loads(raw_str)
            for k, v in (raw or {}).items():
                n = int(k)
                if n in base and isinstance(v, dict):
                    for f, dv in (("title", ""), ("text", ""), ("media_type", ""),
                                  ("media_file_id", ""), ("media_caption", "")):
                        base[n][f] = str(v.get(f, dv) or dv)
        except Exception as e:
            log.warning("onboard stages parse failed: %s", e)
    return [base[n] for n in range(1, STAGES_COUNT + 1)]


def get_stage(n: int) -> dict:
    n = max(1, min(STAGES_COUNT, int(n)))
    return get_stages()[n - 1]


def update_stage(n: int, **fields) -> None:
    """Persist ONLY the provided fields for stage n (merged over defaults)."""
    n = max(1, min(STAGES_COUNT, int(n)))
    try:
        cur = json.loads(db.get_setting(STORAGE_KEY, "") or "")
    except Exception:
        cur = {}
    cur = cur if isinstance(cur, dict) else {}
    row = cur.get(str(n)) or {}
    for f in ("title", "text", "media_type", "media_file_id", "media_caption"):
        if f in fields and fields[f] is not None:
            row[f] = str(fields[f])
    cur[str(n)] = row
    db.set_setting(STORAGE_KEY, json.dumps(cur, ensure_ascii=False))


def reset_stage(n: int) -> None:
    try:
        cur = json.loads(db.get_setting(STORAGE_KEY, "") or "")
        cur.pop(str(int(n)), None)
        db.set_setting(STORAGE_KEY, json.dumps(cur, ensure_ascii=False))
    except Exception:
        pass


def _user_row(uid: int) -> dict | None:
    with db.conn() as c:
        r = c.execute("SELECT user_id, onboarded_at, onboard_step, is_blocked, trial_bonus_hours "
                      "FROM users WHERE user_id=?", (int(uid),)).fetchone()
        return dict(r) if r else None


def is_done(uid: int, u_row: dict | None = None) -> bool:
    u = u_row or _user_row(uid)
    return bool(u and (u.get("onboarded_at") or ""))


def start_step(uid: int, u_row: dict | None = None) -> int | None:
    """The stage to open on /start (None = the tour must not open)."""
    u = u_row or _user_row(uid)
    if not u or u.get("is_blocked") or is_done(uid, u):
        return None
    step = int(u.get("onboard_step") or 0)
    if step >= STEP_COMPLETED:      # defensive: a completed row never re-opens
        return None
    return step if 1 <= step <= STAGES_COUNT else 1


def _stamp_step(uid: int, step: int) -> None:
    with db.tx(immediate=True) as c:
        c.execute("UPDATE users SET onboard_step=? WHERE user_id=? AND COALESCE(onboarded_at,'')=''",
                  (int(step), int(uid)))


def advance(uid: int, reached: int) -> str:
    """Advance to `reached`; completing the LAST stage stamps + rewards ONCE.
    Returns 'completed' | 'advanced'."""
    from fysb import config
    reached = max(1, min(STAGES_COUNT + 1, int(reached)))
    u = _user_row(uid)
    if not u or (u.get("onboarded_at") or ""):
        return "advanced"
    if reached > STAGES_COUNT:
        already = int(u.get("onboard_step") or 0) >= STEP_COMPLETED
        with db.tx(immediate=True) as c:
            c.execute("UPDATE users SET onboard_step=?, onboarded_at=? "
                      "WHERE user_id=? AND COALESCE(onboarded_at,'')=''",
                      (STEP_SKIPPED if already else STEP_COMPLETED, config.now(), int(uid)))
        return "completed" if not already else "advanced"
    _stamp_step(uid, reached)
    return "advanced"


def complete(uid: int) -> bool:
    """Explicit completion stamp; True exactly ONCE (the reward rides it)."""
    from fysb import config
    u = _user_row(uid)
    if not u or (u.get("onboarded_at") or ""):
        return False
    with db.tx(immediate=True) as c:
        cur = c.execute("UPDATE users SET onboard_step=?, onboarded_at=? "
                        "WHERE user_id=? AND COALESCE(onboarded_at,'')=''",
                        (STEP_COMPLETED, config.now(), int(uid))).rowcount
    return bool(cur)


def skip(uid: int) -> None:
    from fysb import config
    u = _user_row(uid)
    if not u or (u.get("onboarded_at") or ""):
        return
    with db.tx(immediate=True) as c:
        c.execute("UPDATE users SET onboard_step=?, onboarded_at=? WHERE user_id=?",
                  (STEP_SKIPPED, config.now(), int(uid)))


def relaunch(uid: int) -> bool:
    """Admin resend: re-open the tour for one user from stage 1 (honest
    re-entry — the completion stamp is cleared, the reward is NOT re-granted
    because trial_bonus_hours keeps its value)."""
    with db.tx(immediate=True) as c:
        cur = c.execute("UPDATE users SET onboard_step=1, onboarded_at='' WHERE user_id=?",
                        (int(uid),)).rowcount
    return bool(cur)


def grant_reward(uid: int) -> int:
    """Add reward_hours to the user's FREE-trial window — granted EXACTLY ONCE
    per user lifetime (onboard_reward_at stamp guards any caller, not just the
    happy path). Returns the hours actually granted (0 = already granted/none)."""
    h = reward_hours()
    if h <= 0:
        return 0
    from fysb import config
    with db.tx(immediate=True) as c:
        cur = c.execute("""UPDATE users SET trial_bonus_hours=trial_bonus_hours+?,
                           onboard_reward_at=?
                           WHERE user_id=? AND COALESCE(onboard_reward_at,'')=''""",
                        (int(h), config.now(), int(uid))).rowcount
    return h if cur else 0


def funnel() -> dict:
    """The admin drop-off view: how far the audience travels."""
    with db.conn() as c:
        started = c.execute("SELECT COUNT(*) n FROM users WHERE onboard_step>0 OR "
                            "COALESCE(onboarded_at,'')!=''").fetchone()["n"]
        per_step = {}
        for k in range(1, STAGES_COUNT + 1):
            per_step[k] = c.execute("SELECT COUNT(*) n FROM users WHERE onboard_step=? AND "
                                    "COALESCE(onboarded_at,'')=''", (k,)).fetchone()["n"]
        completed = c.execute("SELECT COUNT(*) n FROM users WHERE onboard_step=?",
                              (STEP_COMPLETED,)).fetchone()["n"]
        skipped = c.execute("SELECT COUNT(*) n FROM users WHERE onboard_step=?",
                            (STEP_SKIPPED,)).fetchone()["n"]
    return {"started": started, "per_step": per_step, "completed": completed, "skipped": skipped}


def latest_signal_row() -> dict | None:
    """The LATEST real signal row (any status) for the honest stage-4 example."""
    with db.conn() as c:
        r = c.execute("SELECT * FROM signals ORDER BY id DESC LIMIT 1").fetchone()
        return dict(r) if r else None


def live_strategies() -> list[dict]:
    """The IMPLEMENTED + enabled + verified strategies with their TRUE identity
    (title/description) — deliberately NO performance numbers."""
    from fysb.engines.strategies import REGISTRY
    out = []
    with db.conn() as c:
        rows = c.execute("SELECT code, title, description FROM strategy_catalog "
                         "WHERE enabled=1 AND verified=1 ORDER BY code").fetchall()
    for r in rows:
        code = str(r["code"] or "").upper()
        if REGISTRY.get(code) is None:
            continue
        out.append({"code": code, "title": str(r["title"] or code),
                    "description": str(r["description"] or "")})
    return out


def strategy_identity_page(code: str) -> str:
    """The identity card for one strategy inside the tour — mechanical truth
    ONLY. No win rates, no R averages, no ranks (owner decree). Every raw
    catalog field is esc()ed — a "<" in a description must never kill the
    Telegram HTML parse and strand the user on a dead page."""
    from fysb.theme import esc
    from fysb.services import strategy_info as si
    code = (code or "").upper()
    with db.conn() as c:
        row = c.execute("SELECT title, description, enabled, verified FROM strategy_catalog WHERE code=?",
                        (code,)).fetchone()
    if not row:
        return f"🧩 <b>{esc(code)}</b> — غير موجودة في الكتالوج الحالي."
    state = ("🟢 مفعلة في المحرك — الإشارة مشروطة بقواعدها الميكانيكية"
             if (row["enabled"] and row["verified"]) else "🔵 موثقة — معطلة من الإدارة حالياً")
    lines = [f"🧩 <b><u>{esc(code)}</u></b> — {esc(row['title'] or code)}",
             "<blockquote>"
             f"▎📌 الحالة: <b>{state}</b>\n"
             f"▎📖 {esc(row['description'] or '—')}",
             "</blockquote>"]
    steps = si.HOW_IT_WORKS.get(code)
    if steps:
        lines.append("⚙️ <b>كيف يدخلها المحرك فعلياً (القواعد الميكانيكية):</b>")
        lines.append("<blockquote>" + "\n".join(f"▎{i + 1}. {esc(s)}" for i, s in enumerate(steps)) + "</blockquote>")
    lines.append("<i>هذه هويتها التعريفية — أداؤها الحي تتابعه بنفسك في أرشيف الإشارات "
                 "وداخل كل بطاقة تحديث.</i>")
    return "\n".join(lines)
