"""
chart_data.py - price data for the interactive chart page (/chart/<ticker>).

Why a separate cache: stocks_daily / universe_prices only go back ~3 years and are
spliced together from several auto-adjusted downloads. The chart needs a long
history (MA200 on weekly/monthly bars, 5+ years) with ONE consistent split/dividend
adjustment, so it keeps its own daily bars in `chart_bars` (+ `chart_meta`).

Rules
  * First request for a ticker downloads the full auto-adjusted daily history from
    Yahoo (yfinance, period="max").
  * Later requests re-download only the last REFRESH_OVERLAP_DAYS days when the cache
    is stale (see is_stale). If an overlapping stored close moved by more than
    ADJ_DRIFT_PCT, Yahoo re-adjusted the history (dividend / split) and the whole
    history is downloaded again - same rule as rotation.py.
  * Weekly / monthly bars are rolled up from the cached daily bars, so every timeframe
    uses the same adjustment. A weekly / monthly bar is stamped with its FIRST trading
    day (a stored drawing point on any day of that week falls on that bar).
  * Timestamps are milliseconds at 00:00 UTC of the session date (the page shows the
    chart in UTC, so the date never shifts with the viewer's time zone).

  * Drawings (trendlines etc.) are stored per ticker as {timestamp, value} points in
    `chart_drawings`, so they show on every timeframe. When a full re-download changes
    the adjustment (split / dividend), their prices are rescaled with the bars
    (rescale_points) and stay on the candles they were drawn on.

Tested by scripts/test_chart.py (throw-away database, no network access).

CLI:  python chart_data.py AAPL [day|week|month]
"""
from __future__ import annotations

import bisect
import json
import math
import re
import sqlite3
import threading
from datetime import datetime, timedelta, timezone, time as dtime

from db_setup import get_connection

REFRESH_OVERLAP_DAYS = 20       # calendar days re-downloaded on an incremental refresh
ADJ_DRIFT_PCT = 0.3             # stored vs new close differ more than this -> full re-download
OPEN_MARKET_TTL_MIN = 15        # US session: refresh at most every 15 min (Yahoo is ~15 min delayed)
NON_US_TTL_MIN = 60             # tickers with an exchange suffix (.HK, .L, ...) - simple TTL
POST_CLOSE = dtime(16, 20)      # ET: daily bar treated as final after this
PERIODS = ("day", "week", "month")
# Overlay names the page may store: KLineChart built-ins + the page's own ("rectangle", "textNote")
DRAWING_TOOLS = {
    "segment", "rayLine", "straightLine", "horizontalStraightLine", "horizontalRayLine",
    "horizontalSegment", "verticalStraightLine", "verticalRayLine", "verticalSegment",
    "parallelStraightLine", "priceChannelLine", "priceLine", "fibonacciLine", "brush",
    "simpleAnnotation", "simpleTag", "rectangle", "textNote", "priceRange",
}
MAX_POINTS = 5000               # per drawing (the freehand brush stores many)
MAX_JSON = 20000                # characters of styles / extend_data / settings JSON
SETTINGS_KEYS = {"page"}
MAX_SCRIPT = 200000             # characters of one Pine script
TICKER_RE = re.compile(r"^[A-Z0-9^][A-Z0-9.\-=^]{0,14}$")

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


class ChartDataError(Exception):
    """kind: 'invalid' (bad symbol format), 'not_found' (Yahoo has no data), 'conflict' (name taken),
    'upstream' (Yahoo / network failure and nothing cached)."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind
        self.message = message


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def normalize_ticker(raw) -> str:
    t = str(raw or "").strip().upper()
    if not TICKER_RE.match(t):
        raise ChartDataError("invalid", f"'{raw}' is not a valid ticker symbol")
    return re.sub(r"^([A-Z]+)\.([AB])$", r"\1-\2", t)     # BRK.B -> BRK-B (Yahoo's form)


def date_to_ms(d: str) -> int:
    return int(datetime.strptime(d, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp() * 1000)


def rows_from_frame(df) -> list[dict]:
    """yfinance history() DataFrame -> [{date, open, high, low, close, volume}] ascending,
    rows without a close dropped."""
    out = []
    if df is None or len(df) == 0:
        return out
    for idx, r in df.iterrows():
        c = r.get("Close")
        if c is None or c != c:            # NaN
            continue
        def num(k):
            v = r.get(k)
            return None if v is None or v != v else float(v)
        out.append({"date": idx.strftime("%Y-%m-%d"), "open": num("Open"), "high": num("High"),
                    "low": num("Low"), "close": float(c), "volume": num("Volume") or 0.0})
    out.sort(key=lambda x: x["date"])
    return out


def overlap_drift(stored: dict, fresh: list[dict], skip_last: bool = True) -> float:
    """Largest % difference between stored and freshly downloaded closes on the dates
    both have. The newest fresh bar is skipped by default (it may be today's
    still-forming bar, which legitimately changes)."""
    rows = fresh[:-1] if skip_last and fresh else fresh
    worst = 0.0
    for r in rows:
        old = stored.get(r["date"])
        if old and old > 0:
            worst = max(worst, abs(r["close"] - old) / old * 100)
    return worst


def rescale_points(points: list[dict], old: dict, new: dict) -> list[dict]:
    """Move drawing prices to a new split / dividend adjustment: each value is multiplied
    by new close / old close on the point's date (nearest earlier common date; the first
    one for older points). old / new: {date: close}. The newest old date is ignored, its
    bar may have been stored while still forming."""
    dates = sorted(d for d in list(sorted(old))[:-1] if old[d] and new.get(d))
    if not dates:
        return points
    stamps = [date_to_ms(d) for d in dates]
    out = []
    for p in points:
        q = dict(p)
        if q.get("value") is not None:
            ts = q.get("timestamp")
            i = len(stamps) - 1 if ts is None else max(0, bisect.bisect_right(stamps, ts) - 1)
            q["value"] = q["value"] * new[dates[i]] / old[dates[i]]
        out.append(q)
    return out


def rollup(rows: list[dict], period: str) -> list[dict]:
    """Daily rows (ascending) -> daily / weekly (ISO week) / monthly bars.
    Each rolled-up bar carries the date of its first trading day."""
    if period == "day":
        return [dict(r) for r in rows]
    if period not in PERIODS:
        raise ChartDataError("invalid", f"unknown period '{period}' (day, week, month)")
    out, key_prev = [], None
    for r in rows:
        d = datetime.strptime(r["date"], "%Y-%m-%d")
        key = d.isocalendar()[:2] if period == "week" else (d.year, d.month)
        if key != key_prev:
            out.append(dict(r))
            key_prev = key
            continue
        b = out[-1]
        highs = [x for x in (b["high"], r["high"]) if x is not None]
        lows = [x for x in (b["low"], r["low"]) if x is not None]
        b["high"] = max(highs) if highs else None
        b["low"] = min(lows) if lows else None
        b["close"] = r["close"]
        b["volume"] = (b["volume"] or 0) + (r["volume"] or 0)
    return out


def to_payload(rows: list[dict]) -> list[dict]:
    """KLineChart KLineData: {timestamp (ms), open, high, low, close, volume}. Missing
    open/high/low fall back to the close so a candle is always drawable."""
    out = []
    for r in rows:
        c = r["close"]
        o = r["open"] if r["open"] is not None else c
        h = r["high"] if r["high"] is not None else max(o, c)
        lo = r["low"] if r["low"] is not None else min(o, c)
        out.append({"timestamp": date_to_ms(r["date"]), "open": o, "high": max(h, o, c),
                    "low": min(lo, o, c), "close": c, "volume": r["volume"] or 0})
    return out


def _last_us_close(now_et: datetime) -> datetime:
    """The most recent moment (ET) a US daily bar became final (16:20 on a weekday)."""
    d = now_et
    if d.weekday() < 5 and d.time() >= POST_CLOSE:
        return d.replace(hour=POST_CLOSE.hour, minute=POST_CLOSE.minute, second=0, microsecond=0)
    d = d - timedelta(days=1)
    while d.weekday() >= 5:
        d = d - timedelta(days=1)
    return d.replace(hour=POST_CLOSE.hour, minute=POST_CLOSE.minute, second=0, microsecond=0)


def is_stale(ticker: str, last_fetch_iso: str | None, now_utc: datetime | None = None,
             last_bar: str | None = None) -> bool:
    """Whether the cached bars should be refreshed.
    US tickers: during the session after OPEN_MARKET_TTL_MIN; outside it, when the last
    download happened before the latest 16:20 ET close. Suffixed (non-US) tickers:
    simple NON_US_TTL_MIN. last_bar = newest cached date: when the latest closed session is
    missing (Yahoo sometimes serves an empty bar for hours), retry every OPEN_MARKET_TTL_MIN."""
    if not last_fetch_iso:
        return True
    from zoneinfo import ZoneInfo
    now_utc = now_utc or datetime.now(timezone.utc)
    last = datetime.fromisoformat(last_fetch_iso)
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    age_min = (now_utc - last).total_seconds() / 60
    if "." in ticker.lstrip("^") and not ticker.startswith("^"):
        return age_min > NON_US_TTL_MIN
    ny = ZoneInfo("America/New_York")
    now_et = now_utc.astimezone(ny)
    is_open = now_et.weekday() < 5 and dtime(9, 30) <= now_et.time() < POST_CLOSE
    if is_open:
        return age_min > OPEN_MARKET_TTL_MIN
    close = _last_us_close(now_et)
    if last_bar and last_bar < close.strftime("%Y-%m-%d"):
        return age_min > OPEN_MARKET_TTL_MIN
    return last.astimezone(ny) < close


# ---------------------------------------------------------------------------
# Download (replaceable in tests)
# ---------------------------------------------------------------------------

def _download(ticker: str, start: str | None):
    """Daily auto-adjusted bars from Yahoo. start=None -> full history."""
    import yfinance as yf
    t = yf.Ticker(ticker)
    if start:
        df = t.history(start=start, interval="1d", auto_adjust=True, actions=False)
    else:
        df = t.history(period="max", interval="1d", auto_adjust=True, actions=False)
    currency = None
    try:
        currency = (t.history_metadata or {}).get("currency")
    except Exception:
        pass
    return rows_from_frame(df), currency


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------

def _lock_for(ticker: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(ticker, threading.Lock())


def _load_rows(conn, ticker):
    return [dict(r) for r in conn.execute(
        "SELECT date, open, high, low, close, volume FROM chart_bars WHERE ticker=? ORDER BY date",
        (ticker,))]


def fill_newer(rows: list[dict], stored: list[dict]) -> list[dict]:
    """Append the dashboard's own bars that are newer than the chart's last one, but only
    when both agree on the last common close (same split / dividend adjustment)."""
    by_date = {r["date"]: r for r in stored if r["close"]}
    ref = by_date.get(rows[-1]["date"]) if rows else None
    if not ref or abs(ref["close"] / rows[-1]["close"] - 1) * 100 > ADJ_DRIFT_PCT:
        return rows
    return rows + [by_date[d] for d in sorted(by_date) if d > rows[-1]["date"]]


def _with_dashboard_bars(ticker, rows):
    """Not saved to chart_bars - Yahoo's own bar takes over as soon as it is available."""
    if not rows:
        return rows
    with get_connection() as conn:
        for table in ("stocks_daily", "universe_prices"):
            stored = [dict(r) for r in conn.execute(
                f"SELECT date, open, high, low, close, volume FROM {table} WHERE ticker=? AND date>=? ORDER BY date",
                (ticker, rows[-1]["date"]))]
            if len(stored) > 1:
                return fill_newer(rows, stored)
    return rows


def _store(conn, ticker, rows, full, currency, now_iso):
    if full:
        conn.execute("DELETE FROM chart_bars WHERE ticker=?", (ticker,))
    conn.executemany(
        "INSERT OR REPLACE INTO chart_bars (ticker, date, open, high, low, close, volume) VALUES (?,?,?,?,?,?,?)",
        [(ticker, r["date"], r["open"], r["high"], r["low"], r["close"], r["volume"]) for r in rows])
    first, last = conn.execute("SELECT MIN(date), MAX(date) FROM chart_bars WHERE ticker=?", (ticker,)).fetchone()
    conn.execute("""
        INSERT INTO chart_meta (ticker, first_date, last_date, last_fetch, full_fetch, currency, last_error)
        VALUES (?,?,?,?,?,?,NULL)
        ON CONFLICT(ticker) DO UPDATE SET first_date=excluded.first_date, last_date=excluded.last_date,
            last_fetch=excluded.last_fetch,
            full_fetch=COALESCE(excluded.full_fetch, chart_meta.full_fetch),
            currency=COALESCE(excluded.currency, chart_meta.currency), last_error=NULL
    """, (ticker, first, last, now_iso, now_iso if full else None, currency))


def ensure_bars(ticker: str, force: bool = False) -> dict:
    """Make sure the daily cache for `ticker` is current. Returns
    {rows, meta, refreshed, mode ('cache'|'incremental'|'full'), warning}."""
    ticker = normalize_ticker(ticker)
    with _lock_for(ticker):
        with get_connection() as conn:
            meta = conn.execute("SELECT * FROM chart_meta WHERE ticker=?", (ticker,)).fetchone()
            meta = dict(meta) if meta else None
            rows = _load_rows(conn, ticker)
        if rows and meta and not force and not is_stale(ticker, meta.get("last_fetch"), last_bar=rows[-1]["date"]):
            return {"rows": rows, "meta": meta, "refreshed": False, "mode": "cache", "warning": None}

        now_iso = datetime.now(timezone.utc).isoformat(timespec="seconds")
        mode, warning = "full", None
        try:
            if rows:
                start = (datetime.strptime(rows[-1]["date"], "%Y-%m-%d")
                         - timedelta(days=REFRESH_OVERLAP_DAYS)).strftime("%Y-%m-%d")
                fresh, currency = _download(ticker, start)
                # the last stored bar may have been saved while still forming - not a re-adjustment
                stored = {r["date"]: r["close"] for r in rows[:-1]}
                if fresh and overlap_drift(stored, fresh) <= ADJ_DRIFT_PCT:
                    mode = "incremental"
                else:
                    fresh, currency = _download(ticker, None)   # re-adjusted (or empty) -> full
            else:
                fresh, currency = _download(ticker, None)
        except Exception as e:  # network / Yahoo failure
            msg = f"Yahoo Finance download failed: {type(e).__name__}: {e}"
            if rows:
                with get_connection() as conn:
                    conn.execute("UPDATE chart_meta SET last_error=? WHERE ticker=?", (msg[:500], ticker))
                return {"rows": rows, "meta": meta, "refreshed": False, "mode": "cache",
                        "warning": msg + " - showing cached data."}
            raise ChartDataError("upstream", msg)

        if not fresh:
            if rows:
                return {"rows": rows, "meta": meta, "refreshed": False, "mode": "cache",
                        "warning": "Yahoo Finance returned no new data - showing cached data."}
            raise ChartDataError("not_found",
                                 f"No price data for '{ticker}' on Yahoo Finance - check the symbol.")

        with get_connection() as conn:
            _store(conn, ticker, fresh, mode == "full", currency, now_iso)
            if mode == "full" and rows:
                _rescale_drawings(conn, ticker, {r["date"]: r["close"] for r in rows},
                                  {r["date"]: r["close"] for r in fresh})
            meta = dict(conn.execute("SELECT * FROM chart_meta WHERE ticker=?", (ticker,)).fetchone())
            rows = _load_rows(conn, ticker)
        return {"rows": rows, "meta": meta, "refreshed": True, "mode": mode, "warning": warning}


def get_chart_data(ticker: str, period: str = "day", force: bool = False) -> dict:
    """API payload for /api/chart/bars."""
    if period not in PERIODS:
        raise ChartDataError("invalid", f"unknown period '{period}' (day, week, month)")
    res = ensure_bars(ticker, force=force)
    daily = _with_dashboard_bars(normalize_ticker(ticker), res["rows"])
    rows = rollup(daily, period)
    meta = res["meta"] or {}
    return {
        "ticker": normalize_ticker(ticker),
        "period": period,
        "bars": to_payload(rows),
        "count": len(rows),
        "first_date": meta.get("first_date"),
        "last_date": daily[-1]["date"] if daily else None,
        "last_fetch": meta.get("last_fetch"),
        "currency": meta.get("currency"),
        "source": res["mode"],
        "warning": res["warning"],
    }


# ---------------------------------------------------------------------------
# Drawings + page settings
# ---------------------------------------------------------------------------

def _rescale_drawings(conn, ticker, old, new):
    for d in conn.execute("SELECT id, points FROM chart_drawings WHERE ticker=?", (ticker,)).fetchall():
        conn.execute("UPDATE chart_drawings SET points=? WHERE id=?",
                     (json.dumps(rescale_points(json.loads(d["points"]), old, new)), d["id"]))


def _clean_points(points) -> str:
    if not isinstance(points, list) or not points or len(points) > MAX_POINTS:
        raise ChartDataError("invalid", "points must be a non-empty list")
    out = []
    for p in points:
        q = {}
        for k in ("timestamp", "value"):
            v = p.get(k) if isinstance(p, dict) else None
            if v is None:
                continue
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise ChartDataError("invalid", f"point {k} must be a number")
            q[k] = int(v) if k == "timestamp" else float(v)
        if not q:
            raise ChartDataError("invalid", "a point needs a timestamp or a value")
        out.append(q)
    return json.dumps(out)


def _clean_json(v, what) -> str | None:
    if v is None:
        return None
    s = json.dumps(v)
    if len(s) > MAX_JSON:
        raise ChartDataError("invalid", f"{what} is too large")
    return s


def _drawing(row) -> dict:
    d = dict(row)
    for k in ("points", "styles", "extend_data"):
        d[k] = json.loads(d[k]) if d[k] else None
    d["locked"], d["visible"] = bool(d["locked"]), bool(d["visible"])
    return d


def list_drawings(ticker: str) -> list[dict]:
    with get_connection() as conn:
        return [_drawing(r) for r in conn.execute(
            "SELECT * FROM chart_drawings WHERE ticker=? ORDER BY id", (normalize_ticker(ticker),))]


def create_drawing(body: dict) -> dict:
    ticker = normalize_ticker(body.get("ticker"))
    if body.get("name") not in DRAWING_TOOLS:
        raise ChartDataError("invalid", f"unknown drawing tool '{body.get('name')}'")
    vals = (ticker, body["name"], _clean_points(body.get("points")), _clean_json(body.get("styles"), "styles"),
            _clean_json(body.get("extend_data"), "extend_data"), int(bool(body.get("locked"))),
            int(body.get("visible", True) is not False))
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with get_connection() as conn:
        did = conn.execute(
            "INSERT INTO chart_drawings (ticker, name, points, styles, extend_data, locked, visible, "
            "created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)", vals + (now, now)).lastrowid
        return _drawing(conn.execute("SELECT * FROM chart_drawings WHERE id=?", (did,)).fetchone())


def update_drawing(did: int, body: dict) -> dict:
    """Partial update - only the fields present in body change."""
    sets = {}
    if "points" in body:
        sets["points"] = _clean_points(body["points"])
    for k in ("styles", "extend_data"):
        if k in body:
            sets[k] = _clean_json(body[k], k)
    for k in ("locked", "visible"):
        if k in body:
            sets[k] = int(bool(body[k]))
    if not sets:
        raise ChartDataError("invalid", "nothing to update")
    sets["updated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with get_connection() as conn:
        conn.execute(f"UPDATE chart_drawings SET {', '.join(k + '=?' for k in sets)} WHERE id=?",
                     (*sets.values(), did))
        row = conn.execute("SELECT * FROM chart_drawings WHERE id=?", (did,)).fetchone()
    if not row:
        raise ChartDataError("not_found", "drawing not found")
    return _drawing(row)


def delete_drawing(did: int) -> int:
    with get_connection() as conn:
        return conn.execute("DELETE FROM chart_drawings WHERE id=?", (did,)).rowcount


def clear_drawings(ticker: str) -> int:
    with get_connection() as conn:
        return conn.execute("DELETE FROM chart_drawings WHERE ticker=?", (normalize_ticker(ticker),)).rowcount


def get_settings() -> dict:
    with get_connection() as conn:
        return {r["key"]: json.loads(r["value"]) for r in conn.execute("SELECT key, value FROM chart_settings")}


def save_settings(body: dict) -> dict:
    if not body or not set(body) <= SETTINGS_KEYS:
        raise ChartDataError("invalid", f"settings keys allowed: {', '.join(sorted(SETTINGS_KEYS))}")
    with get_connection() as conn:
        conn.executemany("INSERT OR REPLACE INTO chart_settings (key, value) VALUES (?,?)",
                         [(k, _clean_json(v, k) or "null") for k, v in body.items()])
    return get_settings()


# ---------------------------------------------------------------------------
# Saved Pine scripts
# ---------------------------------------------------------------------------

def _script_fields(body: dict) -> dict:
    out = {}
    if "name" in body:
        name = " ".join(str(body["name"] or "").split())
        if not name or len(name) > 80:
            raise ChartDataError("invalid", "a script needs a name of 1 to 80 characters")
        out["name"] = name
    if "code" in body:
        if not isinstance(body["code"], str) or not body["code"].strip() or len(body["code"]) > MAX_SCRIPT:
            raise ChartDataError("invalid", f"the script must be text of 1 to {MAX_SCRIPT:,} characters")
        out["code"] = body["code"]
    if "inputs" in body:
        if not isinstance(body["inputs"], dict):
            raise ChartDataError("invalid", "inputs must be an object")
        out["inputs"] = _clean_json(body["inputs"], "inputs")
    return out


def _script(row) -> dict:
    return {**dict(row), "inputs": json.loads(row["inputs"])}


def list_scripts() -> list[dict]:
    with get_connection() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT id, name, updated_at FROM chart_scripts ORDER BY name COLLATE NOCASE")]


def get_script(sid: int) -> dict:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM chart_scripts WHERE id=?", (sid,)).fetchone()
    if not row:
        raise ChartDataError("not_found", "this script is no longer in the library")
    return _script(row)


def save_script(body: dict, sid: int | None = None) -> dict:
    """Create (sid None: name + code required) or update only the fields given."""
    f = _script_fields(body)
    if (sid is None and not {"name", "code"} <= set(f)) or not f:
        raise ChartDataError("invalid", "name and code are required" if sid is None else "nothing to update")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        with get_connection() as conn:
            if sid is None:
                sid = conn.execute("INSERT INTO chart_scripts (name, code, inputs, created_at, updated_at) VALUES (?,?,?,?,?)",
                                   (f["name"], f["code"], f.get("inputs", "{}"), now, now)).lastrowid
            else:
                f["updated_at"] = now
                conn.execute(f"UPDATE chart_scripts SET {', '.join(k + '=?' for k in f)} WHERE id=?", (*f.values(), sid))
    except sqlite3.IntegrityError:
        raise ChartDataError("conflict", f"a script named '{f.get('name')}' already exists")
    return get_script(sid)


def delete_script(sid: int) -> int:
    with get_connection() as conn:
        return conn.execute("DELETE FROM chart_scripts WHERE id=?", (sid,)).rowcount


def ticker_suggestions() -> list[str]:
    """Tracked Ticker List + active S&P 500 / Russell 1000 universe + cached chart tickers."""
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT ticker FROM extraction_tickers
            UNION SELECT ticker FROM ticker_universe WHERE is_active=1
            UNION SELECT ticker FROM chart_meta
        """).fetchall()
    return sorted({r[0] for r in rows if r[0]})


if __name__ == "__main__":
    import sys
    from db_setup import setup_database
    setup_database()
    tk = sys.argv[1] if len(sys.argv) > 1 else "AAPL"
    per = sys.argv[2] if len(sys.argv) > 2 else "day"
    d = get_chart_data(tk, per)
    print(f"{d['ticker']} {per}: {d['count']} bars {d['first_date']} .. {d['last_date']} "
          f"(source {d['source']}, currency {d['currency']}) {d['warning'] or ''}")
    for b in d["bars"][-3:]:
        print(b)
