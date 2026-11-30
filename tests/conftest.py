"""v8.17.27 — THE CI HERMETICITY LAW (repo-level).

The sandbox is fully blocked from the market sites, but GitHub Actions has
OPEN networking — the KEYLESS BiQuote feed answers LIVE there. Any test
that pins specific providers (by mocking Bybit/Binance/Yahoo/GoldAPI legs)
would silently flake between the two environments: green in the sandbox,
red on CI the moment the feed's first leg went live (the v8.17.26 and
v8.17.27 CI incidents — 4 + 8 tests each).

Law: BOTH BiQuote legs (quote + candles) are pinned DEAD for every test.
The dedicated BiQuote suites opt back in by module name (they drive the
feed through their own mocked _http_json with VERIFIED live payloads).
"""
import pytest
from unittest.mock import patch

_BIQUOTE_SUITE_SUFFIXES = (
    "test_v81726_biquote_primary_provider",
    "test_v81727_biquote_real_contract_and_arabic_shaping",
)


@pytest.fixture(autouse=True)
def _biquote_dead(request):
    mod = request.module.__name__ if request.module else ""
    if any(mod.endswith(s) for s in _BIQUOTE_SUITE_SUFFIXES):
        yield
        return
    with patch("fysb.engines.market_data.fetch_biquote_quote",
               side_effect=RuntimeError("biquote pinned dead for tests")), \
         patch("fysb.engines.market_data._fetch_biquote_candles",
               side_effect=RuntimeError("biquote pinned dead for tests")):
        yield
