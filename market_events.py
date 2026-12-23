"""
market_events.py - two checks shared by the Surge Strategy (US) and HK Surge tabs:

1. Stale / possibly delisted tickers
   A ticker is stale when its latest price date is STALE_TRADING_DAYS or more trading days behind the
   latest date of its own market. Computed from the stored dates every time (nothing is written), so a
   flag disappears by itself as soon as fresh data arrives.
   Guards against a failed fetch:
     * the whole fetch fails     -> the market's latest date does not move, nobody falls behind;
     * only part of it arrives   -> a date counts as a market date only when at least MIN_DATE_COVERAGE of
       the usual number of tickers have it, and CLUSTER_MIN or more tickers stopping on the SAME date are
       reported as "not_refreshed" (a data problem), not as possibly delisted.

2. Mechanical volume days (US)
   QW     quarterly expiry: third Friday of Mar/Jun/Sep/Dec, or the previous trading day when the NYSE is
          closed that Friday.
   REBAL  last trading day before an index change in the editable `index_changes` table takes effect.

Pure except the load_* helpers, which only read. Tests: scripts/test_market_events.py
"""
import time
from collections import Counter
from datetime import date, timedelta

STALE_TRADING_DAYS = 3
CLUSTER_MIN = 20            # this many tickers stopping on the same date = fetch problem, not delistings
MIN_DATE_COVERAGE = 0.10    # HK's quick fetch only covers ~30% of the stored tickers, so keep this low
NO_LIMIT = "9999-12-31"
RECENT_DATES = 60           # dates used to judge the usual number of tickers per day

CACHE_SECONDS = 300         # the stored-date queries take 2-4 s and the page polls every minute; a scan re-reads them

# One-off NYSE closures no rule can produce (days of mourning). Add new ones here.
SPECIAL_CLOSURES = {date(2018, 12, 5), date(2025, 1, 9)}


# ---------------------------------------------------------------------------
# 1. Stale tickers
# ---------------------------------------------------------------------------

def freshness(last_dates, date_counts, stale_days=STALE_TRADING_DAYS, cluster_min=CLUSTER_MIN):
    """last_dates {ticker: 'YYYY-MM-DD'}, date_counts {date: number of tickers with a bar that day}.
    Returns {latest, stale: {ticker: {last_date, days_behind}}, not_refreshed: same shape}."""
    recent = sorted(date_counts)[-RECENT_DATES:]
    usual = max((date_counts[d] for d in recent), default=0)
    dates = [d for d in sorted(date_counts) if date_counts[d] >= MIN_DATE_COVERAGE * usual]
    out = {"latest": dates[-1] if dates else None, "stale": {}, "not_refreshed": {}}
    if not dates:
        return out
    behind_by_date = {}
    late = {}
    for t, d in last_dates.items():
        if d not in behind_by_date:
            behind_by_date[d] = sum(1 for x in dates if x > d)
        if behind_by_date[d] >= stale_days:
            late[t] = {"last_date": d, "days_behind": behind_by_date[d]}
    per_date = Counter(v["last_date"] for v in late.values())
    for t, v in late.items():
        out["not_refreshed" if per_date[v["last_date"]] >= cluster_min else "stale"][t] = v
    return out


_cache = {}


def _stored_dates(conn, queries, lim, use_cache):
    """({ticker: last stored date}, {date: ticker count}) over [(table, where)], cached per database file."""
    key = (conn.execute("PRAGMA database_list").fetchone()[2], tuple(queries))
    hit = _cache.get(key)
    if use_cache and hit and time.time() - hit[0] < CACHE_SECONDS:
        return dict(hit[1]), hit[2]
    last, counts = {}, Counter()
    for table, where in queries:
        base = f"FROM {table} WHERE close IS NOT NULL AND date <= ? AND {where}"
        last.update((r[0], r[1]) for r in conn.execute(f"SELECT ticker, MAX(date) {base} GROUP BY ticker", (lim,)))
        for d, n in conn.execute(f"SELECT date, COUNT(*) {base} GROUP BY date", (lim,)):
            counts[d] += n
    if lim == NO_LIMIT:
        _cache[key] = (time.time(), dict(last), counts)
    return last, counts


def _merge_live(last_dates, live_rows):
    """The live monitor may have a newer price date than the stored bars."""
    for t, d in live_rows:
        if t in last_dates and d and d > last_dates[t]:
            last_dates[t] = d


def load_us_freshness(conn, as_of=None, use_cache=True):
    """Tracked US tickers + the rest of the active universe (tracked wins, as in the scan). `.HK` tickers
    in the tracked list belong to another market and are left out."""
    tables = (("stocks_daily", "ticker NOT LIKE '%.HK'"),
              ("universe_prices", "ticker IN (SELECT ticker FROM ticker_universe WHERE is_active = 1) "
                                  "AND ticker NOT IN (SELECT DISTINCT ticker FROM stocks_daily)"))
    last, counts = _stored_dates(conn, tables, as_of or NO_LIMIT, use_cache and not as_of)
    if not as_of:
        _merge_live(last, conn.execute(
            "SELECT ticker, price_asof FROM surge_signals UNION SELECT ticker, price_asof FROM surge_positions").fetchall())
    return freshness(last, counts)


def load_hk_freshness(conn, as_of=None, use_cache=True):
    last, counts = _stored_dates(conn, (("hk_daily", "1=1"),), as_of or NO_LIMIT, use_cache and not as_of)
    if not as_of:
        _merge_live(last, conn.execute("SELECT ticker, price_asof FROM hk_surge_signals "
                                       "UNION SELECT ticker, price_asof FROM hk_surge_positions").fetchall())
    return freshness(last, counts)


def split_stale(signals, positions, fresh):
    """(signals to show, stale section for the page). Marks open positions in a stale ticker with
    p['stale'] = {last_date, days_behind}; they stay in My Positions."""
    stale = fresh["stale"]
    shown = [s for s in signals if s["ticker"] not in stale]
    held = set()
    for p in positions:
        p["stale"] = stale.get(p["ticker"]) if p["status"] != "closed" else None
        if p["stale"]:
            held.add(p["ticker"])
    by_ticker = {}
    for s in signals:
        by_ticker.setdefault(s["ticker"], []).append(s)
    items = [{"ticker": t, **v, "held": t in held, "name": next((s.get("name") for s in by_ticker.get(t, [])), None),
              "signals": [{k: s.get(k) for k in ("id", "surge_date", "status", "buy_level", "surge_close")}
                          for s in by_ticker.get(t, [])]}
             for t, v in stale.items()]
    items.sort(key=lambda x: x["ticker"])
    items.sort(key=lambda x: x["last_date"], reverse=True)
    items.sort(key=lambda x: not (x["signals"] or x["held"]))
    groups = Counter(v["last_date"] for v in fresh["not_refreshed"].values())
    return shown, {"latest": fresh["latest"], "stale_days": STALE_TRADING_DAYS, "items": items,
                   "not_refreshed": [{"last_date": d, "count": n} for d, n in sorted(groups.items(), reverse=True)]}


# ---------------------------------------------------------------------------
# 2. NYSE calendar, quarterly expiry, index changes
# ---------------------------------------------------------------------------

def _nth_weekday(year, month, weekday, n):
    d = date(year, month, 1)
    return d + timedelta(days=(weekday - d.weekday()) % 7 + 7 * (n - 1))


def _easter(year):
    a, b, c = year % 19, year // 100, year % 100
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


def nyse_holidays(year):
    def observed(d):
        return d - timedelta(days=1) if d.weekday() == 5 else d + timedelta(days=1) if d.weekday() == 6 else d
    new_year = date(year, 1, 1)
    out = {_nth_weekday(year, 1, 0, 3), _nth_weekday(year, 2, 0, 3), _easter(year) - timedelta(days=2),
           _nth_weekday(year, 6, 0, 1) - timedelta(days=7), observed(date(year, 7, 4)),
           _nth_weekday(year, 9, 0, 1), _nth_weekday(year, 11, 3, 4), observed(date(year, 12, 25))}
    if new_year.weekday() != 5:                  # a Saturday New Year's Day is not observed by the NYSE
        out.add(observed(new_year))
    if year >= 2022:
        out.add(observed(date(year, 6, 19)))
    return out


def is_trading_day(d):
    return d.weekday() < 5 and d not in nyse_holidays(d.year) and d not in SPECIAL_CLOSURES


def previous_trading_day(d):
    d -= timedelta(days=1)
    while not is_trading_day(d):
        d -= timedelta(days=1)
    return d


def quarterly_expiry(year, month):
    """Third Friday, or the previous trading day when the NYSE is closed that Friday."""
    d = _nth_weekday(year, month, 4, 3)
    return d if is_trading_day(d) else previous_trading_day(d)


def is_quarterly_expiry(day):
    d = date.fromisoformat(day)
    return d.month in (3, 6, 9, 12) and d == quarterly_expiry(d.year, d.month)


def load_index_changes(conn):
    """All rows, newest first, each with flag_date = the last trading day before it takes effect."""
    rows = [dict(r) for r in conn.execute(
        "SELECT id, ticker, index_name, action, effective_date, note FROM index_changes "
        "ORDER BY effective_date DESC, ticker, index_name")]
    for r in rows:
        r["flag_date"] = previous_trading_day(date.fromisoformat(r["effective_date"])).isoformat()
    return rows


def add_volume_flags(rows, index_changes):
    """Adds qw (bool) and rebal (list of matching index changes) to signals / positions. Information only."""
    by_key = {}
    for c in index_changes:
        by_key.setdefault((c["ticker"], c["flag_date"]), []).append(
            {k: c[k] for k in ("index_name", "action", "effective_date")})
    for r in rows:
        r["qw"] = is_quarterly_expiry(r["surge_date"])
        r["rebal"] = by_key.get((r["ticker"], r["surge_date"]), [])
