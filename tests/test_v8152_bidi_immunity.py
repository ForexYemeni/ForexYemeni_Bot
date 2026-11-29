"""v8.15.2 — التايبوغرافيا لا تُسقط البوت.

الحادثة الحقيقية: `python-bidi==0.6.6` حزمة Rust/maturin. على مضيف Python 3.14
بلا Rust، يسقط pip بـ metadata-generation-failed ⇒ exit 1 ⇒ `exec python3`
لم يُنفَّذ ⇒ **البوت لم يقلع أصلاً**. مكتبة تجميل خطوط أوقفت المنصة كلها.

هذه الاختبارات تحمي الحصانة: اللوحات ترسم بعربية سليمة **ولو غابت المكتبة**.
"""
import builtins
import subprocess
import sys
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _block(monkeypatch, module_name: str):
    """اجعل استيراد `module_name` يفشل كما لو كانت المكتبة غير مثبتة."""
    real_import = builtins.__import__

    def fake_import(name, *a, **kw):
        if name == module_name or name.startswith(module_name + "."):
            raise ModuleNotFoundError(f"No module named '{module_name}'")
        return real_import(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", fake_import)


def test_bidi_fallback_reverses_rtl_runs_and_keeps_numbers():
    from fysb.ui.charts import _bidi_fallback

    out = _bidi_fallback("التقرير 78.3%")
    assert out, "fallback must never return empty"
    # الأرقام والسوالب تبقى بترتيبها المنطقي
    assert "78.3%" in out
    # العربية تُقلب (أي أنها لم تبقَ بترتيبها المنطقي)
    assert out != "التقرير 78.3%"


def test_bidi_fallback_handles_empty_and_latin():
    from fysb.ui.charts import _bidi_fallback

    assert _bidi_fallback("") == ""
    assert _bidi_fallback("Profit +65.18R") == "Profit +65.18R"


def test_ar_survives_missing_bidi(monkeypatch):
    """السقوط الآمن: لا bidi ⇒ النص العربي يخرج معكوساً ترتيبياً لا فارغاً."""
    _block(monkeypatch, "bidi")
    from fysb.ui.charts import _ar

    out = _ar("التقرير الملكي")
    assert out and out.strip(), "Arabic board text must survive a missing bidi"


def test_ar_survives_missing_reshaper(monkeypatch):
    _block(monkeypatch, "arabic_reshaper")
    from fysb.ui.charts import _ar

    assert _ar("التقرير الملكي") == "التقرير الملكي"


def test_ar_survives_both_missing(monkeypatch):
    _block(monkeypatch, "bidi")
    _block(monkeypatch, "arabic_reshaper")
    from fysb.ui.charts import _ar

    assert _ar("نص") == "نص"


def test_no_fysb_module_hard_requires_bidi():
    """لا وحدة في البوت تستورد bidi على مستوى الوحدة (فتسقط الإقلاع)."""
    offenders = []
    for p in (ROOT / "fysb").rglob("*.py"):
        src = p.read_text(encoding="utf-8", errors="ignore")
        for i, line in enumerate(src.splitlines(), 1):
            # إزاحة بصرية: استيراد داخل دالة (محَمي) مسموح؛ على مستوى الوحدة ممنوع
            if line[:1] in (" ", "\t"):
                continue
            s = line.strip()
            if s.startswith("from bidi") or s.startswith("import bidi"):
                offenders.append(f"{p}:{i}: {s}")
    assert not offenders, "bidi imported at module scope (would crash boot): " + "; ".join(offenders)


def test_requirements_pins_pure_python_bidi():
    """لا أحد يُعيد python-bidi 0.6.x (بناء Rust) إلى requirements."""
    req = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    for line in req.splitlines():
        t = line.strip()
        if t.startswith("python-bidi"):
            assert "0.6." not in t, (
                "python-bidi 0.6.x is a Rust/maturin build — it kills pip (and "
                "therefore the whole bot) on hosts without Rust: " + t
            )
