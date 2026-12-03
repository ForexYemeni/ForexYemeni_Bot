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

# v8.28.0 — the maps are SCOPE-AWARE: the SAME label can exist in two scopes
# («⚡ إشارة الآن» routes a:signow for the admin, u:signow for a user) — one
# global map would misroute. Each scope persists under its own settings key.
_MAP_KEYS = {"a": "admin_reply_routes", "u": "user_reply_routes", "p": "partner_reply_routes"}
_scope_maps: dict[str, dict[str, str]] = {"a": {}, "u": {}, "p": {}}
_route_loaded = False
last_page_map: dict[str, str] = {}     # label → data (the LAST converted page, any scope)


def _scope_of(data: str) -> str:
    return data.split(":", 1)[0] if data[:2] in ("a:", "u:", "p:") else "u"


def __getattr__(name: str):
    """PEP 562 compatibility surface: `_route_map` keeps resolving to the
    admin scope's map for existing inspectors/tests."""
    if name == "_route_map":
        return _scope_maps["a"]
    raise AttributeError(name)


def _load_route_map_sync() -> None:
    """Lazy DB load — the maps survive restarts (the persisted keyboard's
    labels keep routing after a fresh boot)."""
    global _route_loaded
    if _route_loaded:
        return
    _route_loaded = True
    for scope, key in _MAP_KEYS.items():
        try:
            raw = db.get_setting(key, "")
            if raw:
                stored = json.loads(raw)
                if isinstance(stored, dict):
                    m = _scope_maps[scope]
                    for k, v in stored.items():
                        m.setdefault(str(k), str(v))
        except Exception:
            pass


def _persist_route_map(scope: str) -> None:
    try:
        db.set_setting(_MAP_KEYS[scope], json.dumps(_scope_maps[scope], ensure_ascii=False))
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


def _register(text: str, data: str) -> bool:
    """Register label→route in memory; True only when the map CHANGED (the
    caller persists on change alone — a warm re-render of the same page must
    never spend a DB write, the v8.15.0 latency budget rides on that)."""
    scope = _scope_of(data)
    m = _scope_maps[scope]
    if m.get(text) != data:
        m[text] = data
        return True
    return False


def admin_reply_keyboard(extra_rows: list[tuple[str, str]] = ()) -> ReplyKeyboardMarkup | None:
    """The main panel — WebApp opener + the 8 colored section keys, plus any
    dynamic first rows (the update installer) registered for the router."""
    if not _HAS_REPLY:
        return None
    rows = []
    extra_changed = False
    for text, data in extra_rows:
        extra_changed = _register(text, data) or extra_changed
        rows.append([_rbtn(text, "success")])
    if extra_changed:
        _persist_route_map("a")   # dynamic rows (the update installer) survive restarts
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
                                   input_field_placeholder=_placeholder("a"))
    except Exception:
        try:
            return ReplyKeyboardMarkup(rows, resize_keyboard=True)
        except Exception:
            return None


def _placeholder(scope: str) -> str:
    """v8.28.2 — the input hint names the OWNER's world, not always the admin's:
    a user typing on his phone sees «أوامر المستخدم…», a partner sees his own."""
    return {"a": "أوامر الإدارة…", "u": "أوامر المستخدم…", "p": "أوامر الشريك…"}.get(
        scope, "أوامر الإدارة…")


def user_reply_keyboard(auto_on: bool | None = None) -> ReplyKeyboardMarkup | None:
    """v8.28.0 — «الأزرار كلها سفلية» للمستخدم: the user's home menu rides the
    client keyboard — SAME labels, SAME colors as the inline user_menu (the
    auto-signals switch carries its honest state-aware label)."""
    if not _HAS_REPLY:
        return None
    rows = []
    if config.webapp_ready():
        try:
            rows.append([KeyboardButton("📱 فتح التطبيق التفاعلي (Mini App)",
                                        web_app=WebAppInfo(url=config.webapp_page_url("/")))])
        except Exception:
            pass
    rows.append([_rbtn("⚡ إشارة الآن", "success"), _rbtn("🔬 تحليل الآن", "primary")])
    rows.append([_rbtn("📡 الإشارات المباشرة", "primary"), _rbtn("🧪 التداول التجريبي", "success")])
    rows.append([_rbtn("📊 لوحة التحكم", "primary"), _rbtn("🌐 أسواقي وتخصيصي", "primary")])
    rows.append([_rbtn("💎 الباقات والاشتراك", "success"), _rbtn("🧾 مدفوعاتي", "primary")])
    rows.append([_rbtn("👤 ملفي وإحصائياتي", "primary"), _rbtn("🤝 دعوة صديق", "success")])
    auto_label = "🔕 إيقاف الإشارات التلقائية" if (auto_on is None or auto_on) \
        else "📡 تشغيل الإشارات التلقائية"
    rows.append([_rbtn(auto_label, "danger" if (auto_on is None or auto_on) else "success"),
                 _rbtn("🎧 الدعم والمساعدة", "primary")])
    try:
        return ReplyKeyboardMarkup(rows, is_persistent=True, resize_keyboard=True,
                                   input_field_placeholder=_placeholder("u"))
    except Exception:
        return ReplyKeyboardMarkup(rows, resize_keyboard=True)


# v8.28.0 — the USER panel's static keys are CONSTANTS of the bot (the twin
# of the admin SECTIONS manifest): they always route, even on a cold boot with
# an empty map — the keyboard shown before a restart can never go dead.
USER_PANEL_KEYS = (
    ("⚡ إشارة الآن", "u:signow"), ("🔬 تحليل الآن", "u:analytics"),
    ("📡 الإشارات المباشرة", "u:signals"), ("🧪 التداول التجريبي", "u:demo"),
    ("📊 لوحة التحكم", "u:dashboard"), ("🌐 أسواقي وتخصيصي", "u:preferences"),
    ("💎 الباقات والاشتراك", "u:plans"), ("🧾 مدفوعاتي", "u:payments"),
    ("👤 ملفي وإحصائياتي", "u:profile"), ("🤝 دعوة صديق", "u:referrals"),
    ("🔕 إيقاف الإشارات التلقائية", "u:autosig_toggle"),
    ("📡 تشغيل الإشارات التلقائية", "u:autosig_toggle"),
    ("🎧 الدعم والمساعدة", "u:support"),
)
USER_PANEL_DATA = {t: d for t, d in USER_PANEL_KEYS}


def sync_user_panel_keys(markup) -> None:
    """Mirror the user panel's static keys into the u: route map (memory only —
    routing itself never depends on them: USER_PANEL_DATA resolves statically,
    so a restart can never orphan the panel's own keys)."""
    for t, d in USER_PANEL_KEYS:
        _register(t, d)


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
    # v8.28.2 — the SIZE guard (user/partner scopes): a bottom keyboard taller
    # than the phone screen (13+ rows) buries the input field — such pages keep
    # their HONEST inline delivery. The ADMIN scope is exempt: the owner's dial
    # boards (the v8.16.0 risk board, 16 deliberate rows) are a design decree.
    _first_cb = next((getattr(b, "callback_data", "") for row in src_rows
                      for b in row if getattr(b, "callback_data", None)), "")
    if _scope_of(_first_cb) != "a" and len(src_rows) > 12:
        return None
    # copy_text is an INLINE-ONLY native feature (reply keyboards cannot carry
    # it): a page whose interaction depends on copy buttons keeps its inline
    # delivery — honesty beats uniformity.
    for row in src_rows:
        for b in row:
            if getattr(b, "copy_text", None) is not None:
                return None
    # v8.28.0 — the honest universal guard: a page whose labels repeat with
    # DIFFERENT routes (pagination «التالي/السابق», per-item aliases) cannot
    # ride a text keyboard — one label one route, or the keyboard lies. Such
    # pages keep their inline delivery.
    seen: dict[str, str] = {}
    for row in src_rows:
        for b in row:
            cb = getattr(b, "callback_data", None)
            if cb:
                if seen.get(b.text, cb) != cb:
                    return None
                seen[b.text] = cb
    changed = False
    for row in src_rows:
        r: list = []
        for b in row:
            cb = getattr(b, "callback_data", None)
            if cb:
                static = (SECTION_DATA.get(b.text) == cb
                          or USER_PANEL_DATA.get(b.text) == cb)
                if not static:
                    # static-manifest keys always route — registering them is
                    # pointless and a fresh map must never pay a write for them
                    # (the v8.15.0 latency budget rides on zero warm writes)
                    changed = _register(b.text, cb) or changed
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
    if changed:                     # warm re-render = zero DB statements
        _persist_route_map(_scope_of(next(iter(page_map.values()))))
    try:
        return ReplyKeyboardMarkup(rows, is_persistent=True, resize_keyboard=True,
                                   input_field_placeholder=_placeholder(_scope_of(next(iter(page_map.values())))))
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
    return any(t in m for m in _scope_maps.values())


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


def _resolve_route(uid: int, text: str) -> str | None:
    """Scope-aware label resolution: the admin tries his map first, everyone
    rides the user/partner maps; an a: route never dispatches for a non-admin
    (the text falls through to the normal flows instead)."""
    _load_route_map_sync()
    if uid == config.ADMIN_ID:
        d = SECTION_DATA.get(text)      # the static manifest ALWAYS routes —
        if d is not None:               # v8.27 parity, even on a cold boot
            return d
        for m in (_scope_maps["a"], _scope_maps["u"], _scope_maps["p"]):
            if text in m:
                return m[text]
        return None
    d = USER_PANEL_DATA.get(text)       # the user panel's own keys are static —
    if d is not None:                   # they route even with an empty map
        return d
    for m in (_scope_maps["u"], _scope_maps["p"]):
        if text in m:
            d = m[text]
            return None if d.startswith("a:") else d
    return None


async def handle_panel_text(update, context) -> bool:
    """v8.28.0 — the ALL-SCOPES panel router: every account (admin, user,
    partner) presses its bottom-keyboard labels as text; the label resolves
    to its callback_data and dispatches through dispatcher.buttons — the
    SAME pipeline as an inline press. Returns True when consumed.

    v8.28.1 — the Signal-Now fix: in the ALL-BOTTOM world the flow's OWN stage
    buttons («سكالبينج», «السوق», المطار الزمني…) arrive HERE as text presses.
    Wiping signow_draft on them sends pick_style back to stage 1 forever —
    the flow can never advance. The draft is cleared ONLY when the pressed
    label LEAVES the flow (any other panel key = abandon the guided session)."""
    msg = update.effective_message
    text = (msg.text or "").strip()
    if not text:
        return False
    uid = update.effective_user.id
    data = _resolve_route(uid, text)
    if data is None:
        return False
    act = data[2:].split(":", 1)[0] if len(data) > 2 else ""
    if not (act.startswith("signow") or act == "watchoff"):
        context.user_data.pop("signow_draft", None)   # leaving the flow = abandon
    await _route_through_buttons(data, msg, update.effective_user, context)
    return True


# v8.26-era name kept as an alias (older callers/tests).
handle_admin_section_text = handle_panel_text


# ---- v8.28.0 — the NATIVE app opener: Telegram's chat-scoped MENU BUTTON ----
_menu_button_state: dict[str, str] = {}


async def sync_menu_button(bot, uid: int, path: str = "/", label: str = "📱 فتح التطبيق") -> bool:
    """Set the chat-scoped Telegram MENU BUTTON to the LIVE MiniApp URL — the
    app opener that never goes stale: it follows every tunnel change and
    opens the app even when the bottom keyboard was built earlier (the
    stale-open/unavailable-app class of failures we control)."""
    if not config.webapp_ready():
        return False
    try:
        from telegram import MenuButtonWebApp, WebAppInfo
        url = config.webapp_page_url(path)
        if _menu_button_state.get(str(uid)) == url:
            return False
        await bot.set_chat_menu_button(
            chat_id=uid, menu_button=MenuButtonWebApp(text=label, web_app=WebAppInfo(url=url)))
        _menu_button_state[str(uid)] = url
        return True
    except Exception:
        return False


async def sync_admin_menu_button(bot) -> bool:
    """The admin chat's menu button opens the ADMIN app."""
    if not config.ADMIN_ID:
        return False
    return await sync_menu_button(bot, config.ADMIN_ID, "/admin", "👑 فتح لوحة الإدارة")


def reset_menu_button_state_for_tests() -> None:
    _menu_button_state.clear()
