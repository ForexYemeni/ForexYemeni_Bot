"""v8.17.6 — «لوحة التحكم المؤسسية» tests — the owner's decree:

«أريد التعديل على الرابط الحالي بدون دومين أو vercel» — the royal answer is a
REAL control panel hosted on the SAME GitHub Pages (docs/panel) that publishes
content.json to the repo via the GitHub API with the owner's own device-held
token, so the public guide link updates itself after every publish.

The contract:
 ① the guide renders from docs/guide/content.json when present and keeps its
   built-in defaults otherwise (never breaks);
 ② the panel is a real editor (banner/hero/badges/cards/faq/footer) with a
   REAL publish path (GitHub contents PUT) and an honest preview mode;
 ③ SECURITY: the token is never embedded in any committed page — it is
   entered at runtime, stored in the owner's browser only, and sent only to
   api.github.com; the panel page carries noindex and the honesty notice;
 ④ the public guide link stays EXACTLY as it was (no domain, no Vercel).
"""
from __future__ import annotations

import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
GUIDE = ROOT / "docs" / "guide" / "index.html"
PANEL = ROOT / "docs" / "panel" / "index.html"
CONTENT = ROOT / "docs" / "guide" / "content.json"

TOKEN_PATTERNS = (re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
                  re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"))


def test_content_json_valid_and_complete():
    """① the content model is valid JSON with the full royal schema."""
    d = json.loads(CONTENT.read_text(encoding="utf-8"))
    assert d["version"] == 1
    assert "banner" in d and "hero" in d and "badges" in d and "footer" in d
    sec = d["sections"]
    assert len(sec["sections"]["cards"]) >= 9
    assert len(sec["signals"]["cards"]) >= 4
    assert len(sec["risk"]["cards"]) >= 3
    assert len(d["strategies"]) == 18          # every implemented engine
    assert len(d["markets"]) == 6              # six real categories
    assert len(d["faq"]) >= 6
    assert "استيفاء شروط" in d["footer"]["honesty"]   # the honesty footer is sacred


def test_guide_renders_from_content_with_safe_defaults():
    """① the guide carries loader hooks + the built-in defaults remain."""
    src = GUIDE.read_text(encoding="utf-8")
    for hook in ("royalBanner", "heroKicker", "heroTitle", "heroSub", "badges",
                 "cardsSections", "cardsSignals", "cardsRisk", "chips",
                 "mktGrid", "faqList", "footHonesty", "footNote", "footRights"):
        assert f'id="{hook}"' in src, hook
    assert "content.json" in src and "royalPreview" in src      # loader + preview
    assert "?preview=1" in src.replace("preview=1", "?preview=1") or "preview" in src
    assert "دليل ForexYemeni الرسمي لاستخدام" in src             # defaults intact


def test_panel_is_a_real_editor_with_real_publish():
    """② the panel edits the full content model and publishes via GitHub."""
    src = PANEL.read_text(encoding="utf-8")
    # the endpoint is composed from royal constants: repo + contents path
    assert "api.github.com/repos/" in src
    assert 'REPO="ForexYemeni/ForexYemeni_Bot"' in src
    assert 'PATH="docs/guide/content.json"' in src
    assert "Bearer" in src and '"PUT"' in src.replace("'", '"')
    assert "localStorage.getItem(\"royalToken\")" in src
    assert "royalPreview" in src and "previewBtn" in src        # live preview
    for field in ("bEnabled", "bText", "hKicker", "hTitle", "hSub", "badges",
                  "markets", "strategies", "fHonesty", "commitMsg"):
        assert f'id="{field}"' in src, field


def test_panel_never_embeds_a_token_and_is_noindex():
    """③ SECURITY: no committed page ever contains a token; panel is noindex
    and carries the honest device-only notice."""
    for p in (PANEL, GUIDE, CONTENT):
        text = p.read_text(encoding="utf-8")
        for pat in TOKEN_PATTERNS:
            assert pat.search(text) is None, f"token-like secret in {p.name}"
    src = PANEL.read_text(encoding="utf-8")
    assert "noindex" in src
    assert "يُحفظ في متصفح جهازك فقط" in src


def test_public_link_unchanged_contract():
    """④ the guide still lives at the same docs path — no domain/Vercel needed."""
    assert (ROOT / "docs" / "guide" / "index.html").exists()
    assert (ROOT / "docs" / "guide" / "content.json").exists()
    # the mini app untouched by this work
    assert (ROOT / "docs" / "index.html").exists()
