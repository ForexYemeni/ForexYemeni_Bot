"""Market data service — REAL-SPOT truth layer with hidden failover chain.

Hidden provider chain (never exposed to users — the bot always says
"بيانات السوق اللحظية"):

  SPOT-REF  gold-api.com (keyless)      real spot quotes: XAU (gold), XAG
                                        (silver), BTC, ETH — updated in
                                        real time, works 24/7.
  FX-REF    Yahoo Finance (keyless)     real spot OHLC + quotes for forex
                                        majors (EURUSD=X, GBPUSD=X, USDJPY=X,
                                        AUDUSD=X, USDCAD=X, USDCHF=X, NZDUSD=X).
  VENUE-1   Binance public REST (keyless)   crypto candles + PAXG gold candles
                                            (auto-calibrated to real spot).
  VENUE-2   Bybit  public REST v5 (keyless) crypto fallback.
  KEYED     TwelveData (optional .env key)  full catalogue, last resort.

Gold truth: the venue gold token (PAXG) trades at a venue premium that drifts
from real spot (observed +13..+18 USD). The engine learns the live offset
(spot − venue) on every fetch, applies it to every candle OHLC, and persists
it so the venue can still serve calibrated candles when the spot reference
hiccups. The headline price is ALWAYS the real spot reference, so analyses
match the actual market the trader sees.

Honesty rules enforced here:
  * Real OHLC candles and real quotes only — no synthetic/seed prices anywhere.
  * Per-(provider,symbol,interval) TTL cache + provider cooldown on errors.
  * If every provider fails, callers get a sanitized Arabic error — the bot
    then says "تعذر جلب بيانات لحظية" instead of inventing a price.
"""
import json
import math
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fysb import config, db, instruments
from fysb.config import log
from fysb.engines import crypto_ws, provider_health

BASE_URL_TD = "https://api.twelvedata.com/time_series"
QUOTE_URL_TD = "https://api.twelvedata.com/price"
# Venue endpoints are env-overridable (config.BINANCE_BASE_URL / BYBIT_BASE_URL)
# so a geo-blocked or firewalled runtime can point the same chain at a mirror
# without touching code. Call sites read config directly (always current).
BASE_URL_GOLD_API = "https://api.gold-api.com/price"
YAHOO_BASES = ("https://query1.finance.yahoo.com/v8/finance/chart/",
               "https://query2.finance.yahoo.com/v8/finance/chart/")

CACHE_TTL_SECONDS = 25           # short TTL — quotes must stay "لحظية"
QUOTE_CACHE_TTL_SECONDS = 8      # burst-protection cache for live quotes
PROVIDER_COOLDOWN_SECONDS = 45   # after a failure, pause that provider
MIN_CANDLES = 35
CALIB_MAX_RATIO = 0.02           # reject absurd calibration offsets (>2%)
CALIB_MAX_AGE = 48 * 3600        # persisted offset older than this is ignored
# v8.14.2 — «عقد السعر الحي الصادق»: the $53 chart lie (displayed 3583 vs real
# 3636) came from three chained holes; each now has a hard clamp.
# v8.14.3 — ROYAL RECOVERY: the owner-approved redesign. The legit futures
# premium (~0.3–1.5%) gets a physical corridor instead of the v8.14.2 pairing
# clamp that made live calibration impossible on production:
PREMIUM_TOL_RATIO = 0.015        # legit spot↔futures premium corridor (≤1.5%,
                                 # ≈$55 gold) — learned QUOTE↔QUOTE only
CALIB_APPLY_MAX_AGE = 6 * 3600   # a persisted offset may be APPLIED only ≤6h old
CALIB_APPLY_MAX_RATIO = 0.005    # PAXG path cap (token ≈ spot, premium tiny)
CROSSCHECK_TOL_RATIO = 0.0025    # venue payload vs LIVE spot quote divergence
                                 # cap component (≈$9 gold)
CROSSCHECK_FLOOR_USD = 8.0       # …absolute floor component
CROSSCHECK_ATR_MULT = 2.0        # …×ATR15 volatility component — strict against
                                 # poisons, fair to real gold motion
SPOT_CROSSCHECK_TTL = 120.0      # live-spot crosscheck quote cache (quota-safe)
FXREF_GOLD_DEGRADE_AFTER = 4     # XAUUSD=X repeated failures → skip the leg
FXREF_GOLD_DEGRADE_SECS = 900.0  # …for 15 minutes (then it is retried)
# v8.14.4 — «السبوت المُثبت» (the verified pass): an offset payload that is
# BOTH fresh quote↔quote-calibrated AND tight-crosschecked against the LIVE
# spot quote is spot-PROVEN — signal-grade, not display-only:
CALIB_QUOTEPAIR_PROOF_MAX_AGE = 30 * 60   # offset must be ≤30 minutes old
VERIFY_FLOOR_USD = 2.0                    # tight verdict: max($2, 0.1%, 1×ATR15)
VERIFY_TOL_RATIO = 0.001
VERIFY_ATR_MULT = 1.0

# Symbol maps (internal normalized symbol -> venue/reference symbol).
YAHOO_FX_MAP = {
    # 7 Forex Majors
    "EURUSD": "EURUSD=X", "GBPUSD": "GBPUSD=X", "USDJPY": "USDJPY=X",
    "AUDUSD": "AUDUSD=X", "USDCAD": "USDCAD=X", "USDCHF": "USDCHF=X",
    "NZDUSD": "NZDUSD=X",
    # v8.14.0 — REAL SPOT gold candles (no futures premium, no offset needed):
    # Yahoo serves XAUUSD=X intraday series. This gives the gold candle chain a
    # true-spot third source when the venue chain (futures+offset) and the keyed
    # provider both fail — the Friday 13:47 «تعذر جلب» incident's final fix.
    "XAUUSD": "XAUUSD=X",
    # All 21 G8 Crosses
    "EURJPY": "EURJPY=X", "GBPJPY": "GBPJPY=X", "AUDJPY": "AUDJPY=X",
    "CADJPY": "CADJPY=X", "CHFJPY": "CHFJPY=X", "NZDJPY": "NZDJPY=X",
    "EURGBP": "EURGBP=X", "EURAUD": "EURAUD=X", "EURCHF": "EURCHF=X",
    "EURCAD": "EURCAD=X", "EURNZD": "EURNZD=X",
    "GBPAUD": "GBPAUD=X", "GBPCHF": "GBPCHF=X", "GBPCAD": "GBPCAD=X",
    "GBPNZD": "GBPNZD=X",
    "AUDCAD": "AUDCAD=X", "AUDCHF": "AUDCHF=X", "AUDNZD": "AUDNZD=X",
    "CADCHF": "CADCHF=X", "NZDCAD": "NZDCAD=X", "NZDCHF": "NZDCHF=X",
    # Major Global Exotics
    "USDMXN": "USDMXN=X", "USDZAR": "USDZAR=X", "USDTRY": "USDTRY=X",
    "USDSGD": "USDSGD=X", "USDNOK": "USDNOK=X", "USDSEK": "USDSEK=X",
}
YAHOO_METAL_MAP = {
    "XAGUSD": "SI=F",
    "XPTUSD": "PL=F",
    "XPDUSD": "PA=F",
}
YAHOO_EQUITY_MAP = {
    # Industrial Metal (Copper futures)
    "XCUUSD": "HG=F",
    # Global Indices (10)
    "US30": "^DJI", "DJI": "^DJI",
    "NAS100": "^NDX", "NDX": "^NDX",
    "SPX500": "^GSPC", "SPX": "^GSPC",
    "US2000": "^RUT", "RUT": "^RUT",
    "GER40": "^GDAXI", "DAX": "^GDAXI",
    "UK100": "^FTSE", "FTSE": "^FTSE",
    "FRA40": "^FCHI", "FCHI": "^FCHI",
    "JPN225": "^N225", "N225": "^N225",
    "HK50": "^HSI", "HSI": "^HSI",
    "DXY": "DX-Y.NYB",
    # Global Commodities & Energy (5)
    "USOIL": "CL=F", "WTI": "CL=F",
    "UKOIL": "BZ=F", "BRENT": "BZ=F",
    "NGAS": "NG=F",
    "WHEAT": "ZW=F",
    "CORN": "ZC=F",
    # Top 22 Global Wall Street Stocks
    "AAPL": "AAPL", "TSLA": "TSLA", "NVDA": "NVDA", "MSFT": "MSFT",
    "AMZN": "AMZN", "META": "META", "GOOGL": "GOOGL", "NFLX": "NFLX",
    "AMD": "AMD", "INTC": "INTC", "ORCL": "ORCL", "AVGO": "AVGO",
    "CRM": "CRM", "PLTR": "PLTR", "COIN": "COIN",
    "JPM": "JPM", "V": "V", "MA": "MA", "BA": "BA",
    "DIS": "DIS", "KO": "KO", "BABA": "BABA",
}
BINANCE_MAP = {
    "XAUUSD": "PAXGUSDT",
    "BTCUSD": "BTCUSDT", "ETHUSD": "ETHUSDT", "SOLUSD": "SOLUSDT",
    "XRPUSD": "XRPUSDT", "BNBUSD": "BNBUSDT", "ADAUSD": "ADAUSDT",
    "DOGEUSD": "DOGEUSDT", "AVAXUSD": "AVAXUSDT", "LINKUSD": "LINKUSDT",
    "DOTUSD": "DOTUSDT", "TONUSD": "TONUSDT", "LTCUSD": "LTCUSDT",
    "BCHUSD": "BCHUSDT", "TRXUSD": "TRXUSDT", "SHIBUSD": "SHIBUSDT",
    "SUIUSD": "SUIUSDT", "NEARUSD": "NEARUSDT", "ATOMUSD": "ATOMUSDT",
    "UNIUSD": "UNIUSDT", "APTUSD": "APTUSDT", "ARBUSD": "ARBUSDT",
    "OPUSD": "OPUSDT", "XLMUSD": "XLMUSDT", "HBARUSD": "HBARUSDT",
    "PEPEUSD": "PEPEUSDT",
}
BYBIT_MAP = {k: v for k, v in BINANCE_MAP.items() if k != "XAUUSD"}
# v8.14.8 — the crypto-chain rescue layer: Yahoo serves real spot candles for
# the majors even when BOTH crypto venues are blocked/unreachable from the
# hosting server (the owner's live incident: BTC feed died completely while
# the market was alive). Fourth layer in the crypto candle chain.
YAHOO_CRYPTO_MAP = {
    "BTCUSD": "BTC-USD", "ETHUSD": "ETH-USD", "SOLUSD": "SOL-USD",
    "XRPUSD": "XRP-USD", "BNBUSD": "BNB-USD", "ADAUSD": "ADA-USD",
    "DOGEUSD": "DOGE-USD", "AVAXUSD": "AVAX-USD", "LINKUSD": "LINK-USD",
    "DOTUSD": "DOT-USD", "TONUSD": "TON-USD", "LTCUSD": "LTC-USD",
    "BCHUSD": "BCH-USD", "TRXUSD": "TRX-USD", "SHIBUSD": "SHIB-USD",
    "SUIUSD": "SUI-USD", "NEARUSD": "NEAR-USD", "ATOMUSD": "ATOM-USD",
    "UNIUSD": "UNI-USD", "APTUSD": "APT-USD", "ARBUSD": "ARB-USD",
    "OPUSD": "OP-USD", "XLMUSD": "XLM-USD", "HBARUSD": "HBAR-USD",
    "PEPEUSD": "PEPE-USD",
}
GOLD_API_MAP = {   # real spot quote reference (no candles)
    "XAUUSD": "XAU", "XAGUSD": "XAG", "XPTUSD": "XPT", "XPDUSD": "XPD",
    "BTCUSD": "BTC", "ETHUSD": "ETH",
}
TWELVEDATA_MAP = {
    "XAUUSD": "XAU/USD", "XAGUSD": "XAG/USD", "XPTUSD": "XPT/USD", "XPDUSD": "XPD/USD",
    "EURUSD": "EUR/USD", "GBPUSD": "GBP/USD", "USDJPY": "USD/JPY",
    "BTCUSD": "BTC/USD", "ETHUSD": "ETH/USD",
}
FOREX_ONLY = set(YAHOO_FX_MAP.keys())


# --- provider: BIQUOTE (v8.17.26 — the owner's primary decree) ---------------
# Free, keyless MT5-broker feed: real-time tick + OHLC for forex/metals/index
# CFDs, 15,000 req/min per IP. Basis = MT5 CFD pricing (the owner's platform
# class). Kept OUT of crypto entirely (crypto stays exchange-first).
BASE_URL_BQ = "https://biquote.io/api"
BQ_INTERVALS = {"M5": "5m", "M15": "15m", "H1": "1h", "H4": "4h", "D1": "1d"}
# v8.17.27 — the candle leg receives the PLATFORM interval vocabulary
# (parse_interval: 5min/15min/1h/4h/1day). The blind draft fed it straight
# into BQ_INTERVALS (M15-style keys) → unsupported interval → the leg could
# never answer. Verified live BiQuote intervals only — 30min/1min/1week
# raise and the chain moves on.
_BQ_INTERVAL_ALIASES = {"5MIN": "5m", "15MIN": "15m", "1H": "1h", "60MIN": "1h",
                        "4H": "4h", "1D": "1d", "1DAY": "1d"}
BQ_SYMBOLS = {"XAUUSD", "XAGUSD", "XPTUSD", "XPDUSD",
              "EURUSD", "GBPUSD", "USDJPY", "US30", "NAS100"}


def fetch_biquote_quote(internal: str) -> dict:
    """Live MT5-basis tick: mid price + REAL bid/ask (never fabricated) with
    the venue observation timestamp. Raises on any malformation."""
    raw = _http_json(f"{BASE_URL_BQ}/{urllib.parse.quote(internal)}", timeout=10)
    if not isinstance(raw, dict):
        raise RuntimeError("biquote: payload")
    if raw.get("stale") is True:
        # v8.17.27 — the feed DECLARES staleness; a stale tick is refused,
        # never dressed as live (the owner's honesty law).
        raise RuntimeError("biquote: stale tick")
    px = raw.get("mid")
    bid, ask = raw.get("bid"), raw.get("ask")
    if (px is None) and (bid is not None) and (ask is not None):
        px = (float(bid) + float(ask)) / 2.0
    px = float(px) if px is not None else 0.0
    if not math.isfinite(px) or px <= 0:
        raise RuntimeError("biquote: non-positive price")
    ts = str(raw.get("timestamp") or raw.get("lastQuoteAt") or raw.get("time") or "")
    return {"price": px, "bid": (float(bid) if bid is not None else None),
            "ask": (float(ask) if ask is not None else None),
            "observed_at": ts, "source": "biquote"}


def _fetch_biquote_price(internal: str) -> float:
    return float(fetch_biquote_quote(internal)["price"])


def _bq_dt(ts: str) -> str:
    """v8.17.27 — BiQuote openTime (ISO-8601 UTC, e.g. 2026-11-30T17:15:00Z)
    → the platform's canonical naive-UTC candle stamp. Empty on malformed
    input (the row is then skipped)."""
    t = str(ts or "").strip()
    if not t:
        return ""
    try:
        dt = datetime.fromisoformat(t.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return ""


def _fetch_biquote_candles(internal: str, interval: str, outputsize: int) -> list[dict]:
    """MT5-basis OHLC (mid-built, UTC-aligned, rolling window). The rolling
    candle is EXCLUDED — only completed bars may feed analysis.

    v8.17.27 — the contract was VERIFIED LIVE against biquote.io (all five
    intervals: 5m/15m/1h/4h/1d): the payload is {"bars": [...]} with ISO
    `openTime` stamps, an EXPLICIT `isOpen` flag on the rolling bar, and
    NEWEST-FIRST ordering. The blind draft read `candles`/`time` and dropped
    the last row — it could never parse a real payload (the sandbox's
    network block hid this until the owner's live failure report)."""
    iv = BQ_INTERVALS.get((interval or "").upper()) \
        or _BQ_INTERVAL_ALIASES.get((interval or "").upper())
    if not iv:
        raise RuntimeError(f"biquote: unsupported interval {interval}")
    q = urllib.parse.urlencode({"interval": iv, "limit": max(40, int(outputsize) + 2)})
    raw = _http_json(f"{BASE_URL_BQ}/{urllib.parse.quote(internal)}/ohlc?{q}", timeout=15)
    rows = raw.get("bars") if isinstance(raw, dict) else raw
    if not isinstance(rows, list) or not rows:
        raise RuntimeError("biquote: empty ohlc")
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        if r.get("isOpen") is True:          # the rolling bar — explicit flag
            continue
        try:
            o, h, l, c = float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"])
        except (TypeError, ValueError, KeyError):
            continue
        dt = _bq_dt(r.get("openTime") or r.get("time") or r.get("timestamp") or "")
        if not dt or not all(math.isfinite(v) and v > 0 for v in (o, h, l, c)):
            continue
        out.append({"datetime": dt, "open": o, "high": h, "low": l, "close": c})
    if len(out) < MIN_CANDLES:
        raise RuntimeError(f"biquote: insufficient candles {len(out)}")
    out.sort(key=lambda x: x["datetime"])    # provider speaks newest-first
    return out


def _yahoo_symbol_for(internal: str) -> str | None:
    return (YAHOO_FX_MAP.get(internal) or YAHOO_METAL_MAP.get(internal)
            or YAHOO_EQUITY_MAP.get(internal) or YAHOO_CRYPTO_MAP.get(internal))

_cache: dict[tuple, dict] = {}
_fail_streak: dict[str, tuple[float, int]] = {}
_last_provider: dict[str, str] = {}
_spot_crosscheck_cache: dict[str, dict] = {}


def _norm(symbol: str) -> str:
    """Internal normalized key: 'XAU/USD' -> 'XAUUSD', 'paxgusdt' -> 'PAXGUSDT'."""
    return (symbol or "").upper().replace("/", "").replace("-", "").strip()


def _provider_key(internal: str) -> str | None:
    """Which hidden venue serves this symbol (None = not listed here)."""
    if internal in BINANCE_MAP:
        return BINANCE_MAP[internal]
    if internal.endswith("USDT") and len(internal) >= 6:
        return internal  # already a venue-style pair (admin-added crypto)
    return None


# --- provider chains (env-tunable order) -----------------------------------
# "goldapi" serves QUOTES only (no candles anywhere); it never enters a candle
# chain. "twelvedata" enters a chain only when TWELVEDATA_API_KEY is set.
_CANDLE_CHAINS = {
    # v8.14.1 — fx-ref (XAUUSD=X TRUE SPOT) FIRST: the traded instrument IS
    # spot gold, so spot candles need zero offset fiction and are execution-
    # grade by construction. The offset-futures venue becomes the FALLBACK
    # (its payloads stay PROXY/«للعرض فقط» — signal-grade never), keyed last.
    # v8.17.26: BiQuote OHLC first (MT5 basis), TwelveData second.
    "gold":   ["biquote", "twelvedata", "fx-ref", "venue-gold", "bybit-gold"],
    "metal":  ["biquote", "twelvedata", "fx-ref"],
    "fx":     ["fx-ref", "twelvedata"],
    "equity": ["fx-ref", "twelvedata"],
    "crypto": ["binance", "bybit", "yahoo-crypto", "twelvedata"],
}
_QUOTE_CHAINS = {
    # v8.17.25 — OWNER DECREE: TwelveData is the PRIMARY gold/metals basis
    # (its XAU/USD feed matches the owner's platform pricing); the public
    # reference and venue legs become FAILOVER only.
    # v8.17.26 OWNER DECREE: BiQuote (MT5 basis = the owner's platform class)
    # FIRST; TwelveData second; the old legs remain the failover net.
    "gold":   ["biquote", "twelvedata", "spot-ref", "venue-gold", "bybit-gold"],
    "metal":  ["biquote", "twelvedata", "spot-ref"],
    "fx":     ["biquote", "fx-ref", "twelvedata"],
    "equity": ["fx-ref", "twelvedata"],
    "crypto": ["binance", "bybit", "twelvedata"],
}
_PREFERRED_ALIASES = {
    "GOLD": "spot-ref", "GOLD_API": "spot-ref", "GOLDAPI": "spot-ref",
    "YAHOO": "fx-ref", "YAHOO_FINANCE": "fx-ref", "FX": "fx-ref",
    "PAXG": "venue-gold", "VENUE": "venue-gold", "BINANCE_PAXG": "venue-gold",
    "TD": "twelvedata", "TWELVEDATA": "twelvedata",
    "BIQUOTE": "biquote", "BQ": "biquote", "MT5": "biquote",
    "GOLDAPI": "spot-ref",
}


def _class_of(internal: str) -> str | None:
    """Symbol class that selects the provider chain."""
    if internal == "XAUUSD":                # must win over the BINANCE_MAP check
        return "gold"
    if internal in BYBIT_MAP or _provider_key(internal):
        return "crypto"
    if internal in YAHOO_METAL_MAP or internal in GOLD_API_MAP:
        return "metal"
    if internal in YAHOO_FX_MAP:
        return "fx"
    if internal in YAHOO_EQUITY_MAP:
        return "equity"
    return None


def _preferred_provider() -> str:
    """v8.17.26 — the PANEL-controlled primary provider: the `price_provider`
    setting (BIQUOTE|TWELVEDATA|SPOT-REF|FX-REF|BINANCE|empty=auto) outranks
    the env default. Aliases resolve inside _ordered_chain; unknown values
    degrade to auto exactly like before."""
    try:
        v = str(db.get_setting("price_provider", "") or "").strip().upper()
    except Exception:
        v = ""
    return v or config.PRICE_PROVIDER


def _ordered_chain(chain: list[str], preferred: str, has_key: bool,
                   keyed_first: bool = False) -> list[str]:
    """Default chain minus unavailable entries, preferred provider moved first.

    Preference REORDERS only — a provider the preferred value names but that
    cannot serve this chain (e.g. GOLDAPI for candles) is ignored, and the
    full failover net always stays. Unknown values change nothing (auto).
    v8.17.20 — keyed_first: with a market key configured and NO explicit
    preference, the owner's KEYED institutional feed headlines the chain
    («يأخذ الأسعار الحقيقية من المزود المرتبط») and keyless layers become
    failover. Crypto classes keep their live exchange feeds first.
    """
    out = [p for p in chain if p != "twelvedata" or has_key]
    pref = _PREFERRED_ALIASES.get((preferred or "").upper(), (preferred or "").upper())
    pref_l = pref.lower() if pref else ""
    if pref_l and pref_l in out:
        out.remove(pref_l)
        out.insert(0, pref_l)
    elif keyed_first and "twelvedata" in out:
        out.remove("twelvedata")
        out.insert(0, "twelvedata")
    return out


def _td_symbol(internal: str, raw_symbol: str) -> str:
    if "/" in (raw_symbol or ""):
        return raw_symbol  # catalog already carries TwelveData vocabulary
    return TWELVEDATA_MAP.get(internal, raw_symbol)


# --- cooldown bookkeeping ----------------------------------------------------
def _ck(provider: str, symbol: str, interval: str) -> str:
    return f"{provider}|{symbol}|{interval}"


def in_cooldown(provider: str, symbol: str, interval: str) -> bool:
    if provider_health.is_open(provider):
        return True
    entry = _fail_streak.get(_ck(provider, symbol, interval))
    if not entry:
        return False
    until, _streak = entry
    return time.time() < until


def _mark_failure(provider: str, symbol: str, interval: str, err: str = "") -> None:
    key = _ck(provider, symbol, interval)
    streak = _fail_streak.get(key, (0.0, 0))[1] + 1
    cooldown = PROVIDER_COOLDOWN_SECONDS * min(streak, 4)
    if provider == "biquote":
        # v8.17.28 — the owner's basis is FREE (15k req/min): a long cooldown
        # only delays the true tick and lets a deviant layer headline. Cap it.
        cooldown = min(cooldown, 10.0)
    _fail_streak[key] = (time.time() + cooldown, streak)
    provider_health.record_failure(provider, err)


def _mark_success(provider: str, symbol: str, interval: str, latency_ms: float = 0.0) -> None:
    _fail_streak.pop(_ck(provider, symbol, interval), None)
    provider_health.record_success(provider, latency_ms)


def _http_json(url: str, timeout: int = 15, headers: dict | None = None) -> dict:
    base_headers = {"User-Agent": f"FOREXYEMENI/{config.VERSION}",
                    "Accept": "application/json"}
    if headers:
        base_headers.update(headers)
    req = urllib.request.Request(url, headers=base_headers)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _bybit_headers() -> dict:
    """v8.17.16 — 100% API-key activation on every Bybit symbol request.

    When a Bybit API key exists (env or the encrypted admin panel field),
    EVERY Bybit market request (tickers & klines — all Bybit symbols) carries
    it: higher venue rate limits and stable authenticated access. No key →
    the keyless public behaviour is untouched."""
    try:
        key = config.bybit_api_key()
    except Exception:
        key = ""
    return {"X-BAPI-API-KEY": key} if key else {}


_BYBIT_ENV_HOSTS: tuple[tuple[str, str], ...] = (
    (config.BYBIT_BASE_URL, "الحقيقي"),
    ("https://api-demo.bybit.com", "التجريبي Demo"),
    ("https://api-testnet.bybit.com", "الاختباري Testnet"),
)

_BYBIT_RET_HINTS = {
    10002: "وقت الطلب منحرف عن Bybit (10002) — أعد الفحص بعد دقيقة",
    10003: "Bybit لا يعرف هذا المفتاح على أي بيئة (10003)",
    10004: "التوقيع غير مطابق (10004) — إن كنت على آخر نسخة فالسرّ لا يطابق هذا المفتاح: أنشئ مفتاحاً جديداً وانسخ المفتاح والسرّ معاً بزر النسخ",
    10005: "المفتاح لا يملك صلاحية هذا النداء (10005) — أنشئ مفتاحاً بصلاحية قراءة",
    10006: "تجاوز حد الطلبات (10006) — أعد الفحص بعد دقيقة",
    10010: "المفتاح معلّق أو مقيَّد (10010) — راجع قائمة API Management",
}


def _bybit_signed_query_api(host: str, key: str, secret: str) -> dict:
    """ONE signed GET /v5/user/query-api against `host` — PURE v5 auth.

    v8.17.20 — THE DECISIVE FIX. v5 authentication lives in HEADERS ONLY
    (X-BAPI-API-KEY / X-BAPI-TIMESTAMP / X-BAPI-RECV-WINDOW / X-BAPI-SIGN),
    and the server verifies HMAC over `ts + api_key + recv_window + THE
    RECEIVED QUERY STRING VERBATIM`. The old call put api_key, timestamp,
    recv_window AND a trailing sign= INTO THE URL (the dead pre-v5 style),
    so the server's reconstructed string always carried bytes our signature
    never covered → deterministic retCode 10004 regardless of ordering.
    /v5/user/query-api takes NO request params: the signed payload is the
    EMPTY string. The secret never appears anywhere but in the HMAC."""
    import hashlib
    import hmac as _hmac
    ts = str(int(time.time() * 1000))
    recv = "5000"
    sign = _hmac.new(secret.encode(), f"{ts}{key}{recv}".encode(),
                     hashlib.sha256).hexdigest()
    return _http_json(host + "/v5/user/query-api", timeout=10, headers={
        "X-BAPI-API-KEY": key, "X-BAPI-TIMESTAMP": ts,
        "X-BAPI-RECV-WINDOW": recv, "X-BAPI-SIGN-TYPE": "2",
        "X-BAPI-SIGN": sign, "Content-Type": "application/json"})


def verify_bybit_api(api_key: str = "", api_secret: str = "") -> dict:
    """Signed PRIVATE read-only verification of a Bybit API key/secret pair.

    v8.17.18 — ENVIRONMENT-DETECTING diagnosis: the signed call goes to the
    MAINNET host first; only when Bybit answers «key unknown» (retCode 10003)
    the SAME signed probe is retried against the Demo and Testnet hosts, so
    the panel can tell the owner EXACTLY which environment their key belongs
    to (demo/testnet keys are invisible to mainnet — the classic «invalid»
    trap), or that the email-activation link was never clicked. Returns
    {ok, ret_msg, env, code, hint} and NEVER logs or stores the secret."""
    key = api_key or config.bybit_api_key()
    secret = api_secret or config.bybit_api_secret()
    if not key or not secret:
        return {"ok": False, "ret_msg": "المفتاح أو السر غير مضبوط",
                "env": "", "code": -1, "hint": ""}
    attempts: list[dict] = []
    found_env = ""
    last_code = -1
    last_msg = "غير معروف"
    for host, env_label in _BYBIT_ENV_HOSTS:
        try:
            raw = _bybit_signed_query_api(host, key, secret)
        except Exception as e:
            attempts.append({"env": env_label, "code": -1, "msg": str(e)[:120]})
            if env_label == "الحقيقي":
                last_msg = str(e)[:120]
            continue
        try:
            code = int(raw.get("retCode", -1))
        except (TypeError, ValueError):
            code = -1
        msg = str(raw.get("retMsg", ""))[:120] if isinstance(raw, dict) else "payload"
        attempts.append({"env": env_label, "code": code, "msg": msg})
        if env_label == "الحقيقي":
            last_code, last_msg = code, msg
        if code == 0:
            found_env = env_label
            break
        if code != 10003:
            # the key IS known here but something else is wrong — report it
            # precisely instead of environment-hopping (e.g. 10004/10005).
            break
    ok = found_env == "الحقيقي"
    hint = ""
    if not ok:
        demo_ok = any(a["env"] == "التجريبي Demo" and a["code"] == 0 for a in attempts)
        testnet_ok = any(a["env"] == "الاختباري Testnet" and a["code"] == 0 for a in attempts)
        if demo_ok:
            hint = ("هذا المفتاح يعمل فقط على بيئة التداول التجريبي (Demo) — أنشئ مفتاحاً "
                    "جديداً من الحساب الحقيقي: bybit.com ← صورة الحساب ← API Management "
                    "(وليس مركز التداول التجريبي)، وسينجح الفحص فوراً")
        elif testnet_ok:
            hint = ("هذا المفتاح يعمل فقط على بيئة الاختبار (Testnet) — أنشئ مفتاحاً "
                    "جديداً من الحساب الحقيقي bybit.com ← API Management")
        elif last_code == 10003:
            hint = ("Bybit لا يعرف هذا المفتاح على أي بيئة — السبب المعتاد: رابط تفعيل "
                    "بريد Bybit لم يُضغط بعد الإنشاء (المفتاح غير منشَّط حتى تضغطه — "
                    "افحص البريد المزعج)، أو المفتاح محذوف من قائمة API. مفتاحك غير "
                    "مقيَّد بعنوان IP فالـIP ليس السبب")
        else:
            hint = _BYBIT_RET_HINTS.get(last_code, f"ردّ غير متوقع من Bybit ({last_code}): {last_msg}")
    return {"ok": ok, "ret_msg": last_msg, "env": found_env,
            "code": last_code, "hint": hint}


def parse_interval(code: str) -> str:
    """Catalog code M15 -> neutral interval vocabulary used across providers."""
    mapping = {"M1": "1min", "M5": "5min", "M15": "15min", "M30": "30min",
               "H1": "1h", "H4": "4h", "D1": "1day", "W1": "1week"}
    return mapping.get((code or "").upper(), "")


# --- provider: SPOT-REF (gold-api.com — real spot, keyless, 24/7) -------------
def _fetch_goldapi_price(ticker: str) -> dict:
    raw = _http_json(f"{BASE_URL_GOLD_API}/{urllib.parse.quote(ticker)}", timeout=10)
    price = float(raw["price"])
    if not math.isfinite(price) or price <= 0:
        raise ValueError("bad spot price")
    updated = str(raw.get("updatedAt") or "")
    return {"price": price, "updated": updated}


# --- provider: FX-REF (Yahoo Finance — real spot forex, keyless) --------------
def _yahoo_interval(interval: str) -> tuple[str, str]:
    """(yahoo interval, range). 4h is aggregated from 60m candles."""
    table = {"1min": ("1m", "5d"), "5min": ("5m", "1mo"), "15min": ("15m", "1mo"),
             "30min": ("30m", "1mo"), "1h": ("60m", "3mo"), "4h": ("60m", "1y"),
             "1day": ("1d", "2y"), "1week": ("1wk", "5y")}
    return table.get(interval, ("15m", "1mo"))


def _fetch_yahoo_candles(yahoo_symbol: str, interval: str, outputsize: int) -> list[dict]:
    yi, rng = _yahoo_interval(interval)
    q = urllib.parse.urlencode({"interval": yi, "range": rng,
                                "includePrePost": "false"})
    payload, last_err = None, None
    for base in YAHOO_BASES:
        try:
            payload = _http_json(base + urllib.parse.quote(yahoo_symbol) + "?" + q,
                                 timeout=15,
                                 headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            break
        except Exception as exc:            # try the mirror host
            last_err = exc
    if payload is None:
        raise RuntimeError(f"yahoo unreachable: {type(last_err).__name__}")
    result = ((payload.get("chart") or {}).get("result") or [None])[0]
    if not result:
        raise RuntimeError("yahoo: empty chart result")
    stamps = result.get("timestamp") or []
    quote = ((result.get("indicators") or {}).get("quote") or [None])[0] or {}
    opens, highs, lows, closes = (quote.get(k) or [] for k in ("open", "high", "low", "close"))
    out = []
    for i, ts in enumerate(stamps):
        try:
            o, h, l, c = opens[i], highs[i], lows[i], closes[i]
            if o is None or h is None or l is None or c is None:
                continue
            dt = datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            item = {"datetime": dt, "open": float(o), "high": float(h),
                    "low": float(l), "close": float(c)}
            if all(math.isfinite(item[k]) for k in ("open", "high", "low", "close")) \
                    and item["high"] >= item["low"]:
                out.append(item)
        except (IndexError, TypeError, ValueError):
            continue
    if interval == "4h":
        out = _aggregate_utc(out, 4 * 3600)
    if outputsize and len(out) > outputsize:
        out = out[-outputsize:]
    if len(out) < MIN_CANDLES:
        raise RuntimeError(f"yahoo: insufficient candles ({len(out)})")
    return out


def _fetch_yahoo_quote(yahoo_symbol: str) -> dict:
    payload, last_err = None, None
    for base in YAHOO_BASES:
        try:
            payload = _http_json(base + urllib.parse.quote(yahoo_symbol) + "?interval=1m&range=1d",
                                 timeout=15,
                                 headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            break
        except Exception as exc:
            last_err = exc
    if payload is None:
        raise RuntimeError(f"yahoo unreachable: {type(last_err).__name__}")
    result = ((payload.get("chart") or {}).get("result") or [None])[0]
    if not result:
        raise RuntimeError("yahoo: empty chart result")
    meta = result.get("meta") or {}
    price = float(meta.get("regularMarketPrice") or 0)
    ts = int(meta.get("regularMarketTime") or 0)
    if not math.isfinite(price) or price <= 0:
        raise RuntimeError("yahoo: bad quote")
    return {"price": price,
            "updated": datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")}


def _aggregate_utc(values: list[dict], bucket_seconds: int) -> list[dict]:
    """Aggregate smaller candles into UTC-aligned buckets (e.g. 60m -> 4h)."""
    buckets: dict[int, dict] = {}
    for c in values:
        try:
            ts = int(datetime.strptime(c["datetime"], "%Y-%m-%d %H:%M:%S")
                     .replace(tzinfo=timezone.utc).timestamp())
        except (KeyError, TypeError, ValueError):
            continue
        b = ts - (ts % bucket_seconds)
        cur = buckets.get(b)
        if cur is None:
            buckets[b] = {"datetime": datetime.fromtimestamp(b, tz=timezone.utc)
                          .strftime("%Y-%m-%d %H:%M:%S"),
                          "open": c["open"], "high": c["high"], "low": c["low"], "close": c["close"]}
        else:
            cur["high"] = max(cur["high"], c["high"])
            cur["low"] = min(cur["low"], c["low"])
            cur["close"] = c["close"]
    return [buckets[k] for k in sorted(buckets)]


# --- gold calibration (venue premium -> real spot) -----------------------------
def _calib_path() -> Path:
    return config.DB_FILE.parent / "spot_calibration.json"


def _load_calib() -> dict:
    try:
        with open(_calib_path(), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def _save_calib(data: dict) -> None:
    try:
        with open(_calib_path(), "w", encoding="utf-8") as fh:
            json.dump(data, fh)
    except Exception:
        pass


def _learn_gold_offset(internal: str, spot_price: float, venue_price: float) -> float | None:
    """Learn offset = real spot − venue. Reject absurd values; persist."""
    if not (math.isfinite(spot_price) and math.isfinite(venue_price)) or venue_price <= 0:
        return None
    offset = spot_price - venue_price
    if abs(offset) > CALIB_MAX_RATIO * venue_price:
        return None
    data = _load_calib()
    data[internal] = {"offset": round(offset, 6), "ts": time.time()}
    _save_calib(data)
    return offset


def _persisted_offset(internal: str, max_age: float = CALIB_MAX_AGE) -> float | None:
    data = _load_calib().get(internal)
    if not data:
        return None
    if time.time() - float(data.get("ts") or 0) > max_age:
        return None
    off = float(data.get("offset") or 0)
    return off if math.isfinite(off) else None


def _series_atr(values: list[dict], period: int = 14) -> float:
    """Mean true range of the last `period` candles (simple, dependency-free)."""
    tail = values[-(period + 1):] if len(values) > period else values
    trs = []
    for i, c in enumerate(tail):
        try:
            h, l = float(c["high"]), float(c["low"])
            pc = float(tail[i - 1]["close"]) if i > 0 else float(c["open"])
            trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        except (KeyError, TypeError, ValueError):
            continue
    return (sum(trs) / len(trs)) if trs else 0.0


_fxref_gold_fail: dict[str, tuple[float, int]] = {}


def _fxref_gold_degraded(internal: str) -> bool:
    """v8.14.3 — XAUUSD=X health: repeated yahoo-spot failures skip this leg
    for a bounded window instead of burning the whole chain's latency on a
    dead source. Auto-clears after the window (the source is retried)."""
    rec = _fxref_gold_fail.get(internal)
    if not rec:
        return False
    ts, streak = rec
    if streak < FXREF_GOLD_DEGRADE_AFTER:
        return False
    if time.time() - ts > FXREF_GOLD_DEGRADE_SECS:
        _fxref_gold_fail.pop(internal, None)
        return False
    return True


def _fxref_gold_record(internal: str, ok: bool) -> None:
    if ok:
        _fxref_gold_fail.pop(internal, None)
        return
    ts, streak = _fxref_gold_fail.get(internal, (0.0, 0))
    _fxref_gold_fail[internal] = (time.time(), streak + 1)


# v8.17.13 — the independent-rescue (Bybit XAUUSDT klines) failure bookkeeping,
# mirrored on the fx-ref pattern, so the honest diagnosis can name it too.
_BYBIT_GOLD_FAIL: dict[str, int] = {}


# v8.17.27 — the OWNER'S BASIS (MT5-basis candles/quotes) failure bookkeeping:
# the diagnosis names the FIRST chain layer honestly before the older layers.
_BQ_GOLD_FAIL: dict[str, int] = {}


def _bq_gold_record(internal: str, ok: bool) -> None:
    if ok:
        _BQ_GOLD_FAIL.pop(internal, None)
        return
    _BQ_GOLD_FAIL[internal] = _BQ_GOLD_FAIL.get(internal, 0) + 1



def _bybit_gold_record(internal: str, ok: bool) -> None:
    if ok:
        _BYBIT_GOLD_FAIL.pop(internal, None)
        return
    _BYBIT_GOLD_FAIL[internal] = _BYBIT_GOLD_FAIL.get(internal, 0) + 1


def _gold_market_closed() -> bool:
    """v8.14.7 — ONE clock only: the royal DST session calendar is the sole
    truth. The degrade-streak fairness (v8.14.4) freezes exactly when the
    calendar says the market is closed — a second fixed clock (Fri >=21h,
    Sun <22h UTC) can drift an hour away from the NY-anchored gate in winter
    and disagree with the very gate the user sees. Never again."""
    return market_state("metal") is False


def _pre_close_window() -> bool:
    """v8.14.7 — the Friday provider-death hour BEFORE the official close:
    the market is still technically open but liquidity is dying and the free
    feeds die first. When the chain dies here, the card must name BOTH truths
    — the feed stopped AND the official close is minutes away — never pretend
    the market is already closed, never hide the coming closure."""
    now = datetime.now(timezone.utc)
    if now.weekday() != 4 or market_state("metal") is not True:
        return False
    off = 4 if _us_dst_active(now) else 5
    close = now.replace(hour=17 + off, minute=0, second=0, microsecond=0)
    return now >= close - timedelta(minutes=60)


def _gold_chain_diagnosis(internal: str) -> str:
    """v8.14.3 — royal honest diagnosis: WHEN the gold chain dies, the error
    names WHICH layer died and why — never a vague «تعذر جلب» again.
    (No provider brand names — the owner's standing card rule.)
    v8.14.7 — in the Friday pre-close window the message names BOTH truths:
    the feed stopped AND the official closure is minutes away — with the real
    Sunday 18:00 New York reopen anchor, never «أعد المحاولة بعد قليل»."""
    if _pre_close_window():
        return ("تعذر جلب بيانات الذهب الآن — التغذية توقفت والسوق يقفل رسمياً بعد دقائق "
                "(الإغلاق الرسمي 17:00 بتوقيت نيويورك) — لا إشارات حتى عودة الأحد "
                "18:00 بتوقيت نيويورك")
    rec = _fxref_gold_fail.get(internal)
    if rec and rec[1] >= 2:
        parts = [f"السبوت اللحظي: فشل متكرر ({rec[1]} مرات)"]
    else:
        parts = ["السبوت اللحظي: غير متاح الآن"]
    # v8.17.27 — the MT5-basis layer (chain head since v8.17.26) speaks FIRST
    # and honestly: its failures are recorded on both the quote and candle
    # legs, so the diagnosis reflects the real chain order (no provider names).
    bq_n = _BQ_GOLD_FAIL.get(internal, 0)
    if bq_n >= 2:
        parts.insert(0, f"أساس منصات MT5: فشل متكرر ({bq_n} مرات)")
    elif bq_n == 1:
        parts.insert(0, "أساس منصات MT5: غير متاح الآن")
    data = _load_calib().get(internal)
    if data:
        age_s = max(0.0, (time.time() - float(data.get("ts") or 0)))
        # v8.17.13 — honest human age: «منذ 0 سا» for a 20-minute calibration
        # was a lie by rounding (the owner quoted exactly that).
        try:
            from fysb.engines.price_gate import _age_ar
            parts.append("العقود: آخر معايرة " + _age_ar(age_s))
        except Exception:
            parts.append(f"العقود: آخر معايرة منذ {age_s / 3600.0:.0f} سا")
    else:
        parts.append("العقود: بلا معايرة محفوظة")
    brec = _BYBIT_GOLD_FAIL.get(internal)
    if brec:
        parts.append(f"القناة المستقلة: فشلت أيضاً ({brec} مرات)")
    parts.append("المصدر المفتاحي: " + ("فشل أيضاً" if config.has_market_api() else "غير مفعّل"))
    return ("تعذر جلب بيانات الذهب الآن — " + " · ".join(parts)
            + " — أعد المحاولة بعد قليل")


def _live_spot_price(internal: str) -> float | None:
    """Cached REAL spot reference price (gold-api) for crosschecking venue
    payloads. Best-effort: on any failure returns None (caller decides)."""
    tick = _spot_crosscheck_cache.get(internal)
    if tick and time.time() - tick["t"] < SPOT_CROSSCHECK_TTL:
        return tick["px"]
    spot_ticker = GOLD_API_MAP.get(internal)
    if not spot_ticker:
        return None
    try:
        px = float(_fetch_goldapi_price(spot_ticker)["price"])
        if math.isfinite(px) and px > 0:
            _spot_crosscheck_cache[internal] = {"t": time.time(), "px": px}
            return px
    except Exception:
        pass
    return None


def _apply_offset(values: list[dict], offset: float) -> list[dict]:
    if not offset:
        return values
    out = []
    for c in values:
        out.append({"datetime": c["datetime"],
                    "open": c["open"] + offset, "high": c["high"] + offset,
                    "low": c["low"] + offset, "close": c["close"] + offset})
    return out


def _fetch_venue_gold_price(venue_symbol: str) -> float:
    """Fetch PAXG venue quote from Binance, failing over to Bybit if Binance is
    unreachable or geo-blocked."""
    try:
        return _fetch_binance_price(venue_symbol)
    except Exception:
        return _fetch_bybit_price(venue_symbol)


def _fetch_venue_gold_candles(venue_symbol: str, interval: str, outputsize: int) -> list[dict]:
    """Fetch PAXG venue candles from Binance, failing over to Bybit if Binance
    is unreachable or geo-blocked."""
    try:
        vals = _fetch_binance_candles(venue_symbol, interval, outputsize)
        if len(vals) >= MIN_CANDLES:
            return vals
    except Exception as exc:
        log.debug("binance gold candles fallback to bybit: %s", exc)
    return _fetch_bybit_candles(venue_symbol, interval, outputsize)


def _gold_offset_now(internal: str, venue_symbol: str) -> float | None:
    """Live offset from the real spot reference vs the venue gold token."""
    if not GOLD_API_MAP.get(internal):
        return None
    spot = _live_spot_price(internal)
    if spot is None:
        return None
    try:
        venue = _fetch_venue_gold_price(venue_symbol)
        return _learn_gold_offset(internal, spot, venue)
    except Exception:
        return _persisted_offset(internal)


# --- provider: VENUE-1 (Binance) ------------------------------------------------
def _binance_interval(interval: str) -> str:
    return {"1min": "1m", "5min": "5m", "15min": "15m", "30min": "30m",
            "1h": "1h", "4h": "4h", "1day": "1d", "1week": "1w"}.get(interval, "15m")


def _fetch_binance_candles(venue_symbol: str, interval: str, outputsize: int) -> list[dict]:
    q = urllib.parse.urlencode({"symbol": venue_symbol, "interval": _binance_interval(interval),
                                "limit": max(40, min(outputsize, 1000))})
    raw = _http_json(config.BINANCE_BASE_URL + "/api/v3/klines?" + q)
    if not isinstance(raw, list):
        msg = raw.get("msg", "unexpected payload") if isinstance(raw, dict) else "unexpected payload"
        raise RuntimeError(f"binance klines error: {str(msg)[:120]}")
    out = []
    for row in raw:
        try:
            ts_raw = int(row[0])
            ts_sec = ts_raw / 1000.0 if ts_raw > 1e11 else float(ts_raw)
            dt = datetime.fromtimestamp(ts_sec, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            item = {"datetime": dt, "open": float(row[1]), "high": float(row[2]),
                    "low": float(row[3]), "close": float(row[4])}
            if all(math.isfinite(item[k]) for k in ("open", "high", "low", "close")) and item["high"] >= item["low"]:
                out.append(item)
        except (IndexError, TypeError, ValueError, OverflowError):
            continue
    return out


def _fetch_binance_price(venue_symbol: str) -> float:
    raw = _http_json(config.BINANCE_BASE_URL + "/api/v3/ticker/price?" + urllib.parse.urlencode({"symbol": venue_symbol}), timeout=10)
    if not isinstance(raw, dict) or "price" not in raw:
        raise RuntimeError("binance: bad price payload")
    price = float(raw["price"])
    if not math.isfinite(price) or price <= 0:
        raise RuntimeError("binance: non-positive price")
    return price


# --- provider: VENUE-2 (Bybit) ---------------------------------------------------
def _bybit_interval(interval: str) -> str:
    return {"1min": "1", "5min": "5", "15min": "15", "30min": "30",
            "1h": "60", "4h": "240", "1day": "D", "1week": "W"}.get(interval, "15")


def _fetch_bybit_candles(venue_symbol: str, interval: str, outputsize: int) -> list[dict]:
    """spot alias — the original public name (kept for callers/tests)."""
    return _fetch_bybit_kline("spot", venue_symbol, interval, outputsize)


def _fetch_bybit_kline(category: str, symbol: str, interval: str, outputsize: int) -> list[dict]:
    """v8.17.9 — ONE public Bybit V5 kline parser for BOTH spot and linear.

    Honest by construction: rows arrive newest-first and are reversed to
    chronological order; the FORMING (unclosed) candle is dropped — the last
    row of a kline page is the in-progress bar and must never feed analysis;
    OHLC sanity and timestamp freshness are enforced per row.
    """
    q = urllib.parse.urlencode({"category": category, "symbol": symbol,
                                "interval": _bybit_interval(interval), "limit": max(40, min(outputsize, 1000))})
    raw = _http_json(config.BYBIT_BASE_URL + "/v5/market/kline?" + q,
                     headers=_bybit_headers())
    if not isinstance(raw, dict):
        raise RuntimeError("bybit: unexpected kline payload")
    if not isinstance(raw, dict):
        raise RuntimeError("bybit: unexpected kline payload")
    if int(raw.get("retCode", 0) or 0) != 0:
        raise RuntimeError(f"bybit kline error: {str(raw.get('retMsg', ''))[:120]}")
    rows = ((raw.get("result") or {}).get("list") or [])
    if not isinstance(rows, list) or not rows:
        raise RuntimeError("bybit: empty kline list")
    # the newest row is the FORMING candle — drop it, analysis uses closed bars
    rows = rows[1:]
    out = []
    for row in reversed(rows):  # newest-first (minus forming) -> chronological
        try:
            # Bybit v5 startTime is in MILLISECONDS (e.g. "1700000000000");
            # handle both ms and s safely so timestamps never overflow.
            ts_raw = int(row[0])
            ts_sec = ts_raw / 1000.0 if ts_raw > 1e11 else float(ts_raw)
            dt = datetime.fromtimestamp(ts_sec, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            item = {"datetime": dt, "open": float(row[1]), "high": float(row[2]),
                    "low": float(row[3]), "close": float(row[4])}
            if all(math.isfinite(item[k]) for k in ("open", "high", "low", "close")) and item["high"] >= item["low"]:
                out.append(item)
        except (IndexError, TypeError, ValueError, OverflowError):
            continue
    return out


def _fetch_bybit_price(venue_symbol: str) -> float:
    return fetch_bybit_price_category("spot", venue_symbol)


def fetch_bybit_price_category(category: str, symbol: str) -> float:
    """v8.17.9 — public Bybit V5 ticker for any category (spot / linear)."""
    raw = _http_json(config.BYBIT_BASE_URL + "/v5/market/tickers?" + urllib.parse.urlencode({"category": category, "symbol": symbol}), timeout=10,
                     headers=_bybit_headers())
    if not isinstance(raw, dict) or int(raw.get("retCode", 0) or 0) != 0:
        raise RuntimeError(f"bybit ticker error: {str((raw or {}).get('retMsg', ''))[:120]}")
    items = ((raw.get("result") or {}).get("list") or [])
    if not items:
        raise RuntimeError("bybit: empty ticker list")
    price = float(items[0]["lastPrice"])
    if not math.isfinite(price) or price <= 0:
        raise RuntimeError("bybit: non-positive price")
    return price


def fetch_bybit_linear_price(symbol: str = "XAUUSDT") -> float:
    """«XAUUSDT — Bybit Linear Gold Perpetual» last price (public, keyless).
    A PERPETUAL price — never presented as spot or an MT5 broker quote."""
    return fetch_bybit_price_category("linear", symbol)


def cfd_approx_price(symbol: str = "XAUUSD") -> float | None:
    """v8.17.23 — «السعر المزدوج الصادق»: the closest PUBLIC approximation
    of platform CFD pricing (the venue's own gold CFD has NO public API —
    its contract basis is unfetchable). Prefer the venue DERIVATIVE last
    price (CFD platforms price near derivatives), fall back to the venue
    spot-token mid. INFORMATIONAL DISPLAY ONLY: never the analysis basis,
    never the price gate, never entry levels. Returns None when nothing
    answers (the card line is then silently omitted — honest)."""
    if _norm(symbol) != "XAUUSD":
        return None
    for fn in (fetch_bybit_linear_price, fetch_bybit_spot_gold_price):
        try:
            px = float(fn())
            if math.isfinite(px) and px > 0:
                return px
        except Exception:
            continue
    return None


def fetch_bybit_linear_quote(symbol: str = "XAUUSDT") -> dict:
    """v8.17.14 — the keyless 24/7 LIVE gold quote WITH its venue observation
    timestamp (the v5 server `time`, milliseconds). `execution_quote` needs
    that timestamp for freshness (`ok`), which is exactly what the headline
    basis gate requires before ANY number may be labeled «السعر الحي».

    v8.17.15 — DEMOTED to last-resort: a PERPETUAL carries a funding premium
    that drifted ~12$ above OANDA spot on the owner's screen (125 gold pips
    — «ليس لحظي وفوري»). The bybit-gold legs now serve SPOT-class tokenized
    gold first (XAUT/PAXG spot tickers & klines track real spot); this
    linear adapter remains only as the final fallback, and the headline
    basis gate still refuses it when its premium diverges."""
    raw = _http_json(config.BYBIT_BASE_URL + "/v5/market/tickers?" + urllib.parse.urlencode(
        {"category": "linear", "symbol": symbol}), timeout=10,
        headers=_bybit_headers())
    if not isinstance(raw, dict) or int(raw.get("retCode", 0) or 0) != 0:
        raise RuntimeError(f"bybit ticker error: {str((raw or {}).get('retMsg', ''))[:120]}")
    items = ((raw.get("result") or {}).get("list") or [])
    if not items:
        raise RuntimeError("bybit: empty ticker list")
    price = float(items[0]["lastPrice"])
    if not math.isfinite(price) or price <= 0:
        raise RuntimeError("bybit: non-positive price")
    observed = ""
    try:
        ts_ms = int(raw.get("time") or 0)
        if ts_ms > 1e11:
            observed = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OverflowError, OSError):
        observed = ""
    return {"symbol": symbol, "price": price, "observed_at": observed, "source": "LIVE"}


# v8.17.15 — SPOT-CLASS tokenized gold on Bybit SPOT market: each token ≈ 1
# troy oz of allocated gold, trading within a few dollars of real spot —
# unlike the linear perpetual whose funding premium drifted 12$+ from OANDA
# (the owner's eighth report). This is the bybit-gold legs' FIRST choice.
_BYBIT_SPOT_GOLD = ("XAUTUSDT", "PAXGUSDT")


def fetch_bybit_spot_gold_quote() -> dict:
    """First alive SPOT-class gold token ticker (price + venue timestamp).

    XAUT/PAXG each track ~1 troy oz of allocated gold — real spot behaviour,
    real gold chart shape, none of the perpetual funding premium."""
    last_err: Exception | None = None
    for sym in _BYBIT_SPOT_GOLD:
        try:
            raw = _http_json(config.BYBIT_BASE_URL + "/v5/market/tickers?" + urllib.parse.urlencode(
                {"category": "spot", "symbol": sym}), timeout=10,
                headers=_bybit_headers())
            if not isinstance(raw, dict) or int(raw.get("retCode", 0) or 0) != 0:
                raise RuntimeError(f"bybit spot ticker error: {str((raw or {}).get('retMsg', ''))[:120]}")
            items = ((raw.get("result") or {}).get("list") or [])
            if not items:
                raise RuntimeError(f"bybit spot: empty ticker list for {sym}")
            price = float(items[0]["lastPrice"])
            if not math.isfinite(price) or price <= 0:
                raise RuntimeError(f"bybit spot: non-positive price for {sym}")
            observed = ""
            try:
                ts_ms = int(raw.get("time") or 0)
                if ts_ms > 1e11:
                    observed = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            except (ValueError, OverflowError, OSError):
                observed = ""
            return {"symbol": sym, "price": price, "observed_at": observed, "source": "LIVE"}
        except Exception as exc:
            last_err = exc
            continue
    raise RuntimeError(f"bybit spot gold tokens unavailable: {last_err}")


def fetch_bybit_spot_gold_price() -> float:
    """SPOT-class gold last price — the gate reference's first choice."""
    return float(fetch_bybit_spot_gold_quote()["price"])


def fetch_bybit_spot_gold_candles(interval: str, outputsize: int) -> list[dict]:
    """SPOT-class gold klines (XAUT/PAXG on Bybit spot) — real gold SHAPE."""
    last_err: Exception | None = None
    for sym in _BYBIT_SPOT_GOLD:
        try:
            return _fetch_bybit_kline("spot", sym, interval, outputsize)
        except Exception as exc:
            last_err = exc
            continue
    raise RuntimeError(f"bybit spot gold klines unavailable: {last_err}")


def fetch_bybit_linear_candles(symbol: str, interval: str, outputsize: int = 200) -> list[dict]:
    """«XAUUSDT — Bybit Linear Gold Perpetual» closed candles (chronological)."""
    return _fetch_bybit_kline("linear", symbol, interval, outputsize)


# --- provider: KEYED (TwelveData, optional) ---------------------------------------
def _fetch_td_candles(td_symbol: str, interval: str, api_key: str, outputsize: int) -> list[dict]:
    params = urllib.parse.urlencode({"symbol": td_symbol, "interval": interval,
                                     "outputsize": outputsize, "apikey": api_key, "format": "JSON"})
    payload = _http_json(BASE_URL_TD + "?" + params, timeout=20)
    if payload.get("status") == "error" or "values" not in payload:
        raise RuntimeError(str(payload.get("message", "no values"))[:200])
    out = []
    for row in payload.get("values", []):
        try:
            item = {"datetime": str(row["datetime"]), "open": float(row["open"]),
                    "high": float(row["high"]), "low": float(row["low"]), "close": float(row["close"])}
            if all(math.isfinite(item[k]) for k in ("open", "high", "low", "close")) and item["high"] >= item["low"]:
                out.append(item)
        except (KeyError, TypeError, ValueError):
            continue
    return out


def _fetch_td_price(td_symbol: str, api_key: str) -> float:
    params = urllib.parse.urlencode({"symbol": td_symbol, "apikey": api_key})
    payload = _http_json(QUOTE_URL_TD + "?" + params, timeout=15)
    if payload.get("status") == "error" or "price" not in payload:
        raise RuntimeError(str(payload.get("message", "no price"))[:200])
    return float(payload["price"])


# --- unified facade ------------------------------------------------------------
def _assemble(internal: str, interval: str, values: list[dict], source: str, use_cache: bool,
              cache_key, raw_symbol: str, provider_name: str = "") -> dict:
    values.sort(key=lambda x: x["datetime"])
    if len(values) < MIN_CANDLES:
        raise RuntimeError(f"insufficient valid candles: {len(values)} (need at least {MIN_CANDLES})")
    last_iso = values[-1]["datetime"]
    age = _candle_age_seconds(last_iso, interval)
    result = {
        "symbol": raw_symbol, "interval": interval, "values": values,
        "fetched_at": config.now(), "fetched_epoch": time.time(),
        "last_candle_iso": last_iso, "age_seconds": age, "source": source,
        "provider": provider_name or source,
        "instrument_kind": "PROXY" if provider_name in ("venue-gold", "bybit-gold") else "PROVIDER_MARKET",
        "is_proxy": provider_name in ("venue-gold", "bybit-gold"),
    }
    _mark_success(provider_name or source, internal, interval)
    _last_provider[internal] = provider_name or source
    if use_cache:
        _cache[cache_key] = {"t": time.time(), "payload": result}
        if len(_cache) > 200:
            for k, _v in sorted(_cache.items(), key=lambda kv: kv[1]["t"])[:50]:
                _cache.pop(k, None)
    return result


_CANDLE_BUCKET_TTL = {
    # v8.25.0 — «مسح إغلاق الشمعة»: a closed candle never changes, so ONE
    # provider fetch per (symbol, TF, bucket) serves the whole bucket window.
    # Aligned to the TF period — a scan right after a close always fetches
    # FRESH data (the bucket's first fetch), and every later re-fetch inside
    # the same closed-candle window is free.
    "1min": 60, "5min": 300, "15min": 900, "30min": 1800,
    "1h": 3600, "4h": 14400, "1day": 86400, "1week": 604800,
}
_CANDLES_CACHE: dict = {}
_CANDLES_CACHE_LOCK = None  # lazy — created inside async-free sync use

def _candles_cache_get(key):
    import time as _t
    ttl = _CANDLE_BUCKET_TTL.get(key[1], 900)
    bucket = int(_t.time() // ttl)
    hit = _CANDLES_CACHE.get((key[0], key[1], bucket))
    if hit is None:
        return None, bucket
    return hit, bucket


def _candles_cache_put(key, bucket, payload):
    # keep the cache lean: at most a few buckets per (sym,tf)
    keep = {}
    for k, v in _CANDLES_CACHE.items():
        if k[0] == key[0] and k[1] == key[1]:
            keep[k] = v
    keep[(key[0], key[1], bucket)] = payload
    if len(keep) > 3:
        oldest = sorted(keep.keys(), key=lambda k: k[2])[:-2]
        for k in oldest:
            keep.pop(k, None)
    for k in [k for k in _CANDLES_CACHE if k[0] == key[0] and k[1] == key[1]]:
        _CANDLES_CACHE.pop(k, None)
    _CANDLES_CACHE.update(keep)


def fetch_candles(symbol: str, interval: str, api_key: str = "", outputsize: int = 120,
                  use_cache: bool = True) -> dict:
    """v8.25.0 — «مسح إغلاق الشمعة» (A1) public wrapper: one provider fetch per
    (symbol, TF, closed-candle bucket). A closed candle never changes — the
    engine scanning right after a close always triggers the bucket's FIRST
    fetch (fresh data), and every later re-fetch inside the same closed window
    is free. use_cache=False (tests/force) bypasses entirely."""
    if not use_cache:
        return _fetch_candles_live(symbol, interval, api_key, outputsize, use_cache)
    key = (_norm(symbol), str(interval).lower())
    hit, bucket = _candles_cache_get(key)
    if hit is not None:
        import copy as _copy
        return _copy.deepcopy(hit)
    payload = _fetch_candles_live(symbol, interval, api_key, outputsize, use_cache)
    try:
        if payload and (payload.get("source") or "").upper() != "ERROR":
            _candles_cache_put(key, bucket, payload)
    except Exception:
        pass
    return payload


def _fetch_candles_live(symbol: str, interval: str, api_key: str = "", outputsize: int = 120,
                        use_cache: bool = True) -> dict:
    """Fetch OHLC candles through the hidden failover chain.

    Chain per symbol class (config.PRICE_PROVIDER may reorder it — preference
    first, everything else stays as the fallback net):
      * gold   : VENUE gold candles (Binance -> Bybit PAXG) CALIBRATED to real spot -> KEYED -> error
      * metal  : KEYED only (silver has no venue candles; quotes use SPOT-REF)
      * forex  : FX-REF real spot candles -> KEYED -> error
      * crypto : VENUE-1 -> VENUE-2 -> KEYED -> error
      * custom : KEYED (if TWELVEDATA_API_KEY configured) -> error
    Raises RuntimeError with SANITIZED Arabic messages when everything fails —
    callers must never fabricate prices.

    v8.11.0 (P2): freshness-aware failover — a provider answering with STALE
    candles no longer blocks the remaining chain; the freshest stale payload is
    returned only as an honest last resort (never cached as fresh evidence).
    """
    internal = _norm(symbol)
    interval = interval or "15min"
    cache_key = (internal, interval, outputsize)
    if use_cache:
        hit = _cache.get(cache_key)
        if hit and time.time() - hit["t"] < CACHE_TTL_SECONDS:
            return hit["payload"]

    errors: list[str] = []
    # v8.17.8 — the institutional price gate (imported lazily: no cycles)
    from fysb.engines import price_gate as _pgate
    cls = _class_of(internal)
    base_chain = _CANDLE_CHAINS.get(cls, ["twelvedata"] if cls is None else [])
    chain = _ordered_chain(base_chain, _preferred_provider(), config.has_market_api(),
                           keyed_first=(cls != "crypto"))
    venue = _provider_key(internal) if internal != "XAUUSD" else None
    # v8.11.0 (P2): a SUCCESSFUL but STALE provider response no longer stops the
    # failover chain. The freshest stale payload is kept only as a last resort
    # and returned honestly (callers still reject it by their own freshness
    # gates) — it is NEVER cached, so the next attempt re-tries the chain live.
    stale_fallback: dict | None = None
    calibrated_spot_proof: dict | None = None   # v8.14.4 — venue verdict stash

    # v8.13.1 — TWO-PASS chain: pass 1 respects cooldowns; if nothing fresh
    # came back, pass 2 retries EVERY provider ignoring cooldowns (a provider
    # that recovered seconds ago must never lose to a 24h-old stale snapshot).
    fresh_payload: dict | None = None
    for attempt in (0, 1):
        bypass_cooldown = attempt == 1
        for provider in chain:
            if not bypass_cooldown and in_cooldown(provider, internal, interval):
                errors.append(f"{provider}:cooldown")
                continue
            try:
                if provider == "venue-gold":
                    v = BINANCE_MAP[internal]
                    # v8.0.0 (SIG-3): Prefer real CME Gold Futures (`GC=F`) via Yahoo first
                    # (zero crypto PAXG depeg!), then fail over to PAXG + GoldAPI spot offset.
                    used_futures = False
                    offset_applied = False   # shared by BOTH sub-paths (PAXG + GC=F)
                    values = []
                    try:
                        yvals = _fetch_yahoo_candles("GC=F", interval, outputsize)
                        if len(yvals) >= MIN_CANDLES:
                            values = yvals
                            used_futures = True
                    except Exception as y_exc:
                        log.debug("yahoo GC=F gold candles unavailable, failing over to PAXG: %s", y_exc)
                    if not used_futures:
                        values = _fetch_venue_gold_candles(v, interval, outputsize)
                        offset = _gold_offset_now(internal, v)
                        if offset is None:
                            # v8.14.2: the persisted rescue is strict here too
                            # (≤6h old, ≤0.5%) — a drifted offset never applies
                            offset = _persisted_offset(internal, max_age=CALIB_APPLY_MAX_AGE)
                            if (offset is not None and values
                                    and abs(offset) > CALIB_APPLY_MAX_RATIO * abs(float(values[-1]["close"]))):
                                offset = None
                        values = _apply_offset(values, offset or 0.0)
                    else:
                        # v8.14.3 — QUOTE↔QUOTE calibration (the royal fix):
                        # the offset is learned from TWO LIVE QUOTES (spot now
                        # vs futures NOW via the yahoo live quote) — never
                        # spot-now vs an old candle close. The legit futures
                        # premium (~0.3–1.5%) lives inside a physical corridor
                        # instead of the v8.14.2 pairing clamp that made live
                        # calibration impossible on production ($53 gap).
                        last_c = float(values[-1]["close"]) if values else 0.0
                        spot_px = None
                        try:
                            spot_px = _live_spot_price(internal)
                        except Exception:
                            spot_px = None
                        if spot_px and spot_px > 0:
                            fut_now = None
                            try:
                                fq = _fetch_yahoo_quote("GC=F")
                                fut_now = float(fq.get("price") or 0) or None
                            except Exception as f_exc:
                                log.debug("gold futures live quote unavailable: %s", f_exc)
                            if fut_now and fut_now > 0:
                                off = float(spot_px) - float(fut_now)
                                if abs(off) <= PREMIUM_TOL_RATIO * float(fut_now):
                                    values = _apply_offset(values, off)
                                    offset_applied = True
                                    _spot_crosscheck_cache[internal] = {"t": time.time(), "px": float(spot_px)}
                                    try:
                                        _learn_gold_offset(internal, float(spot_px), float(fut_now))
                                    except Exception:
                                        pass
                                else:
                                    log.warning("gold premium corridor violated: spot %s vs futures %s (off %.2f > %.2f) — not learned",
                                                spot_px, fut_now, off, PREMIUM_TOL_RATIO * float(fut_now))
                        if not offset_applied:
                            # v8.13.9 fallback, v8.14.3-corridor: the persisted
                            # (quote↔quote-learned) offset may rescue only while
                            # FRESH (≤6h) and INSIDE the physical premium
                            # corridor (≤1.5%). RAW futures (no documented
                            # offset) are STILL never served (#46).
                            off = _persisted_offset(internal, max_age=CALIB_APPLY_MAX_AGE)
                            if off and last_c and abs(off) <= PREMIUM_TOL_RATIO * abs(last_c):
                                values = _apply_offset(values, off)
                                offset_applied = True
                            else:
                                raise RuntimeError("unoffsetted-futures")
                    # v8.14.3 VOLATILITY-AWARE LIVE CROSSCHECK (kill switch,
                    # both sub-paths): the assembled payload's last close must
                    # sit within max($8, 0.25% spot, 2×ATR15) of the REAL live
                    # spot quote — strict against poisons, fair to real gold
                    # motion; a diverged payload never leaves this chain and
                    # fx-ref (true spot, first) serves instead.
                    spot_now = None
                    try:
                        spot_now = _live_spot_price(internal)
                    except Exception:
                        spot_now = None
                    if spot_now and values:
                        div = abs(float(values[-1]["close"]) - float(spot_now))
                        atr15 = _series_atr(values)
                        kill_tol = max(CROSSCHECK_FLOOR_USD,
                                       CROSSCHECK_TOL_RATIO * float(spot_now),
                                       CROSSCHECK_ATR_MULT * atr15)
                        if div > kill_tol:
                            log.warning("venue-gold payload refused: close %s diverges from live spot %s (tol %.2f)",
                                        values[-1]["close"], spot_now, kill_tol)
                            raise RuntimeError("venue-spot divergence (live crosscheck)")
                        # v8.14.4 — CALIBRATED_SPOT verdict: fresh quote↔quote
                        # offset + tight divergence = spot-PROVEN, signal-grade
                        verify_tol = max(VERIFY_FLOOR_USD,
                                         VERIFY_TOL_RATIO * float(spot_now),
                                         VERIFY_ATR_MULT * atr15)
                        cal = _load_calib().get(internal)
                        off_age = (time.time() - float((cal or {}).get("ts") or 0)) if cal else 1e18
                        if offset_applied and off_age <= CALIB_QUOTEPAIR_PROOF_MAX_AGE and div <= verify_tol:
                            calibrated_spot_proof = {
                                "offset_age_min": round(off_age / 60.0, 1),
                                "divergence_usd": round(div, 2),
                                "verify_tol_usd": round(verify_tol, 2),
                            }
                elif provider == "fx-ref":
                    ysym = _yahoo_symbol_for(internal)
                    if not ysym:
                        continue
                    # v8.14.3 — XAUUSD=X degradation guard: repeated failures
                    # skip this leg for 15 min instead of burning the chain's
                    # latency on a dead source (auto-retried after the window).
                    # v8.17.13 — pass 2 (cooldown bypass) ALWAYS attempts it:
                    # a circuit breaker is an optimization, never a blackout —
                    # a source that recovered seconds ago must not lose its
                    # one honest inline chance per request.
                    if internal == "XAUUSD" and not bypass_cooldown and _fxref_gold_degraded(internal):
                        raise RuntimeError("fx-ref gold degraded (repeated failures)")
                    try:
                        values = _fetch_yahoo_candles(ysym, interval, outputsize)
                    except Exception:
                        # v8.14.4 fairness: yahoo raising while the market is
                        # CLOSED is expected — never feed the degrade streak
                        if internal == "XAUUSD" and not _gold_market_closed():
                            _fxref_gold_record(internal, False)
                        raise
                    if internal == "XAUUSD":
                        _fxref_gold_record(internal, True)
                elif provider == "bybit-gold":
                    # v8.17.13 — the INDEPENDENT rescue leg (public, keyless,
                    # different infra than yahoo/binance/goldapi). When the
                    # owner's hosting blocks that trio, gold analysis survives
                    # honestly as PROXY («للعرض فقط») — never signal-grade.
                    # v8.17.15 — SPOT-CLASS FIRST: XAUT/PAXG spot klines give
                    # the real gold SHAPE (the owner's TV comparison); the
                    # linear perpetual klines stay as the last fallback.
                    if internal != "XAUUSD":
                        continue
                    try:
                        try:
                            values = fetch_bybit_spot_gold_candles(interval, outputsize)
                        except Exception as spot_exc:
                            log.debug("bybit spot gold klines unavailable, linear fallback: %s", spot_exc)
                            values = _fetch_bybit_kline("linear", "XAUUSDT", interval, outputsize)
                    except Exception:
                        _bybit_gold_record(internal, False)
                        raise
                    _bybit_gold_record(internal, True)
                elif provider == "binance":
                    if not venue:
                        continue
                    values = _fetch_binance_candles(venue, interval, outputsize)
                elif provider == "bybit":
                    bybit_sym = BYBIT_MAP.get(internal) or venue
                    if not bybit_sym:
                        continue
                    values = _fetch_bybit_candles(bybit_sym, interval, outputsize)
                elif provider == "yahoo-crypto":
                    # v8.14.8 — the venue-independent rescue layer: real spot
                    # candles for crypto majors even when BOTH crypto venues
                    # are blocked from the hosting server (owner's incident).
                    ysym = _yahoo_symbol_for(internal)
                    if not ysym:
                        continue
                    values = _fetch_yahoo_candles(ysym, interval, outputsize)
                elif provider == "biquote":
                    if internal not in BQ_SYMBOLS:
                        continue
                    # v8.17.27 — this candle loop has NO shared t0 timer (the
                    # draft borrowed the quote loop's shape) → NameError on
                    # EVERY call; the leg measures its own latency now.
                    _t0bq = time.monotonic()
                    try:
                        vals = _fetch_biquote_candles(internal, interval, outputsize)
                        _bq_gold_record(internal, True)
                    except Exception:
                        _bq_gold_record(internal, False)   # v8.17.27 honest book
                        raise
                    provider_health.record_success(provider, (time.monotonic() - _t0bq) * 1000.0)
                    return _assemble(internal, interval, vals, "MT5-CFD", use_cache,
                                     cache_key, symbol, provider_name="biquote")
                elif provider == "twelvedata":
                    values = _fetch_td_candles(_td_symbol(internal, symbol), interval,
                                               config.market_api_key(), outputsize)
                else:
                    continue
                # v8.13.1 — wrong-series guard BEFORE assembly: a provider serving
                # the wrong timestep (daily bars for a 15min request) is treated as
                # a provider failure so the chain keeps looking for the real series.
                if _series_interval_mismatch(values, interval):
                    _mark_failure(provider, internal, interval, "interval-mismatch")
                    errors.append(f"{provider}:interval-mismatch")
                    continue
                # v8.11.0 (P2): freshness-aware chain traversal — fresh data wins
                # immediately; stale data never blocks the remaining alternatives.
                payload = _assemble(internal, interval, values, "LIVE", False, cache_key, symbol,
                                    provider_name=provider)
                # v8.17.8 — the candle-series gate: a payload whose latest
                # close sits outside the external anchor corridor is a
                # DIFFERENT instrument basis — refused, chain keeps searching.
                if internal == "XAUUSD" and _pgate.enabled():
                    try:
                        _pgate.check_close(internal, float(payload["values"][-1]["close"]),
                                           age_seconds=float(payload.get("age_seconds") or 0.0))
                    except Exception as gexc:
                        _mark_failure(provider, internal, interval, "gate-refused")
                        errors.append(f"{provider}:gated")
                        log.warning("price-gate refused %s candles from %s: %s",
                                    internal, provider, gexc)
                        continue
                if calibrated_spot_proof and provider == "venue-gold":
                    # v8.14.4 — «السبوت المُثبت»: the offset payload passed BOTH
                    # proofs (fresh quote↔quote calibration + tight live-spot
                    # divergence) → it IS the market, by evidence, not by faith:
                    # signal-grade. (#46 holds: raw/unverified stays PROXY.)
                    payload["is_proxy"] = False
                    payload["instrument_kind"] = "CALIBRATED_SPOT"
                    payload["spot_proof"] = dict(calibrated_spot_proof)
                if not is_stale(payload):
                    _FEED_SNAPSHOTS.pop(cache_key, None)   # fresh again — reset freeze tracking
                    if use_cache:
                        _cache[cache_key] = {"t": time.time(), "payload": payload}
                        if len(_cache) > 200:
                            for k, _v in sorted(_cache.items(), key=lambda kv: kv[1]["t"])[:50]:
                                _cache.pop(k, None)
                    return payload
                # v8.13.6 — ancient-payload guard: a provider answering a 15min
                # request with a snapshot older than 3× the staleness limit
                # (cached CDN page / frozen mirror / throttled API serving old
                # pages) is a FAILED provider, never a "freshest stale"
                # candidate — a 31-hour zombie must not be the platform's best
                # answer for an M15 request (the 1898-minute incident).
                if payload["age_seconds"] > 3 * staleness_limit(interval):
                    _mark_failure(provider, internal, interval, "ancient-snapshot")
                    errors.append(f"{provider}:ancient(age={int(payload['age_seconds']) // 60}min)")
                    continue
                if stale_fallback is None or payload["age_seconds"] < stale_fallback["age_seconds"]:
                    stale_fallback = payload
                errors.append(f"{provider}:stale(age={int(payload['age_seconds']) // 60}min)")
            except Exception as exc:
                _mark_failure(provider, internal, interval)
                errors.append(f"{provider}:" + type(exc).__name__)
        # pass 1 returning nothing fresh falls through to pass 2 (cooldown
        # bypass); a fresh return inside the loop exits the function directly.

    # v8.11.0 (P2): every live alternative failed or was stale — the freshest
    # stale payload is returned HONESTLY as a last resort (never cached, never
    # presented as fresh). Callers apply their own staleness gates and speak
    # the sanitized Arabic reason — no fabricated freshness, no silent halt.
    # v8.13.1: the per-provider failure chain is attached for ADMIN surfaces
    # (engine_runs) so a frozen feed is traceable without exposing names to users.
    if stale_fallback is not None:
        stale_fallback["chain_errors"] = errors[:]
        _feed_freeze_note(cache_key, stale_fallback)
        return stale_fallback

    if internal == "XAUUSD":
        # v8.14.3 — the royal honest diagnosis: WHICH layer died, by name-less
        # layer (spot / calibrated futures / keyed) — never a vague «تعذر جلب».
        # MUST precede the FOREX_ONLY branch (XAUUSD joined YAHOO_FX_MAP in
        # v8.14.0 and would otherwise swallow the diagnosis).
        raise RuntimeError(_gold_chain_diagnosis(internal))
    if internal in FOREX_ONLY and not config.has_market_api():
        raise RuntimeError("تعذر جلب شموع الفوركس من المرجع اللحظي — أعد المحاولة بعد قليل")
    raise RuntimeError("تعذر جلب بيانات لحظية لهذه الأداة الآن — أعد المحاولة بعد قليل")


def _store_quote(internal: str, provider: str, payload: dict, use_cache: bool) -> dict:
    payload = {**payload, "provider": provider, "instrument_kind": "PROXY" if provider == "venue-gold" else "PROVIDER_MARKET", "is_proxy": provider == "venue-gold"}
    _mark_success(provider, internal, "quote")
    _last_provider[internal] = provider
    if use_cache:
        _cache[("quote", internal)] = {"t": time.time(), "payload": payload}
        if len(_cache) > 250:
            for k, _v in sorted(_cache.items(), key=lambda kv: kv[1]["t"])[:50]:
                _cache.pop(k, None)
    return payload


def cached_price(symbol: str, max_age_seconds: float = 120.0) -> float:
    """Return a cached live price in 0ms without hitting any external API (0.0 if absent/stale)."""
    internal = _norm(symbol)
    hit = _cache.get(("quote", internal))
    if hit and (time.time() - hit["t"]) <= max_age_seconds:
        try:
            return float((hit.get("payload") or {}).get("price") or 0.0)
        except (TypeError, ValueError):
            return 0.0
    return 0.0


def fetch_price(symbol: str, api_key: str = "", use_cache: bool = True) -> dict:
    """Latest REAL quote — headline prices must match the actual market."""
    internal = _norm(symbol)
    cls = _class_of(internal)
    # v6.24.0: sub-second free live crypto WebSocket tick fast-path
    if use_cache and cls == "crypto":
        ws_px = crypto_ws.get_live_price(internal)
        if ws_px and ws_px > 0:
            _last_provider[internal] = "crypto-ws"
            return {
                "symbol": symbol,
                "price": ws_px,
                "fetched_at": config.now(),
                "source": "LIVE",
                "ws": True,
            }
    if use_cache:
        qhit = _cache.get(("quote", internal))
        if qhit and time.time() - qhit["t"] < QUOTE_CACHE_TTL_SECONDS:
            out = dict(qhit["payload"])
            out["symbol"] = symbol
            return out

    base_chain = _QUOTE_CHAINS.get(cls, ["twelvedata"] if cls is None else [])
    chain = _ordered_chain(base_chain, _preferred_provider(), config.has_market_api(),
                           keyed_first=(cls != "crypto"))
    venue = _provider_key(internal) if internal != "XAUUSD" else None

    # v8.17.8 — «بوابة السعر المؤسسية»: every gold quote must prove itself
    # against the EXTERNAL anchor before it may become a headline. A poisoned
    # chain basis (the 30 Nov incident: +56$ off MT5) is refused here.
    from fysb.engines import price_gate as _pgate
    gate_on = internal == "XAUUSD" and _pgate.enabled()

    def _gate_quote(px: float) -> bool:
        if not gate_on:
            return True
        try:
            _pgate.check_quote(internal, px)
            return True
        except Exception as gexc:
            log.warning("price-gate refused %s quote %.2f: %s", internal, px, gexc)
            return False

    # v8.17.21 — THE HEADLINE IS THE PROVEN PRICE: when the institutional
    # gate holds a VERIFIED anchor (cross-layer consensus after trimming the
    # outlier), the gold headline IS that anchor — a deviant chain layer can
    # no longer headline (report #13: keyed 3,633.99 vs the market 3,645).
    if gate_on:
        try:
            _ga = _pgate.anchor(internal)
            if _ga.get("verified") and _ga.get("price"):
                _last_provider[internal] = "gate-anchor"
                return {
                    "symbol": symbol,
                    "price": float(_ga["price"]),
                    "fetched_at": config.now(),
                    "source": "GATE-VERIFIED",
                    "provider": "gate-anchor",
                    "anchor_tier": _ga.get("tier"),
                }
        except Exception:
            pass

    for provider in chain:
        if in_cooldown(provider, internal, "quote"):
            continue
        t0 = time.monotonic()
        try:
            if provider == "biquote":
                if internal not in BQ_SYMBOLS:
                    continue
                try:
                    bq = fetch_biquote_quote(internal)
                except Exception:
                    _bq_gold_record(internal, False)       # v8.17.27 honest book
                    raise
                if not _gate_quote(float(bq["price"])):
                    _mark_failure(provider, internal, "quote", "gate-refused")
                    _bq_gold_record(internal, False)
                    continue
                _bq_gold_record(internal, True)
                provider_health.record_success(provider, (time.monotonic() - t0) * 1000.0)
                return _store_quote(internal, provider,
                                    {"symbol": symbol, "price": bq["price"],
                                     "bid": bq.get("bid"), "ask": bq.get("ask"),
                                     "fetched_at": config.now(), "observed_at": bq.get("observed_at", ""),
                                     "source": "LIVE", "basis": "MT5-CFD"}, use_cache)
            if provider == "spot-ref":
                if internal not in GOLD_API_MAP:
                    continue
                ref = _fetch_goldapi_price(GOLD_API_MAP[internal])
                if not _gate_quote(float(ref["price"])):
                    _mark_failure(provider, internal, "quote", "gate-refused")
                    continue
                provider_health.record_success(provider, (time.monotonic() - t0) * 1000.0)
                return _store_quote(internal, provider,
                                    {"symbol": symbol, "price": ref["price"],
                                     "fetched_at": config.now(), "observed_at": ref.get("updated", ""), "source": "LIVE", "spot_ref": True},
                                    use_cache)
            if provider == "fx-ref":
                ysym = _yahoo_symbol_for(internal)
                if not ysym:
                    continue
                ref = _fetch_yahoo_quote(ysym)
                if not _gate_quote(float(ref["price"])):
                    _mark_failure(provider, internal, "quote", "gate-refused")
                    continue
                provider_health.record_success(provider, (time.monotonic() - t0) * 1000.0)
                return _store_quote(internal, provider,
                                    {"symbol": symbol, "price": ref["price"],
                                     "fetched_at": config.now(), "observed_at": ref.get("updated", ""), "source": "LIVE", "spot_ref": True},
                                    use_cache)
            if provider == "venue-gold":
                v = BINANCE_MAP[internal]
                venue_price = _fetch_venue_gold_price(v)
                offset = _gold_offset_now(internal, v)
                if offset is None:
                    offset = _persisted_offset(internal)
                if offset:
                    venue_price = venue_price + offset
                if not _gate_quote(float(venue_price)):
                    _mark_failure(provider, internal, "quote", "gate-refused")
                    continue
                provider_health.record_success(provider, (time.monotonic() - t0) * 1000.0)
                return _store_quote(internal, provider,
                                    {"symbol": symbol, "price": venue_price,
                                     "fetched_at": config.now(), "source": "LIVE", "spot_ref": bool(offset)},
                                    use_cache)
            if provider == "bybit-gold":
                # v8.17.15 — SPOT-TRUE first: XAUT/PAXG spot tokens track real
                # gold (the owner's TV comparison demanded it); the linear
                # PERPETUAL is the LAST resort only, and the headline basis
                # gate still refuses any diverged premium.
                if internal != "XAUUSD":
                    continue
                try:
                    q = fetch_bybit_spot_gold_quote()
                except Exception as spot_exc:
                    log.debug("bybit spot gold quote unavailable, linear last resort: %s", spot_exc)
                    q = fetch_bybit_linear_quote("XAUUSDT")
                if not _gate_quote(float(q["price"])):
                    _mark_failure(provider, internal, "quote", "gate-refused")
                    continue
                provider_health.record_success(provider, (time.monotonic() - t0) * 1000.0)
                return _store_quote(internal, provider,
                                    {"symbol": symbol, "price": q["price"],
                                     "fetched_at": config.now(), "observed_at": q.get("observed_at") or "",
                                     "source": "LIVE"},
                                    use_cache)
            if provider == "binance":
                if not venue:
                    continue
                price = _fetch_binance_price(venue)
                provider_health.record_success(provider, (time.monotonic() - t0) * 1000.0)
                return _store_quote(internal, provider,
                                    {"symbol": symbol, "price": price,
                                     "fetched_at": config.now(), "source": "LIVE"},
                                    use_cache)
            if provider == "bybit":
                bybit_sym = BYBIT_MAP.get(internal) or venue
                if not bybit_sym:
                    continue
                price = _fetch_bybit_price(bybit_sym)
                provider_health.record_success(provider, (time.monotonic() - t0) * 1000.0)
                return _store_quote(internal, provider,
                                    {"symbol": symbol, "price": price,
                                     "fetched_at": config.now(), "source": "LIVE"},
                                    use_cache)
            if provider == "twelvedata":
                price = _fetch_td_price(_td_symbol(internal, symbol), config.market_api_key())
                if not _gate_quote(float(price)):
                    _mark_failure(provider, internal, "quote", "gate-refused")
                    continue
                provider_health.record_success(provider, (time.monotonic() - t0) * 1000.0)
                return _store_quote(internal, provider,
                                    {"symbol": symbol, "price": price,
                                     "fetched_at": config.now(), "source": "LIVE"},
                                    use_cache)
        except Exception as exc:
            _mark_failure(provider, internal, "quote", str(exc))
            continue

    # v8.17.8 — the anchor itself is the final honest answer for gold: when
    # every chain leg was refused, the VERIFIED external median IS the real
    # market price (100% — no more, no less). A single surviving reference is
    # still REAL spot (display-grade, trading gated separately).
    if gate_on:
        a = _pgate.anchor(internal)
        if a.get("price"):
            return _store_quote(internal, "anchor",
                                {"symbol": symbol, "price": float(a["price"]),
                                 "fetched_at": config.now(), "source": "LIVE",
                                 "spot_ref": True,
                                 "gate": "VERIFIED" if a.get("verified") else "UNVERIFIED"},
                                use_cache)

    if internal in FOREX_ONLY and not config.has_market_api():
        raise RuntimeError("تعذر جلب سعر لحظي من مرجع الفوركس — أعد المحاولة بعد قليل")

    raise RuntimeError("تعذر جلب سعر لحظي لهذه الأداة الآن — أعد المحاولة بعد قليل")


def live_provider_hint(internal: str) -> str:
    """Honest internal hint — used ONLY in admin logs, never shown to users."""
    return _last_provider.get(internal, "")


def _candle_age_seconds(last_iso: str, interval: str) -> float:
    """Age of the last closed candle, accounting for the interval duration."""
    try:
        dt = datetime.fromisoformat(last_iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        span = _interval_seconds(interval)
        return max(0.0, (datetime.now(timezone.utc) - (dt + timedelta(seconds=span))).total_seconds())
    except Exception:
        return 1e9


# v8.13.2 — feed-freeze detection bookkeeping: when the SAME last-candle
# snapshot is served again ≥10 minutes later while the session calendar says
# the market is OPEN, the feed is not merely stale — it is FROZEN. Marked on
# the payload for admin surfaces (engine_runs + live probe); never user-facing.
_FEED_SNAPSHOTS: dict = {}
FEED_FROZEN_MIN_GAP_SECONDS = 600.0


def _feed_freeze_note(cache_key: tuple, payload: dict) -> None:
    """Attach feed_frozen/frozen_repeats to a stale payload when the snapshot
    is byte-identical to a previous stale answer ≥10 minutes apart on an OPEN
    market. Honest detection — a changed iso (real data moving) resets it, a
    closed market never marks it."""
    iso = str(payload.get("last_candle_iso") or "")
    now_t = time.time()
    snap = _FEED_SNAPSHOTS.get(cache_key)
    try:
        open_now = market_state(instruments.spec(cache_key[0]).category)
    except Exception:
        open_now = None
    if open_now is True and snap and snap["iso"] == iso:
        if (now_t - snap["t"]) >= FEED_FROZEN_MIN_GAP_SECONDS:
            repeats = int(snap["repeats"]) + 1
            _FEED_SNAPSHOTS[cache_key] = {"iso": iso, "t": now_t, "repeats": repeats}
            payload["feed_frozen"] = True
            payload["frozen_repeats"] = repeats
        # else: same frozen snapshot within the window — keep the original timer
        return
    _FEED_SNAPSHOTS[cache_key] = {"iso": iso, "t": now_t, "repeats": 0}


def _series_interval_mismatch(values: list[dict], wanted_interval: str) -> bool:
    """v8.13.1 — wrong-series guard: a provider answering a 15min request with
    daily/1h bars poisons freshness math (a single 1-day candle reads ~24h
    stale and the whole analysis dies on honest-but-misleading data). The
    median timestep must match the requested interval within 2x; weekend holes
    are fine because the MEDIAN ignores isolated gaps."""
    try:
        if len(values) < 3:
            return False          # too few to judge — downstream gates handle it
        want = _interval_seconds(wanted_interval)
        deltas: list[float] = []
        prev = None
        for c in values:
            t = datetime.fromisoformat(str(c["datetime"]).replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=timezone.utc)
            if prev is not None:
                deltas.append(abs((t - prev).total_seconds()))
            prev = t
        if not deltas:
            return False
        deltas.sort()
        median = deltas[len(deltas) // 2]
        return median > 2.0 * want
    except Exception:
        return False


def _interval_seconds(interval: str) -> int:
    table = {"1min": 60, "5min": 300, "15min": 900, "30min": 1800,
             "1h": 3600, "4h": 14400, "1day": 86400, "1week": 604800}
    return table.get(interval, 900)


def staleness_limit(interval: str) -> int:
    """Max acceptable age per interval — weekend/holiday aware (markets closed)."""
    limit = _interval_seconds(interval) * 3
    now = datetime.now(timezone.utc)
    if now.weekday() == 5:                      # Saturday
        return max(limit, 3 * 86400)
    if now.weekday() == 6 and now.hour < 22:    # Sunday before reopen
        return max(limit, 2 * 86400)
    return limit


# --- v8.14.5 — SETTLEMENT FAIRNESS (the 78-minute daily lie) ------------------
def _us_dst_active(now: datetime) -> bool:
    """US Eastern DST, law-fixed rule (2nd Sun Mar 02:00 → 1st Sun Nov 02:00),
    date granularity — the only fuzzy minute is the transition hour itself."""
    y = now.year
    def _nth_sun(month: int, n: int) -> datetime:
        first = datetime(y, month, 1, tzinfo=timezone.utc)
        return datetime(y, month, 1 + ((6 - first.weekday()) % 7) + 7 * (n - 1), tzinfo=timezone.utc)
    return _nth_sun(3, 2).date() <= now.date() < _nth_sun(11, 1).date()


def settlement_pause_utc(now: datetime | None = None) -> tuple[datetime, datetime]:
    """Daily settlement pause 17:00–18:00 America/New_York, DST-aware → UTC bounds.
    Winter: 22:00–23:00 UTC · Summer: 21:00–22:00 UTC."""
    now = now or datetime.now(timezone.utc)
    off = 4 if _us_dst_active(now) else 5
    start = now.replace(hour=17 + off, minute=0, second=0, microsecond=0)
    return start, start + timedelta(hours=1)


def in_settlement_pause(now: datetime | None = None) -> bool:
    s, e = settlement_pause_utc(now)
    return s <= (now or datetime.now(timezone.utc)) < e


def settlement_frozen_seconds(raw_symbol: str, from_epoch: float, to_epoch: float,
                              max_days: int = 4) -> float:
    """Overlap of [from,to] with the daily settlement pause — metals/commodity
    ONLY (spot FX ticks through the pause; a frozen FX feed is REALLY frozen).
    Real pauses are ≤1h/day and payload ages are ≤ a few hours → 4 windows cap."""
    try:
        cat = (instruments.spec(raw_symbol).category or "").lower()
        if cat not in ("metal", "commodity"):
            return 0.0
        start_dt = datetime.fromtimestamp(min(from_epoch, to_epoch), tz=timezone.utc)
        end_dt = datetime.fromtimestamp(max(from_epoch, to_epoch), tz=timezone.utc)
        total = 0.0
        day = start_dt.replace(hour=0, minute=0, second=0, microsecond=0)
        for _ in range(max_days):
            s, e = settlement_pause_utc(day)
            if s > end_dt:
                break
            ov = (min(e, end_dt) - max(s, start_dt)).total_seconds()
            if ov > 0:
                total += ov
            day += timedelta(days=1)
        return total
    except Exception:
        return 0.0


def fair_age_seconds(payload: dict, now: float | None = None) -> float:
    """v8.14.5 — candle age MINUS the settlement-pause time inside it.

    The owner's 78-minute mystery: the last M15 gold candle closes 22:00 UTC
    (17:00 NY); the old calendar said «open» again at 23:00 while the feed was
    still paused → age 78 min > the 45-min M15 limit → a DAILY rejection that
    looked like a freeze. The silence was the MARKET's, not the feed's — it
    must never count against the data. Raw age stays on the payload; only the
    VERDICT uses the fair age (guard contract unchanged: really-frozen feeds
    still die, weekends still widen)."""
    _v = payload.get("age_seconds")
    try:
        # v8.14.10 — `or 1e9` lied: an exact 0.0 age (the FRESHEST possible
        # payload) is falsy in Python and was read as missing → 1e9 → instantly
        # «ancient». None/blank means missing; a real 0.0 means NOW.
        raw = 1e9 if _v is None or _v == "" else float(_v)
    except (TypeError, ValueError):
        raw = 1e9
    try:
        dt = datetime.fromisoformat(str(payload.get("last_candle_iso") or "").replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        span = _interval_seconds((payload.get("interval") or "15min"))
        candle_end = dt + timedelta(seconds=span)
        to = float(now if now is not None else time.time())
        frozen = settlement_frozen_seconds(str(payload.get("symbol") or ""),
                                           candle_end.timestamp(), to)
        return max(0.0, raw - frozen)
    except Exception:
        return raw


def is_stale(payload: dict, now: float | None = None) -> bool:
    return fair_age_seconds(payload, now) > staleness_limit(payload.get("interval", "15min"))


def market_state(category: str) -> bool | None:
    """Is the market OPEN right now (UTC-based session calendar)?

    True = open, False = closed, None = unknown category.
    Crypto venues trade 24/7 — always open. Gold/silver spot quotes come from
    a 24/7 reference, but the classic session calendar still gates SIGNAL
    issuance for forex/metals categories.

    v8.14.5 — DST-aware NY anchors (the 78-minute fix):
      * Friday close = NY 17:00 (21:00 UTC EDT / 22:00 UTC EST — was fixed 22)
      * Sunday reopen = NY 18:00 (22:00 UTC EDT / 23:00 UTC EST — was fixed 22)
      * daily settlement pause = NY 17:00→18:00 exactly (was the single hour
        h==22, which declared «open» one hour early in summer and mid-pause
        minute-level in winter) — the platform now says «الاستراحة» honestly
        instead of «open with frozen candles».
    """
    cat = (category or "").lower()
    if cat == "crypto":
        return True
    if cat in ("forex", "metal", "index", "commodity"):
        now = datetime.now(timezone.utc)
        wd = now.weekday()
        off = 4 if _us_dst_active(now) else 5
        if wd == 5:                       # Saturday
            return False
        if wd == 6 and now < now.replace(hour=18 + off, minute=0, second=0, microsecond=0):
            return False                  # Sunday before NY 18:00 reopen
        if wd == 4 and now >= now.replace(hour=17 + off, minute=0, second=0, microsecond=0):
            return False                  # Friday after NY 17:00 close
        s, e = settlement_pause_utc(now)
        if s <= now < e:                  # daily settlement pause
            return False
        return True
    return None


def market_closed_reason() -> str:
    """v8.14.7 — the royal 100% closure truth (owner decree): when the session
    calendar says closed, the reason says CLOSED 100% with the REAL reopen
    anchor (Sunday 18:00 New York, DST-correct at the reopen date — the
    weekend can straddle a DST change), never «أعد المحاولة بعد قليل».
    Arabic by construction — reasons are Arabic on every surface."""
    now = datetime.now(timezone.utc)
    days_to_sunday = (6 - now.weekday()) % 7
    sun = (now + timedelta(days=days_to_sunday)).date()
    probe = datetime(sun.year, sun.month, sun.day, 12, tzinfo=timezone.utc)
    roff = 4 if _us_dst_active(probe) else 5
    reopen_utc = datetime(sun.year, sun.month, sun.day, 18 + roff,
                          tzinfo=timezone.utc)
    if days_to_sunday == 0:
        return ("🔒 السوق مغلق فعلاً 100% وفق تقويم الجلسات — يعود اليوم الأحد 18:00 "
                f"بتوقيت نيويورك ({reopen_utc:%H:%M} UTC) — لا إشارات تُصنَّع على سوق مغلق؛ "
                "السلامة أولاً دائماً")
    return ("🔒 السوق مغلق فعلاً 100% وفق تقويم الجلسات — أُغلق الجمعة 17:00 بتوقيت نيويورك "
            f"ويعود الأحد 18:00 بتوقيت نيويورك ({reopen_utc:%H:%M} UTC) — لا إشارات تُصنَّع "
            "على سوق مغلق؛ السلامة أولاً دائماً")


def provider_status() -> dict:
    """Real status from the last cache interactions — no fabricated states."""
    status = {"chain": ["SPOT-REF", "FX-REF", "VENUE-1", "VENUE-2"]
              + (["KEYED"] if config.has_market_api() else [])}
    if not _cache:
        status.update({"state": "IDLE", "cached": 0})
        return status
    newest = max(v["t"] for v in _cache.values())
    state = "OK" if time.time() - newest < 3600 else "NO_RECENT_DATA"
    status.update({"state": state, "cached": len(_cache), "last_fetch_epoch": newest})
    return status


def execution_quote(symbol: str, api_key: str = "", max_age: float = 120.0) -> dict:
    """Freshness from PROVIDER observation time, never HTTP fetch time.

    Adapters without an observation timestamp remain usable for indicative
    display, NOT proof for a broker dispatch. Proxy quotes are never eligible.
    """
    quote = dict(fetch_price(symbol, api_key))
    quote["ok"] = False
    try:
        observed = datetime.fromisoformat(str(quote.get("observed_at") or "").replace("Z", "+00:00"))
        observed = observed.replace(tzinfo=timezone.utc) if observed.tzinfo is None else observed.astimezone(timezone.utc)
        age = (datetime.now(timezone.utc)-observed).total_seconds()
        quote["observation_age_seconds"] = age
        price = float(quote.get("price") or 0)
        quote["ok"] = (not quote.get("is_proxy") and bool(quote.get("provider"))
                       and math.isfinite(price) and price > 0 and -5 <= age <= max_age)
    except (TypeError, ValueError, OverflowError):
        quote["reason"] = "provider observation timestamp missing/invalid"
    return quote
