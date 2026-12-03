"""«اللوحة الملكية السفلية» — v8.25.0, the owner's luxury BOTTOM keyboard.

Owner decree (option ب): the eight admin sections + the WebApp button live
under the chat input as a persistent, COLORED reply keyboard (Bot API 9.4
`style` — PTB 22.8 supports `KeyboardButton(style=...)` alongside
`web_app=...`; verified against the installed library). The eight section
buttons dispatch through the EXACT same handlers as their inline twins — a
parallel text router, zero changes to the live logic. The old /admin /menu
commands stay registered and keep working as the instant rollback path.
"""
from __future__ import annotations

from types import SimpleNamespace

from fysb import config
from fysb.ui import keyboards as kb
from fysb.ui.keyboards import VALID_STYLES

try:
    from telegram import KeyboardButton, ReplyKeyboardMarkup, WebAppInfo
    _HAS_REPLY = hasattr(KeyboardButton.__init__.__doc__ or "", "web_app") or True
except Exception:                                     # pragma: no cover
    KeyboardButton = ReplyKeyboardMarkup = WebAppInfo = None
    _HAS_REPLY = False

# The section manifest — text is the router key AND the button label
# (unique, emoji-tinted, mirroring the inline admin_menu exactly).
SECTIONS = (
    ("📊 لوحة المعلومات", "stats", "primary"),
    ("📡 الإشارات والمحرك", "hub:trading", "success"),
    ("👥 المستخدمون والمالية", "hub:finance", "primary"),
    ("📺 القنوات والتواصل", "hub:comms", "primary"),
    ("🏦 الوسطاء والتنفيذ", "hub:execution", "primary"),
    ("🛡 النظام والأمان", "hub:system", "danger"),
    ("💳 المدفوعات", "payments", "success"),
    ("🖥 حالة النظام", "health", "success"),
)
SECTION_TEXTS = tuple(t for t, _, _ in SECTIONS)

_HOME_KB_VERSION_KEY = "bottom_kb_version"


def _rbtn(text: str, style: str | None = None):
    if style in VALID_STYLES:
        try:
            return KeyboardButton(text, style=style)
        except Exception:                              # older Bot API server
            return KeyboardButton(text)
    return KeyboardButton(text)


def admin_reply_keyboard() -> ReplyKeyboardMarkup | None:
    """The persistent luxury bottom keyboard — colored rows mirroring the
    inline admin_menu, plus the WebApp opener when the panel is live."""
    if not _HAS_REPLY:
        return None
    rows = []
    if config.webapp_ready():
        try:
            rows.append([KeyboardButton("👑 فتح لوحة الإدارة (WebApp)",
                                        web_app=WebAppInfo(url=config.webapp_page_url("/admin")))])
        except Exception:
            pass                                       # panel flapped — skip the row
    rows.append([_rbtn("📊 لوحة المعلومات", "primary"), _rbtn("📡 الإشارات والمحرك", "success")])
    rows.append([_rbtn("👥 المستخدمون والمالية", "primary"), _rbtn("📺 القنوات والتواصل", "primary")])
    rows.append([_rbtn("🏦 الوسطاء والتنفيذ", "primary"), _rbtn("🛡 النظام والأمان", "danger")])
    rows.append([_rbtn("💳 المدفوعات", "success"), _rbtn("🖥 حالة النظام", "success")])
    try:
        return ReplyKeyboardMarkup(rows, is_persistent=True, resize_keyboard=True,
                                   input_field_placeholder="أوامر الإدارة الملكية…")
    except Exception:
        try:
            return ReplyKeyboardMarkup(rows, resize_keyboard=True)
        except Exception:
            return None


async def ensure_admin_bottom_keyboard(bot, uid: int, force: bool = False) -> bool:
    """Deliver the keyboard ONCE per release version (re-sending the same
    persistent keyboard is harmless; once per version keeps the chat clean).
    Returns True when a keyboard message went out."""
    if not _HAS_REPLY:
        return False
    mark = f"v{config.VERSION}"
    from fysb import db as _db
    if not force and (_db.get_setting(_HOME_KB_VERSION_KEY, "") or "") == mark:
        return False
    markup = admin_reply_keyboard()
    if markup is None:
        return False
    await bot.send_message(
        uid,
        "👑 <b>اللوحة الملكية السفلية جاهزة</b>\n"
        "<blockquote>▎أقسام الإدارة كلها الآن بألوانها أسفل المحادثة — ضغطة واحدة لكل قسم\n"
        "▎الأزرار الوسطى تبقى كما هي للتحكم العمقي، و/القائمة تعمل كمسار احتياطي دائم</blockquote>",
        reply_markup=markup, parse_mode="HTML")
    _db.set_setting(_HOME_KB_VERSION_KEY, mark)
    return True


async def _render_section(q_like, uid: int, context, bot, route: str) -> None:
    """Dispatch ONE section route through the SAME inline handlers (parallel
    router — the live logic is never duplicated)."""
    from fysb.handlers import admin_core
    from fysb.handlers.common import render
    from fysb import db as _db
    if route == "stats":
        await admin_core.admin_stats(q_like, uid, context, bot)
        return
    if route == "payments":
        from fysb.handlers import admin_core as _ac
        # the payments page lives on the same handler family (a:payments)
        q_like.data = "a:payments"
        from fysb.handlers import dispatcher as _disp
        await _disp._route_admin(q_like, context, uid, "payments")
        return
    if route == "health":
        q_like.data = "a:health"
        from fysb.handlers import dispatcher as _disp
        await _disp._route_admin(q_like, context, uid, "health")
        return
    if route.startswith("hub:"):
        arg = route.split(":", 1)[1]
        hub = kb.ADMIN_HUBS.get(arg)
        if hub:
            title, builder = hub
            now_ksa = config.mecca_time_12h()
            await render(q_like, f"{title}\n🕒 <code>{now_ksa}</code>", builder(), bot)
            return
    await _render_home(q_like, bot)


async def _render_home(q_like, bot) -> None:
    from fysb.handlers.common import deliver_admin_home
    await deliver_admin_home(q_like, bot)


def is_section_text(text: str) -> bool:
    return (text or "").strip() in SECTION_TEXTS


async def handle_admin_section_text(update, context) -> bool:
    """The parallel text router — called FIRST from inputs.on_text. Returns
    True when the text was one of the section keys (consumed)."""
    if not config.ADMIN_ID or update.effective_user.id != config.ADMIN_ID:
        return False
    text = (update.effective_message.text or "").strip()
    if text not in SECTION_TEXTS:
        return False
    uid = config.ADMIN_ID
    msg = update.effective_message
    user = update.effective_user
    q_like = SimpleNamespace(message=msg, from_user=user, data="")
    context.user_data.pop("signow_draft", None)
    route = dict((t, r) for t, r, _ in SECTIONS)[text]
    await _render_section(q_like, uid, context, context.bot, route)
    return True
