"""تشخيص طباعة الصور العربية — v8.22.0 typo probe (قراءة-فقت على المضيف الإنتاجي).

الغرض: تحديد الطبقة الساقطة التي تُنتج عيّنة المالك في بانر التحديث
(«إصد||ا» + زر معكوس الحروف) دون تعديل أي شيء على المضيف:
  L1 = طبقة التشكيل ساقطة (مخارج _ar سلسلة خام → حروف منفصلة + اتجاه معكوس)
  L2 = التشكيل يعمل والخط المختار ينقصه أشكال العرض (U+FB50–U+FEFF)
الاستخدام (بنفس بايثون الذي يشغّل البوت):
  cd <مجلد البوت> && python3 tools/diagnose_ui_typography.py
أو اللصق المباشر: python3 - < tools/diagnose_ui_typography.py (يعمل بالوضعين).
المخرجات المطلوب إعادتها: كل ما يُطبع + /tmp/typo_repro.png.
"""
import importlib.util
import os
import subprocess
import sys

try:                                    # وضع الملف tools/… — الجذر هو الأب
    _ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
except NameError:                       # وضع اللصق المباشر (stdin)
    _ROOT = os.getcwd()
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

# بيئة تشخيصية محايدة — لا تلمس إعدادات المضيف ولا قاعدة البيانات
os.environ.setdefault("BOT_TOKEN", "000:diag-token")
os.environ.setdefault("ADMIN_ID", "1")
os.environ.setdefault("DB_PATH", "/tmp/typo_diag.db")

SEP = "=" * 14


def section(title: str) -> None:
    print(f"\n{SEP} {title} {SEP}")


missing = []          # يملؤه القسم 6، ويقرأه الحكم التلقائي
shaped_pairs = []     # (المدخل, مخرج _ar الفعلي)

section("1) البيئة")
print("python:", sys.version.split()[0], "|", sys.executable)
print("cwd:", os.getcwd())
try:
    g = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                       capture_output=True, text=True, timeout=5)
    print("git HEAD:", g.stdout.strip() or "(غير متاح)")
except Exception:
    print("git HEAD: (غير متاح)")

section("2) نسخة البوت الجارية")
from fysb import config                                    # noqa: E402
print("config.VERSION:", config.VERSION)

section("3) الخط الفعلي المختار + وجود المرشحين")
from fysb.ui.update_emblem import (                        # noqa: E402
    _load_font, _FONT_CANDIDATES_BOLD, _FONT_CANDIDATES_REG)
for kind in ("bold", "reg"):
    f = _load_font(30, kind)
    print(f"picked {kind}:", getattr(f, "path", "?"))
for p in dict.fromkeys(_FONT_CANDIDATES_BOLD + _FONT_CANDIDATES_REG):
    state = "موجود" if os.path.exists(p) else "مفقود"
    size = f" ({os.path.getsize(p)}B)" if os.path.exists(p) else ""
    print(f"  [{state}] {p}{size}")

section("4) طبقة التشكيل")
try:
    from fysb.ui.vendor import arabic_reshaper             # noqa: F401
    print("vendored arabic_reshaper: OK")
except Exception as e:
    print("vendored arabic_reshaper: FAIL ->", e)
try:
    from fysb.ui.vendor.bidi.algorithm import get_display  # noqa: F401
    print("vendored bidi: OK")
except Exception as e:
    print("vendored bidi: FAIL ->", e)
print("pip arabic_reshaper:",
      "موجود" if importlib.util.find_spec("arabic_reshaper") else "مفقود")
print("pip python-bidi:",
      "موجود" if importlib.util.find_spec("bidi") else "مفقود")

section("5) مخرجات _ar الفعلية على نصوص البطاقة")
import PIL                                                 # noqa: E402
from PIL import features                                   # noqa: E402
print("Pillow:", PIL.__version__, "| raqm:", features.check("raqm"))
from fysb.ui.update_emblem import _ar                      # noqa: E402
SAMPLES = ["لديك إصدار جديد", "النسخة الحالية",
           "الإصدار الجديد", "اضغط للتحديث الآن"]
for s in SAMPLES:
    o = _ar(s)
    shaped_pairs.append((s, o))
    print("  in :", s)
    print("  out:", repr(o))

section("6) أشكال العرض الناقصة في الخط المختار")
fb = _load_font(30, "bold")
try:
    shaped_all = "".join(o for _, o in shaped_pairs)
    chars = sorted({c for c in shaped_all if ord(c) > 0x7F})
    font_path = getattr(fb, "path", None)
    if not font_path:
        print("لا يوجد ملف خط حقيقي (load_default) — هذا بحد ذاته العطل")
    else:
        try:
            from fontTools.ttLib import TTFont
            cmap = TTFont(font_path).getBestCmap()
            missing = [hex(ord(c)) for c in chars if ord(c) not in cmap]
            print("طريقة fontTools cmap — الناقص:",
                  ", ".join(missing) or "لا شيء")
        except ImportError:
            def _sig(ch):
                m = fb.getmask(ch, mode="L")
                return (m.size, bytes(m))
            nd = _sig("\uFFFE")        # قناع .notdef المرجعي
            missing = [hex(ord(c)) for c in chars if _sig(c) == nd]
            print("طريقة PIL tofu — الناقص/الصامت:",
                  ", ".join(missing) or "لا شيء")
except Exception as e:
    print("فحص الأشكال فشل:", e, "— ثبّت fonttools للفحص الدقيق")

section("7) الحكم التلقائي")
def _has_presentation(o: str) -> bool:
    return any(0xFB50 <= ord(c) <= 0xFEFF for c in o)

if all(not _has_presentation(o) for _, o in shaped_pairs):
    print("⚠ L1: التشكيل ساقط — _ar يعيد السلسلة الخام")
    print("  (حروف منفصلة + اتجاه معكوس). راجع قسم 4: أي طبقة فشلت؟")
elif missing:
    print("⚠ L2: التشكيل يعمل والخط المختار ينقصه أشكال عرض:",
          ", ".join(missing))
else:
    print("التشكيل والخط سليمان على هذا المضيف — قارن بطاقة القسم 8 بالمعطوبة")

section("8) بطاقة إعادة الإنتاج")
try:
    from fysb.ui.update_emblem import render_update_emblem
    png = render_update_emblem(
        "8.21.0", "8.22.0",
        "v8.22.0 — القنوات فوق القاطع + إعفاء الإدارة + سياسة إشارات لكل قناة")
    with open("/tmp/typo_repro.png", "wb") as fh:
        fh.write(png)
    print("محفوظة: /tmp/typo_repro.png — أرسلها مع المخرجات كاملة")
except Exception as e:
    print("render فشل:", e)

print("\nنهاية التشخيص — انسخ كل المخرجات + أرسل /tmp/typo_repro.png")
