"""
Tests for market_events: the stale rule (US and HK apart, failed fetches, automatic un-flag), quarterly
expiry dates, index changes, and their effect on the scans and the board. Throw-away databases, no network.

Run from the project root:  python scripts/test_market_events.py
"""
import os
import sqlite3
import sys
import tempfile
from collections import Counter
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "hk"))

import db_setup

tmpdir = tempfile.mkdtemp(prefix="market_events_")
db_setup.DB_PATH = os.path.join(tmpdir, "us.db")
db_setup.setup_database()

import market_events as me
import surge_strategy as ss
import hk_surge as hs

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    fails += 0 if cond else 1


def tdays(end, n):
    d, out = date.fromisoformat(end), []
    while len(out) < n:
        if me.is_trading_day(d):
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return out[::-1]


# ---- 1. quarterly expiry ----
check("2026-06-18 is expiry: the third Friday, 06-19, is Juneteenth", me.is_quarterly_expiry("2026-06-18"))
check("2026-06-19 (holiday) is not", not me.is_quarterly_expiry("2026-06-19"))
check("2026-12-18 is expiry (normal third Friday)", me.is_quarterly_expiry("2026-12-18"))
check("2026-12-17 is not", not me.is_quarterly_expiry("2026-12-17"))
check("2026-03-20 and 2026-09-18 are", me.is_quarterly_expiry("2026-03-20") and me.is_quarterly_expiry("2026-09-18"))
check("monthly expiry outside Mar/Jun/Sep/Dec is not", not me.is_quarterly_expiry("2026-11-20"))
check("Good Friday on a third Friday shifts too (2008-03-20)", me.is_quarterly_expiry("2008-03-20"))
check("2026 holidays", {date(2026, 4, 3), date(2026, 6, 19), date(2026, 7, 3), date(2026, 11, 26), date(2026, 5, 25)}
      <= me.nyse_holidays(2026))

# ---- 2. the stale rule on plain dates ----
D = tdays("2026-12-23", 20)


def fresh(last, extra_days=None, n=100):
    """n healthy tickers through the last day plus the given {ticker: last date}."""
    counts = Counter({d: n for d in D})
    counts.update(extra_days or {})
    return me.freshness({**{f"OK{i}": D[-1] for i in range(n)}, **last}, counts)


f = fresh({"IRDM": "2026-12-16", "B3": D[-4], "B2": D[-3]})
check("IRDM: 5 trading days behind -> stale", f["stale"].get("IRDM") == {"last_date": "2026-12-16", "days_behind": 5}, f)
check("exactly 3 trading days behind -> stale", "B3" in f["stale"])
check("2 trading days behind -> not stale", "B2" not in f["stale"])
check("healthy tickers are not", not any(t.startswith("OK") for t in f["stale"]))
holiday = me.freshness({"A": "2026-11-24", "Z": "2026-11-30"}, {d: 50 for d in tdays("2026-11-30", 10)})
check("Thanksgiving is not counted: 11-24 -> 11-30 = 3 days", holiday["stale"]["A"]["days_behind"] == 3, holiday)
f = me.freshness({f"T{i}": "2026-12-16" for i in range(100)}, {d: 100 for d in D if d <= "2026-12-16"})
check("whole fetch failed for days: nobody is stale", not f["stale"] and not f["not_refreshed"] and f["latest"] == "2026-12-16", f)
f = me.freshness({**{f"T{i}": "2026-12-16" for i in range(100)}, "NEW": D[-1]},
                 {**{d: 100 for d in D if d <= "2026-12-16"}, **{d: 1 for d in D if d > "2026-12-16"}})
check("one ticker ahead does not move the market date", not f["stale"] and f["latest"] == "2026-12-16", f)
f = fresh({**{f"P{i}": "2026-12-16" for i in range(20)}, "GONE": "2026-12-15"})
check("a batch of 20 stopping together = data not refreshed", len(f["not_refreshed"]) == 20 and list(f["stale"]) == ["GONE"], f)
check("empty database", me.freshness({}, {}) == {"latest": None, "stale": {}, "not_refreshed": {}})

# ---- 3. US scan + board on a scratch database ----
DAYS = tdays("2026-12-22", 40)


def us_bars(conn, ticker, last, surge_on=None):
    for d in DAYS:
        if d > last:
            break
        surge = d == surge_on
        conn.execute("INSERT OR REPLACE INTO stocks_daily (ticker, date, open, high, low, close, volume, vol_ma10, ma50, ma200) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?)",
                     (ticker, d, 100, 106, 99, 105 if surge else 100, 9000 if surge else 1000, 1500, 95, 90))


c = sqlite3.connect(db_setup.DB_PATH)
c.row_factory = sqlite3.Row
for i in range(5):
    us_bars(c, f"OK{i}", "2026-12-22")
us_bars(c, "LIVE", "2026-12-22", surge_on="2026-12-18")
us_bars(c, "GONE", "2026-12-16", surge_on="2026-12-15")
us_bars(c, "NEWGONE", "2026-12-16", surge_on="2026-12-16")
us_bars(c, "HELD", "2026-12-16")
c.execute("INSERT INTO stocks_daily (ticker, date, open, high, low, close, volume) VALUES ('0700.HK','2026-12-24',1,1,1,1,1)")
c.execute("INSERT INTO surge_signals (ticker, surge_date, surge_close, status) VALUES ('GONE','2026-12-15',105,'watching')")
c.execute("INSERT INTO surge_positions (ticker, surge_date, surge_close, buy_date, buy_price, partial_target, status, last_price, price_asof) "
          "VALUES ('HELD','2026-12-10',100,'2026-12-14',100,115,'holding',100,'2026-12-16')")
c.commit()
before = {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("stocks_daily", "surge_signals", "surge_positions")}

f = me.load_us_freshness(c, use_cache=False)
check("US: a later HK date does not move the US market date", f["latest"] == "2026-12-22" and "0700.HK" not in f["stale"], f)
check("US: GONE, NEWGONE and HELD are stale, nobody else", set(f["stale"]) == {"GONE", "NEWGONE", "HELD"}, f)

real_clock = ss.market_clock
ss.market_clock = lambda now=None: {**real_clock(now), "weekday": False}         # no "forming bar" today
res = ss.scan_signals()
sig = {(r["ticker"], r["surge_date"]): r["status"] for r in c.execute("SELECT * FROM surge_signals")}
check("scan: the healthy ticker's surge is stored", ("LIVE", "2026-12-18") in sig, sig)
check("scan: no new surge for a stale ticker", not any(t == "NEWGONE" for t, _ in sig), sig)
check("scan: the stale ticker's old signal is kept unchanged", sig.get(("GONE", "2026-12-15")) == "watching", sig)
check("scan: reports how many were skipped", res["stale_skipped"] == 3, res)

import api_server
api = api_server.app.test_client()
b = api.get("/api/surge/board").get_json()
stale = {x["ticker"]: x for x in b["stale"]["items"]}
check("board: stale signal is not in the lists or counts", [s["ticker"] for s in b["signals"]] == ["LIVE"]
      and sum(b["counts"].values()) == 1, b["counts"])
check("board: it is in the stale section with its last price date", stale["GONE"]["last_date"] == "2026-12-16"
      and stale["GONE"]["signals"][0]["surge_date"] == "2026-12-15", stale)
check("board: held stale ticker stays in My Positions with a warning", [p["ticker"] for p in b["positions"]] == ["HELD"]
      and b["positions"][0]["stale"]["last_date"] == "2026-12-16" and stale["HELD"]["held"], b["positions"])
check("board: and raises a stale alert", [a["ticker"] for a in b["alerts"] if a["level"] == "stale"] == ["HELD"], b["alerts"])

# ---- 4. badges ----
s0 = b["signals"][0]
check("QW on the 2026-12-18 surge, no REBAL yet", s0["qw"] is True and s0["rebal"] == [], s0)
r = api.post("/api/surge/index-changes", json={"ticker": "live", "index_name": "S&P 500", "action": "join", "effective_date": "2026-12-21"})
rows = api.get("/api/surge/index-changes").get_json()
check("index change saved; effective Mon 12-21 flags Fri 12-18", r.status_code == 201 and rows[0]["ticker"] == "LIVE"
      and rows[0]["flag_date"] == "2026-12-18", rows)
s1 = api.get("/api/surge/board").get_json()["signals"][0]
check("REBAL on the surge; buy level and status unchanged", [x["index_name"] for x in s1["rebal"]] == ["S&P 500"]
      and (s1["buy_level"], s1["status"]) == (s0["buy_level"], s0["status"]), s1)
check("duplicate row refused", api.post("/api/surge/index-changes", json={"ticker": "LIVE", "index_name": "S&P 500",
      "action": "join", "effective_date": "2026-12-21"}).status_code == 409)
check("bad date refused", api.post("/api/surge/index-changes", json={"ticker": "A", "index_name": "X", "action": "join",
      "effective_date": "21/12/2026"}).status_code == 400)
api.put(f"/api/surge/index-changes/{rows[0]['id']}", json={"ticker": "LIVE", "index_name": "S&P 500", "action": "leave", "effective_date": "2026-12-22"})
check("edited: another effective date no longer flags 12-18", api.get("/api/surge/board").get_json()["signals"][0]["rebal"] == [])
check("deleted", api.delete(f"/api/surge/index-changes/{rows[0]['id']}").status_code == 200
      and api.get("/api/surge/index-changes").get_json() == [])
check("effective date after a holiday: Mon 2026-06-22 flags Thu 06-18", me.previous_trading_day(date(2026, 6, 22)) == date(2026, 6, 18))

# ---- 5. un-flag, nothing deleted ----
after = {t: c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in before}
check("nothing deleted", all(after[t] >= before[t] for t in before), (before, after))
us_bars(c, "GONE", "2026-12-22", surge_on="2026-12-15")
c.commit()
ss.scan_signals()                                  # a scan re-reads the dates, as it does after every fetch
b = api.get("/api/surge/board").get_json()
check("fresh data: GONE is back in the lists by itself", "GONE" in {s["ticker"] for s in b["signals"]}
      and "GONE" not in {x["ticker"] for x in b["stale"]["items"]}, b["stale"])
c.execute("UPDATE surge_positions SET price_asof='2026-12-22'")
c.commit()
check("a newer live-monitor price also clears the flag", not api.get("/api/surge/board").get_json()["positions"][0]["stale"])
c.close()
ss.market_clock = real_clock

# ---- 6. Hong Kong uses its own dates ----
import hk_fetch
hk_path = os.path.join(tmpdir, "hk.db")
hk_fetch.DB_PATH = hs.DB_PATH = hk_path
h = sqlite3.connect(hk_path)
h.row_factory = sqlite3.Row
hk_fetch.init_db(h)
h.executescript(hs.SCHEMA)
HK = [d for d in DAYS if d <= "2026-12-10"]
for t, last in [("0001.HK", HK[-1]), ("0002.HK", HK[-1]), ("0003.HK", HK[-5])]:
    for d in HK:
        if d <= last:
            h.execute("INSERT INTO hk_daily VALUES (?,?,?,?,?,?,?,?,?,?)", (t, d, 1, 1, 1, 1, 1, 1, 1, 1))
h.commit()
f = me.load_hk_freshness(h, use_cache=False)
check("HK: judged against the latest HK date, not the US one", f["latest"] == "2026-12-10" and list(f["stale"]) == ["0003.HK"]
      and f["stale"]["0003.HK"]["days_behind"] == 4, f)
h.close()

print(f"\n{'ALL PASSED' if not fails else str(fails) + ' FAILED'}")
sys.exit(1 if fails else 0)
