"""«لوحة الإدارة السفلية» — v8.27.0, the ALL-BOTTOM decree.

The owner's decree (v8.25.0 + v8.27.0): EVERY admin button lives in the
bottom reply keyboard — in the SAME colored shape. No more dual systems:
an admin page renders its text and its menu rides the client keyboard
(same labels, same Bot API 9.4 `style` colors), never as inline rows
under the message.

The machinery (zero logic duplication — the iron contract):
  * the static panel (8 section keys + the WebApp opener) carries the EXACT
    callback_data of the inline admin_menu twins, so every press — panel or
    old inline — dispatches through the SAME `dispatcher.buttons` pipeline
    (receipt + armor + feedback + budget);
  * `reply_markup_from_inline()` converts ANY admin page's inline menu into
    the same-shape colored reply keyboard and registers its labels in the
    text-route map ({label → callback_data}) — every dynamic page converts
    automatically, per-signal keys included;
  * the route map persists in the DB (survives restarts);
  * the old /admin //menu commands stay registered and keep working as the
    typed rollback path.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from fysb import config, db
from fysb.ui.keyboards import VALID_STYLES

try:
    from telegram import (InlineKeyboardMarkup, KeyboardButton,
                          ReplyKeyboardMarkup, WebAppInfo)
    _HAS_REPLY = True
except Exception:                                     # pragma: no cover
    InlineKeyboardMarkup = KeyboardButton = ReplyKeyboardMarkup = WebAppInfo = None
    _HAS_REPLY = False

# The section manifest — text is the router key AND the button label; the data
# is the EXACT callback_data of the inline admin_menu twin (full parity).
SECTIONS = (
    ("📊 لوحة المعلومات", "a:stats", "primary"),
    ("📡 الإشارات والمحرك", "a:hub:trading", "success"),
    ("👥 المستخدمون والمالية", "a:hub:finance", "primary"),
    ("📺 القنوات والتواصل", "a:hub:comms", "primary"),
    ("🏦 الوسطاء والتنفيذ", "a:hub:execution", "primary"),
    ("🛡 النظام والأمان", "a:hub:system", "danger"),
    ("💳 المدفوعات", "a:payments", "success"),
    ("🖥 حالة النظام", "a:health", "success"),
)
SECTION_TEXTS = tuple(t for t, _, _ in SECTIONS)
SECTION_DATA = {t: d for t, d, _ in SECTIONS}

_ROUTE_MAP_KEY = "admin_reply_routes"
_route_map: dict[str, str] = {}        # label → callback_data (cumulative session)
last_page_map: dict[str, str] = {}     # label → callback_data (the LAST converted page)
_route_loaded = False


def _load_route_map_sync() -> None:
    """Lazy DB load — the map survives restarts (the persisted keyboard's
    labels keep routing after a fresh boot)."""
    global _route_loaded
    if _route_loaded:
        return
    _route_loaded = True
    try:
        raw = db.get_setting(_ROUTE_MAP_KEY, "")
        if raw:
            stored = json.loads(raw)
            if isinstance(stored, dict):
                for k, v in stored.items():
                    _route_map.setdefault(str(k), str(v))
    except Exception:
        pass


def _persist_route_map() -> None:
    try:
        db.set_setting(_ROUTE_MAP_KEY, json.dumps(_route_map, ensure_ascii=False))
    except Exception:
        pass                                           # never block a page on persistence


def update_row_from_tag(tag: str) -> tuple[str, str] | None:
    """The «⚡ التحديث الآن» row (label, data) — identical to the inline
    admin_menu's update button when a newer release exists."""
    if not tag:
        return None
    return (f"⚡ التحديث الآن — v{str(tag).lstrip('vV')} (اضغط للتحديث)", "a:updlatest")


def _rbtn(text: str, style: str | None = None):
    if style in VALID_STYLES:
        try:
            return KeyboardButton(text, style=style)
        except Exception:                              # older Bot API server
            return KeyboardButton(text)
    return KeyboardButton(text)


def _register(text: str, data: str) -> None:
    if _route_map.get(text) != data:
        _route_map[text] = data


def admin_reply_keyboard(extra_rows: list[tuple[str, str]] = ()) -> ReplyKeyboardMarkup | None:
    """The main panel — WebApp opener + the 8 colored section keys, plus any
    dynamic first rows (the update installer) registered for the router."""
    if not _HAS_REPLY:
        return None
    rows = []
    for text, data in extra_rows:
        _register(text, data)
        rows.append([_rbtn(text, "success")])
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
                                   input_field_placeholder="أوامر الإدارة…")
    except Exception:
        try:
            return ReplyKeyboardMarkup(rows, resize_keyboard=True)
        except Exception:
            return None


def home_markup_for_tag(tag: str = "") -> ReplyKeyboardMarkup | None:
    """The panel for the home CARD deliveries (/start, /admin) — carries the
    dynamic «⚡ التحديث الآن» row when a newer release exists."""
    row = update_row_from_tag(tag)
    return admin_reply_keyboard(extra_rows=[row] if row else [])


def admin_home_reply_markup() -> ReplyKeyboardMarkup | None:
    """The panel as the HOME keyboard (fallback pages' admin side)."""
    return admin_reply_keyboard()


def reply_markup_from_inline(markup) -> ReplyKeyboardMarkup | None:
    """v8.27.0 — «الأزرار كلها سفلية بنفس الشكل»: convert an admin page's
    InlineKeyboardMarkup into the SAME-SHAPE colored reply keyboard (same
    labels, same styles, same row layout) and register every label in the
    text-route map. URL rows ride along as web_app keys when possible;
    anything non-convertible is dropped. Returns None when nothing in the
    menu is convertible (the caller then keeps the original markup)."""
    if not _HAS_REPLY or not isinstance(markup, InlineKeyboardMarkup):
        return None
    _load_route_map_sync()
    rows: list[list] = []
    page_map: dict[str, str] = {}
    # PTB 22.8: InlineKeyboardMarkup rows live in `inline_keyboard` (test fakes
    # may carry `keyboard`) — accept both, never guess.
    src_rows = (getattr(markup, "inline_keyboard", None)
                or getattr(markup, "keyboard", None) or [])
    # copy_text is an INLINE-ONLY native feature (reply keyboards cannot carry
    # it): a page whose interaction depends on copy buttons keeps its inline
    # delivery — honesty beats uniformity.
    for row in src_rows:
        for b in row:
            if getattr(b, "copy_text", None) is not None:
                return None
    for row in src_rows:
        r: list = []
        for b in row:
            cb = getattr(b, "callback_data", None)
            if cb:
                _register(b.text, cb)
                page_map[b.text] = cb
                r.append(_rbtn(b.text, getattr(b, "style", None)))
            elif getattr(b, "web_app", None) is not None:
                try:
                    r.append(KeyboardButton(b.text, web_app=b.web_app))
                except Exception:
                    pass
        if r:
            rows.append(r)
    if not rows:
        return None
    global last_page_map
    last_page_map = page_map
    _persist_route_map()
    try:
        return ReplyKeyboardMarkup(rows, is_persistent=True, resize_keyboard=True,
                                   input_field_placeholder="أوامر الإدارة…")
    except Exception:
        try:
            return ReplyKeyboardMarkup(rows, resize_keyboard=True)
        except Exception:
            return None


def home_panel_from_menu(markup) -> ReplyKeyboardMarkup | None:
    """The a:home conversion: the MAIN panel, carrying the dynamic update
    row extracted from the inline admin_menu when a newer release exists."""
    extra: list[tuple[str, str]] = []
    try:
        src_rows = (getattr(markup, "inline_keyboard", None)
                    or getattr(markup, "keyboard", None) or [])
        for row in src_rows:
            for b in row:
                if (getattr(b, "callback_data", "") or "") == "a:updlatest":
                    extra.append((b.text, "a:updlatest"))
    except Exception:
        pass
    return admin_reply_keyboard(extra_rows=extra)


async def ensure_admin_bottom_keyboard(bot, uid: int, force: bool = False) -> bool:
    """The once-per-version welcome card that announces the panel (the panel
    itself now restores on every home/start delivery — this is only the
    announcement). Returns True when a keyboard message went out."""
    if not _HAS_REPLY:
        return False
    mark = f"v{config.VERSION}"
    if not force and (db.get_setting("bottom_kb_version", "") or "") == mark:
        return False
    markup = admin_reply_keyboard()
    if markup is None:
        return False
    await bot.send_message(
        uid,
        "👑 <b>لوحة الإدارة السفلية جاهزة</b>\n"
        "<blockquote>▎كل أزرار الإدارة الآن بألوانها أسفل المحادثة — لا أزرار وسط الشاشة\n"
        "▎الأوامر المكتوبة (/admin /menu…) تعمل كمسار احتياطي دائم</blockquote>",
        reply_markup=markup, parse_mode="HTML")
    db.set_setting("bottom_kb_version", mark)
    return True


def is_section_text(text: str) -> bool:
    t = (text or "").strip()
    if t in SECTION_TEXTS:
        return True
    _load_route_map_sync()
    return t in _route_map


async def _route_through_buttons(data: str, msg, user, context) -> None:
    """Dispatch ONE converted press through the SAME pipeline as an inline
    press — dispatcher.buttons (receipt + armor + feedback + budgets). The
    q-like mirrors the tests' MockQuery surface (message.reply_text present,
    answer() async no-op)."""
    async def _noop(*a, **k):
        return None

    q_like = SimpleNamespace(message=msg, from_user=user, data=data,
                             message_chat=None, answer=_noop,
                             edit_message_text=_noop)
    from fysb.handlers import dispatcher
    await dispatcher.buttons(SimpleNamespace(callback_query=q_like), context)


async def handle_admin_section_text(update, context) -> bool:
    """The parallel text router — called FIRST from inputs.on_text. Resolves
    the pressed label (static section key or a converted page key) into its
    callback_data and dispatches through dispatcher.buttons. Returns True
    when the text was consumed."""
    if not config.ADMIN_ID or update.effective_user.id != config.ADMIN_ID:
        return False
    msg = update.effective_message
    text = (msg.text or "").strip()
    if not text:
        return False
    data = SECTION_DATA.get(text)
    if data is None:
        _load_route_map_sync()
        data = _route_map.get(text)
    if data is None:
        return False
    context.user_data.pop("signow_draft", None)
    await _route_through_buttons(data, msg, update.effective_user, context)
    return True
