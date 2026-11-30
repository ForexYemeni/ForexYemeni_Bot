"""Vendored third-party packages — bundled so chart typography NEVER depends
on host pip state.

- arabic_reshaper 3.0.0 (MIT) — Arabic contextual letter shaping.
- python-bidi 0.4.2 (MIT, pure-Python) — visual bidi reordering.
- six 1.17.0 (MIT) — required by python-bidi.

Licenses: LICENSE.arabic_reshaper / LICENSE.python_bidi. Vendored in
v8.17.8 after the owner reported REVERSED/unreadable Arabic inside the
backtest & watched-paper PNGs: on hosts where the pip packages are absent,
the previous fallback returned the raw logical-order string and Pillow drew
it left-to-right — mirrored Arabic. Bundled = identical rendering everywhere.
"""
