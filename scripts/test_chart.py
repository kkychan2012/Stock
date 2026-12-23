"""
Tests for chart_data.py: roll-up, staleness, re-adjustment, drawings and the API routes,
on a throw-away database with a fake downloader (no network).

Run from the project root:  python scripts/test_chart.py
"""
import os
import sys
import tempfile
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import db_setup

db_setup.DB_PATH = os.path.join(tempfile.mkdtemp(), "chart_test.db")
db_setup.setup_database()

import chart_data as C

fails = 0


def check(name, cond, extra=""):
    global fails
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra and not cond else ""))
    fails += 0 if cond else 1


def bar(d, o, h, l, c, v=100.0):
    return {"date": d, "open": o, "high": h, "low": l, "close": c, "volume": v}


def raises(kind, fn, *a):
    try:
        fn(*a)
    except C.ChartDataError as e:
        return e.kind == kind
    return False


utc = lambda *a: datetime(*a, tzinfo=timezone.utc)

# --- pure helpers -----------------------------------------------------------
check("class shares use Yahoo's dash", C.normalize_ticker("brk.b") == "BRK-B")
check("exchange suffix kept", C.normalize_ticker("0700.hk") == "0700.HK")
check("bad symbol rejected", raises("invalid", C.normalize_ticker, "<script>"))

days = [bar("2026-12-03", 10, 12, 9, 11), bar("2026-12-04", 11, 15, 10, 14), bar("2026-12-07", 14, 14, 8, 9)]
w = C.rollup(days, "week")
check("weekly roll-up", len(w) == 2 and w[0] == bar("2026-12-03", 10, 15, 9, 14, 200.0), w)
check("monthly roll-up", C.rollup(days, "month") == [bar("2026-12-03", 10, 15, 8, 9, 300.0)])
check("source rows untouched by roll-up", days[0]["high"] == 12)

# Tue 2026-12-22: 15:00 UTC = 10:00 ET (open); 22:00 UTC = 17:00 ET (closed)
check("open market: 20 min old = stale", C.is_stale("AAPL", "2026-12-22T14:40:00+00:00", utc(2026, 12, 22, 15)))
check("open market: 5 min old = fresh", not C.is_stale("AAPL", "2026-12-22T14:55:00+00:00", utc(2026, 12, 22, 15)))
check("after close: intraday copy = stale", C.is_stale("AAPL", "2026-12-22T20:00:00+00:00", utc(2026, 12, 22, 22)))
check("weekend: Friday post-close copy = fresh", not C.is_stale("AAPL", "2026-12-18T21:30:00+00:00", utc(2026, 12, 20, 15)))

check("missing latest session = retry after 15 min",
      C.is_stale("AAPL", "2026-12-23T11:00:00+00:00", utc(2026, 12, 23, 11, 30), "2026-12-21")
      and not C.is_stale("AAPL", "2026-12-23T11:00:00+00:00", utc(2026, 12, 23, 11, 30), "2026-12-22"))
own = [bar("2026-12-07", 14, 14, 8, 9.01), bar("2026-12-08", 9, 10, 9, 10)]
check("gap filled from dashboard bars", C.fill_newer(days, own) == days + own[1:])
check("not filled when the adjustment differs", C.fill_newer(days, [{**own[0], "close": 4.5}, own[1]]) == days)

ms = C.date_to_ms
old = {"2026-12-01": 100.0, "2026-12-02": 110.0, "2026-12-03": 55.0}
new = {"2026-12-01": 50.0, "2026-12-02": 55.0, "2026-12-03": 56.0}
pts = C.rescale_points([{"timestamp": ms("2026-12-01"), "value": 90.0}, {"timestamp": ms("2027-01-05"), "value": 120.0},
                        {"timestamp": ms("2020-01-01"), "value": 10.0}, {"value": 40.0}], old, new)
check("2:1 split halves drawing prices", [p["value"] for p in pts] == [45.0, 60.0, 5.0, 20.0], pts)

# --- cache with a fake Yahoo ------------------------------------------------
calls, feed = [], []


def fake(ticker, start):
    calls.append(start)
    if feed == ["down"]:
        raise OSError("offline")
    return [dict(r) for r in feed if not start or r["date"] >= start], "USD"


C._download = fake
feed[:] = [bar(f"2026-12-{d:02d}", 100, 101, 99, 100) for d in (1, 2, 3)]
check("first load = full", C.ensure_bars("TST")["mode"] == "full" and calls == [None])
check("second load = cache", C.ensure_bars("TST", force=False)["mode"] in ("cache", "incremental"))

drawing = C.create_drawing({"ticker": "tst", "name": "segment", "styles": {"color": "#fff"},
                            "points": [{"timestamp": ms("2026-12-01"), "value": 100}, {"timestamp": ms("2026-12-02"), "value": 90}]})
feed[-1] = bar("2026-12-03", 100, 109, 99, 108)          # the forming bar finished higher
feed.append(bar("2026-12-04", 108, 109, 107, 108))
r = C.ensure_bars("TST", force=True)
check("finished forming bar is not a re-adjustment", r["mode"] == "incremental" and r["rows"][2]["close"] == 108, r["mode"])

feed[:] = [{**b, **{k: b[k] / 2 for k in ("open", "high", "low", "close")}} for b in feed]
r = C.ensure_bars("TST", force=True)
check("split = full re-download", r["mode"] == "full" and r["rows"][0]["close"] == 50)
check("drawing follows the split", [p["value"] for p in C.list_drawings("TST")[0]["points"]] == [50, 45])

feed[:] = ["down"]
r = C.ensure_bars("TST", force=True)
check("offline = cached bars + warning", len(r["rows"]) == 4 and "offline" in r["warning"])
check("offline, nothing cached = upstream error", raises("upstream", C.ensure_bars, "NEW"))
feed[:] = []
check("unknown ticker = not_found", raises("not_found", C.ensure_bars, "NOPE"))

# --- drawings ---------------------------------------------------------------
import re
from pathlib import Path
tools = re.search(r"const TOOLS = \[(.*?)\n\];", (Path(C.__file__).parent / "templates" / "chart.html").read_text(encoding="utf-8"), re.S)[1]
names = set(re.findall(r"^  \['(\w+)'", tools, re.M))
check("every tool on the page can be saved", "priceRange" in names and names <= C.DRAWING_TOOLS, names - C.DRAWING_TOOLS)
did = drawing["id"]
u = C.update_drawing(did, {"locked": True})
check("partial update keeps the rest", u["locked"] and u["styles"] == {"color": "#fff"} and len(u["points"]) == 2)
check("unknown tool rejected", raises("invalid", C.create_drawing, {"ticker": "TST", "name": "x", "points": [{"value": 1}]}))
check("bad point rejected", raises("invalid", C.update_drawing, did, {"points": [{"value": "1"}]}))
check("missing drawing", raises("not_found", C.update_drawing, 999, {"locked": True}))

# --- routes -----------------------------------------------------------------
import api_server

api = api_server.app.test_client()
check("page", api.get("/chart/TST").status_code == 200 and api.get("/chart").status_code == 200)
w = api.get("/chart/pine-worker.js")
check("Pine worker is served without network access",
      w.status_code == 200 and "connect-src 'none'" in w.headers["Content-Security-Policy"] and b"runPine" in w.data)
check("404 unknown ticker", api.get("/api/chart/bars?ticker=NOPE").status_code == 404)
check("400 bad period", api.get("/api/chart/bars?ticker=TST&period=x").status_code == 400)
check("bars payload", api.get("/api/chart/bars?ticker=TST&period=month").get_json()["count"] == 1)
new = api.post("/api/chart/drawings", json={"ticker": "TST", "name": "rayLine", "points": [{"timestamp": 1, "value": 2}]}).get_json()
check("create + list", len(api.get("/api/chart/drawings?ticker=TST").get_json()) == 2)
check("delete one", api.delete(f"/api/chart/drawings/{new['id']}").get_json() == 1)
check("clear", api.delete("/api/chart/drawings?ticker=TST").get_json() == 1 and C.list_drawings("TST") == [])
check("settings round trip", api.post("/api/chart/settings", json={"page": {"log": True}}).get_json() == {"page": {"log": True}})
check("unknown setting rejected", api.post("/api/chart/settings", json={"x": 1}).status_code == 400)

s1 = api.post("/api/chart/scripts", json={"name": " My  RSI ", "code": "//@version=6", "inputs": {"n": 5}}).get_json()
check("script saved, name tidied", s1["name"] == "My RSI" and s1["inputs"] == {"n": 5}, s1)
check("same name (any case) = 409", api.post("/api/chart/scripts", json={"name": "my rsi", "code": "x"}).status_code == 409)
check("empty code / missing name = 400", api.post("/api/chart/scripts", json={"name": "a", "code": " "}).status_code == 400
      and api.post("/api/chart/scripts", json={"code": "x"}).status_code == 400)
u = api.put(f"/api/chart/scripts/{s1['id']}", json={"inputs": {"n": 9}}).get_json()
check("settings-only update keeps the code", u["code"] == "//@version=6" and u["inputs"] == {"n": 9})
check("list has no code", list(api.get("/api/chart/scripts").get_json()[0]) == ["id", "name", "updated_at"])
check("delete script", api.delete(f"/api/chart/scripts/{s1['id']}").get_json() == 1
      and api.get(f"/api/chart/scripts/{s1['id']}").status_code == 404
      and api.put(f"/api/chart/scripts/{s1['id']}", json={"code": "x"}).status_code == 404)

print(f"\n{fails} failure(s)")
sys.exit(1 if fails else 0)
