import sqlite3
import os
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(__file__), "stock_dashboard.db")

# ---------------------------------------------------------------------------
# Date normalisation (kept in sync with api_server.py)
# ---------------------------------------------------------------------------

_DATE_FORMATS = [
    "%Y-%m-%d",
    "%d/%m/%Y", "%d/%m/%y",
    "%m/%d/%Y", "%m/%d/%y",
    "%d-%m-%Y", "%d-%m-%y",
    "%Y/%m/%d",
    "%d.%m.%Y", "%d.%m.%y",
    "%d %b %Y", "%d %B %Y",
    "%b %d, %Y", "%B %d, %Y",
]


def _normalise_date(s):
    if not s:
        return None
    s = str(s).strip()
    if not s:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    # Without a busy timeout, a second connection attempting to write while
    # another connection's transaction is still uncommitted fails instantly
    # with "database is locked" instead of waiting — this app opens nested
    # connections in a few places (e.g. rs_calculator.fetch_universe_prices
    # called from within fetch_data.py's own open transaction).
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def setup_database():
    dropped_signals = False
    with get_connection() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS stocks_daily (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker      TEXT    NOT NULL,
                date        TEXT    NOT NULL,
                open        REAL,
                high        REAL,
                low         REAL,
                close       REAL,
                volume      INTEGER,
                ma6         REAL,
                ma10        REAL,
                ma30        REAL,
                ma50        REAL,
                ma200       REAL,
                high_30d    REAL,
                low_30d     REAL,
                vol_ma10    REAL,
                price_change REAL,
                pct_change  REAL,
                direction   TEXT,
                fetched_at  TEXT,
                UNIQUE(ticker, date)
            );

            CREATE TABLE IF NOT EXISTS holdings (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker          TEXT    NOT NULL UNIQUE,
                stock_name      TEXT,
                avg_buy_price   REAL,
                qty             INTEGER,
                buy_date        TEXT,
                notes           TEXT,
                added_at        TEXT    DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS sold (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker          TEXT    NOT NULL,
                stock_name      TEXT,
                avg_buy_price   REAL,
                qty             INTEGER,
                buy_date        TEXT,
                sell_price      REAL,
                sell_date       TEXT,
                pl_value        REAL,
                notes           TEXT,
                created_at      TEXT    DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS watchlists (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                name       TEXT    NOT NULL UNIQUE,
                created_at TEXT    DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS monitor_list (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                watchlist_id INTEGER NOT NULL DEFAULT 1,
                ticker       TEXT    NOT NULL,
                stock_name   TEXT,
                reason       TEXT,
                comment      TEXT,
                signal_date  TEXT,
                signal_price REAL,
                added_at     TEXT    DEFAULT CURRENT_TIMESTAMP,
                range_low    REAL,             -- user-defined target price range for the "+ Refresh" alert
                range_high   REAL,
                range_hit    INTEGER DEFAULT 0,  -- 1 once a refresh has found the live price inside [range_low, range_high]
                range_hit_at TEXT,              -- when it was FIRST hit; not touched again until Reset
                last_price   REAL,              -- last live price fetched by "+ Refresh" (Yahoo, ~15 min delayed)
                last_checked TEXT,
                UNIQUE(watchlist_id, ticker)
            );

            CREATE TABLE IF NOT EXISTS skipped_stocks (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker      TEXT    NOT NULL,
                reason      TEXT,
                skipped_at  TEXT    DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS extraction_tickers (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker     TEXT    NOT NULL UNIQUE,
                notes      TEXT,
                added_at   TEXT    DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS pattern_scan_results (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                scan_date    TEXT    NOT NULL,
                ticker       TEXT    NOT NULL,
                pattern_name TEXT    NOT NULL,
                signal_detail TEXT,
                signal_date  TEXT,
                close        REAL,
                ma10         REAL,
                ma30         REAL,
                ma50         REAL,
                ma200        REAL,
                ma9          REAL,
                ma21         REAL,
                ma100        REAL,
                volume       INTEGER,
                vol_ma10     REAL,
                high_30d     REAL,
                low_30d      REAL,
                pct_change   REAL,
                squeeze_spread_pct REAL,
                squeeze_days       INTEGER,
                squeeze_fresh      INTEGER,
                scanned_at   TEXT    DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(scan_date, ticker, pattern_name)
            );

            CREATE TABLE IF NOT EXISTS insider_signals (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                filed_date       TEXT NOT NULL,
                transaction_date TEXT NOT NULL,
                ticker           TEXT NOT NULL,
                company_name     TEXT,
                insider_name     TEXT,
                role             TEXT,
                transaction_type TEXT DEFAULT 'Purchase',
                shares           REAL,
                price            REAL,
                total_value      REAL,
                cluster_buy      INTEGER DEFAULT 0,
                flag_10b51       INTEGER DEFAULT 0,
                filing_url       TEXT,
                source           TEXT DEFAULT 'Form 4',
                scan_run_at      TEXT DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(ticker, transaction_date, insider_name, shares)
            );

            CREATE INDEX IF NOT EXISTS idx_stocks_daily_ticker_date
                ON stocks_daily(ticker, date);

            CREATE INDEX IF NOT EXISTS idx_pattern_scan_date
                ON pattern_scan_results(scan_date);

            CREATE TABLE IF NOT EXISTS vcp_signals (
                id                     INTEGER PRIMARY KEY AUTOINCREMENT,
                scan_date              TEXT    NOT NULL,
                ticker                 TEXT    NOT NULL,
                vcp_detected           INTEGER DEFAULT 0,
                num_contractions       INTEGER,
                contraction_depths     TEXT,
                volume_dryup           INTEGER DEFAULT 0,
                pivot_price            REAL,
                suggested_stop         REAL,
                current_price_vs_pivot REAL,
                tightness_pct          REAL,
                close                  REAL,
                scanned_at             TEXT    DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(scan_date, ticker)
            );

            CREATE INDEX IF NOT EXISTS idx_insider_signals_date
                ON insider_signals(transaction_date DESC);
            CREATE INDEX IF NOT EXISTS idx_insider_signals_ticker_type
                ON insider_signals(ticker, transaction_type, transaction_date);

            -- Complete SEC Form 4 store (every filer role, every transaction
            -- code, any size) written by the nightly collector
            -- (nightly_collect.py -> insider_pipeline/main.py --store-all).
            -- insider_signals above stays the filtered high-conviction view.
            CREATE TABLE IF NOT EXISTS insider_trades_all (
                id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                accession          TEXT NOT NULL,
                tx_index           INTEGER NOT NULL,
                filed_date         TEXT,
                transaction_date   TEXT,
                ticker             TEXT,
                company_name       TEXT,
                issuer_cik         TEXT,
                insider_name       TEXT,
                role               TEXT,
                transaction_code   TEXT,
                transaction_type   TEXT,
                acquired_disposed  TEXT,
                shares             REAL,
                price              REAL,
                total_value        REAL,
                shares_owned_after REAL,
                direct_indirect    TEXT,
                flag_10b51         INTEGER DEFAULT 0,
                filing_url         TEXT,
                source             TEXT DEFAULT 'Form 4',
                fetched_at         TEXT DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(accession, tx_index)
            );
            CREATE INDEX IF NOT EXISTS idx_insider_all_ticker_date
                ON insider_trades_all(ticker, transaction_date);
            CREATE INDEX IF NOT EXISTS idx_insider_all_date
                ON insider_trades_all(transaction_date);

            -- SEC Form 144 (proposed insider/affiliate sales), whole market,
            -- one row per filing — written by sec_filings.py (nightly job).
            CREATE TABLE IF NOT EXISTS sec_form144 (
                id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                accession          TEXT NOT NULL UNIQUE,
                form_type          TEXT,
                filed_date         TEXT,
                issuer_cik         TEXT,
                ticker             TEXT,
                company_name       TEXT,
                seller_name        TEXT,
                relationship       TEXT,
                securities_class   TEXT,
                shares_to_sell     REAL,
                market_value       REAL,
                shares_outstanding REAL,
                approx_sale_date   TEXT,
                exchange           TEXT,
                broker             TEXT,
                acquired_how       TEXT,
                acquired_date      TEXT,
                plan_10b51         INTEGER DEFAULT 0,
                plan_adoption_date TEXT,
                remarks            TEXT,
                filing_url         TEXT,
                fetched_at         TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_form144_ticker_date
                ON sec_form144(ticker, filed_date);
            CREATE INDEX IF NOT EXISTS idx_form144_date ON sec_form144(filed_date);

            -- SEC Schedule 13D / 13G (+ amendments): > 5% holders, whole
            -- market, one row per reporting person per filing (sec_filings.py).
            CREATE TABLE IF NOT EXISTS sec_13dg (
                id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                accession          TEXT NOT NULL,
                person_index       INTEGER NOT NULL,
                form_type          TEXT,
                filed_date         TEXT,
                event_date         TEXT,
                issuer_cik         TEXT,
                ticker             TEXT,
                company_name       TEXT,
                cusip              TEXT,
                securities_class   TEXT,
                filer_name         TEXT,
                filer_cik          TEXT,
                person_type        TEXT,
                shares_owned       REAL,
                percent_of_class   REAL,
                sole_voting        REAL,
                shared_voting      REAL,
                sole_dispositive   REAL,
                shared_dispositive REAL,
                rule               TEXT,
                purpose            TEXT,
                filing_url         TEXT,
                fetched_at         TEXT DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(accession, person_index)
            );
            CREATE INDEX IF NOT EXISTS idx_13dg_ticker_date ON sec_13dg(ticker, filed_date);
            CREATE INDEX IF NOT EXISTS idx_13dg_date ON sec_13dg(filed_date);

            -- The 10 ideas of each nightly Morning Brief (daily_brief.py) —
            -- used for "featured before" notes and the track-record table.
            CREATE TABLE IF NOT EXISTS daily_report_picks (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                as_of        TEXT NOT NULL,
                rank         INTEGER,
                ticker       TEXT NOT NULL,
                score        REAL,
                tech_score   REAL,
                smart_score  REAL,
                close        REAL,
                headline     TEXT,
                tags         TEXT,
                risks        TEXT,
                created_at   TEXT DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(as_of, ticker)
            );

            -- Intraday monitor alerts (intraday_monitor.py, hourly in US hours).
            CREATE TABLE IF NOT EXISTS intraday_alerts (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                trade_date  TEXT NOT NULL,
                ticker      TEXT NOT NULL,
                alert_type  TEXT NOT NULL,
                scope       TEXT,
                price       REAL,
                change_pct  REAL,
                vol_pace    REAL,
                level       REAL,
                detail      TEXT,
                first_seen  TEXT,
                last_seen   TEXT,
                UNIQUE(trade_date, ticker, alert_type)
            );
            CREATE INDEX IF NOT EXISTS idx_intraday_alerts_date ON intraday_alerts(trade_date);

            -- Latest live quote per ticker from the hourly intraday monitor (whole-market
            -- batch quotes). Display only (Data tab "Live" columns) — never mixed into
            -- the daily bar tables, which hold closed sessions only.
            CREATE TABLE IF NOT EXISTS live_quotes (
                ticker      TEXT PRIMARY KEY,
                trade_date  TEXT NOT NULL,           -- ET session date of the quote
                price       REAL,
                prev_close  REAL,
                change_pct  REAL,
                volume      REAL,
                quote_time  TEXT,                    -- ET 'YYYY-MM-DD HH:MM'
                market_state TEXT,                   -- Yahoo: PRE / REGULAR / POST / CLOSED
                updated_at  TEXT
            );

            -- Factor & Sector Rotation (rotation.py). Raw adjusted closes, stored apart
            -- from everything computed from them.
            CREATE TABLE IF NOT EXISTS rotation_prices (
                ticker      TEXT NOT NULL,
                date        TEXT NOT NULL,
                close       REAL NOT NULL,
                volume      REAL,
                fetched_at  TEXT,
                PRIMARY KEY (ticker, date)
            );
            -- Computed daily series (rebuilt by rotation.recompute(), no download needed).
            CREATE TABLE IF NOT EXISTS rotation_series (
                series_id   TEXT NOT NULL,
                date        TEXT NOT NULL,
                kind        TEXT NOT NULL,          -- factor | sector
                long_ret    REAL,
                short_ret   REAL,
                spread      REAL,                   -- long_ret - short_ret
                zscore      REAL,                   -- vs the 60 days BEFORE date
                rs_ratio    REAL,
                rs_momentum REAL,
                PRIMARY KEY (series_id, date)
            );
            CREATE INDEX IF NOT EXISTS idx_rotation_series_date ON rotation_series(date);
            -- Regime episodes; end_date NULL = current.
            CREATE TABLE IF NOT EXISTS rotation_regimes (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                regime      TEXT NOT NULL,          -- defensive | risk_on | momentum_crash | neutral
                start_date  TEXT NOT NULL,
                end_date    TEXT,
                days        INTEGER,
                detail      TEXT,                   -- JSON z-scores on the start day
                detected_at TEXT
            );
            CREATE TABLE IF NOT EXISTS rotation_meta (
                key   TEXT PRIMARY KEY,
                value TEXT
            );
            -- Extension point (not used yet): 13F / FINRA short interest / CFTC COT series.
            CREATE TABLE IF NOT EXISTS rotation_ext_series (
                source     TEXT NOT NULL,
                series_id  TEXT NOT NULL,
                date       TEXT NOT NULL,
                value      REAL,
                PRIMARY KEY (source, series_id, date)
            );

            -- Trade Journal (journal.py): one row per trade idea / position with its
            -- Pre-Trade Check + Post-Trade Review; executions live in journal_fills
            -- and P/L / holding days are recomputed from them.
            CREATE TABLE IF NOT EXISTS journal_trades (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker           TEXT NOT NULL,
                side             TEXT DEFAULT 'LONG',
                status           TEXT NOT NULL,      -- cooling|planned|open|closed|reviewed|cancelled
                created_at       TEXT,
                planned_date     TEXT,
                cooldown_until   TEXT,               -- ET; news-driven plans
                confirmed_at     TEXT,
                thesis           TEXT,
                setup_type       TEXT,               -- breakout|pullback|event|other
                setup_other      TEXT,
                entry_price      REAL,               -- planned entry
                shares           REAL,               -- planned shares
                order_type       TEXT,
                commission_est   REAL,
                price_at_check   REAL,
                day_high         REAL,
                day_low          REAL,
                support_price    REAL,
                support_source   TEXT,               -- prior_low|ma|volume
                support_note     TEXT,
                resistance_price REAL,
                dist_support_pct REAL,               -- (entry - support) / entry * 100
                support_tested   INTEGER,
                stab_signs       TEXT,               -- JSON list
                stop_price       REAL,
                target_price     REAL,
                rr_ratio         REAL,
                position_pct     REAL,
                max_loss         REAL,
                max_loss_pct     REAL,
                capital_at_check REAL,
                events           TEXT,               -- JSON [{date,type,label}] inside the window
                earnings_date    TEXT,
                news_driven      INTEGER,
                event_developing INTEGER,
                event_stabilized INTEGER,
                chasing          INTEGER,            -- self-declared
                chase_auto       INTEGER,            -- detected
                chase_reasons    TEXT,
                accept_no_fill   INTEGER,
                warnings         TEXT,               -- JSON [{code,msg}] at save time
                risk_ack         INTEGER DEFAULT 0,
                pre_check_done   INTEGER DEFAULT 1,  -- 0 = retrospective entry
                check_snapshot   TEXT,               -- JSON market data at check time
                followed_plan    INTEGER,
                error_tags       TEXT,               -- JSON list of codes
                error_other      TEXT,
                review_notes     TEXT,
                lesson           TEXT,
                reviewed_at      TEXT,
                net_shares       REAL DEFAULT 0,
                avg_cost         REAL,
                realized_pl      REAL,
                realized_pl_pct  REAL,
                holding_days     INTEGER,
                opened_at        TEXT,
                closed_at        TEXT,
                notes            TEXT,
                updated_at       TEXT
            );
            CREATE TABLE IF NOT EXISTS journal_fills (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                trade_id    INTEGER NOT NULL REFERENCES journal_trades(id) ON DELETE CASCADE,
                side        TEXT NOT NULL,           -- BUY | SELL
                filled_at   TEXT NOT NULL,           -- 'YYYY-MM-DD HH:MM'
                shares      REAL NOT NULL,
                price       REAL NOT NULL,
                commission  REAL DEFAULT 0,
                order_type  TEXT,
                note        TEXT,
                created_at  TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_journal_fills_trade ON journal_fills(trade_id);
            CREATE TABLE IF NOT EXISTS journal_settings (
                key   TEXT PRIMARY KEY,
                value TEXT
            );

            -- Interactive chart page (chart_data.py, /chart/<ticker>). Its own long,
            -- consistently auto-adjusted daily history - separate from stocks_daily /
            -- universe_prices, which only hold ~3 years spliced across fetches.
            CREATE TABLE IF NOT EXISTS chart_bars (
                ticker  TEXT NOT NULL,
                date    TEXT NOT NULL,             -- 'YYYY-MM-DD' (exchange session date)
                open    REAL, high REAL, low REAL, close REAL, volume REAL,
                PRIMARY KEY (ticker, date)
            );
            CREATE TABLE IF NOT EXISTS chart_meta (
                ticker      TEXT PRIMARY KEY,
                first_date  TEXT,
                last_date   TEXT,
                last_fetch  TEXT,                  -- UTC ISO time of the last successful download
                full_fetch  TEXT,                  -- UTC ISO time of the last full-history download
                currency    TEXT,
                last_error  TEXT
            );
            CREATE TABLE IF NOT EXISTS chart_settings (
                key   TEXT PRIMARY KEY,
                value TEXT                         -- JSON
            );
            CREATE TABLE IF NOT EXISTS chart_drawings (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker      TEXT NOT NULL,
                name        TEXT NOT NULL,         -- KLineChart overlay name
                points      TEXT NOT NULL,         -- JSON [{timestamp (ms), value (price)}]
                styles      TEXT,                  -- JSON overlay styles
                extend_data TEXT,                  -- JSON (text notes etc.)
                locked      INTEGER DEFAULT 0,
                visible     INTEGER DEFAULT 1,
                created_at  TEXT,
                updated_at  TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_chart_drawings_ticker ON chart_drawings(ticker);
            -- Saved Pine Scripts of the chart page
            CREATE TABLE IF NOT EXISTS chart_scripts (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                name        TEXT NOT NULL UNIQUE COLLATE NOCASE,
                code        TEXT NOT NULL,
                inputs      TEXT NOT NULL DEFAULT '{}',   -- JSON {input name: value}, changed settings only
                created_at  TEXT,
                updated_at  TEXT
            );

            -- One row per nightly_collect.py run (what ran, how it went).
            CREATE TABLE IF NOT EXISTS data_collection_runs (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at   TEXT NOT NULL,
                finished_at  TEXT,
                job          TEXT NOT NULL,
                status       TEXT,
                detail       TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_vcp_signals_date
                ON vcp_signals(scan_date);

            CREATE TABLE IF NOT EXISTS ticker_universe (
                ticker      TEXT PRIMARY KEY,
                source      TEXT,              -- 'sp500' / 'russell1000' / 'both'
                added_date  TEXT,
                is_active   INTEGER DEFAULT 1
            );

            CREATE INDEX IF NOT EXISTS idx_ticker_universe_active
                ON ticker_universe(is_active);

            CREATE TABLE IF NOT EXISTS universe_prices (
                ticker      TEXT NOT NULL,
                date        TEXT NOT NULL,
                close       REAL,
                fetched_at  TEXT,
                PRIMARY KEY (ticker, date)
            );

            CREATE INDEX IF NOT EXISTS idx_universe_prices_date
                ON universe_prices(date);

            CREATE TABLE IF NOT EXISTS rs_ratings (
                ticker         TEXT NOT NULL,
                date           TEXT NOT NULL,
                rs_score       REAL,
                rs_rating      INTEGER,        -- 1-99
                rs_line_value  REAL,
                rs_line_trend  TEXT,           -- 'up' / 'down'
                rs_leader      INTEGER,        -- 1 when rs_rating>=70 AND rs_line_trend='up'
                created_at     TEXT DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (ticker, date)
            );

            CREATE INDEX IF NOT EXISTS idx_rs_ratings_date_rating
                ON rs_ratings(date, rs_rating);

            CREATE TABLE IF NOT EXISTS universe_meta (
                id                 INTEGER PRIMARY KEY CHECK (id = 1),
                last_refresh_date  TEXT,
                sp500_count        INTEGER,
                russell1000_count  INTEGER,
                overlap_count      INTEGER,
                total_active       INTEGER
            );

            -- Volume Surge strategy (Scenario A) workflow — see surge_strategy.py.
            -- status: watching -> armed -> triggered -> bought   (auto: watching/armed/
            -- triggered/expired; user-set: bought/dismissed)
            CREATE TABLE IF NOT EXISTS surge_signals (
                id                INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker            TEXT NOT NULL,
                surge_date        TEXT NOT NULL,
                surge_close       REAL NOT NULL,
                surge_vol_ratio   REAL,
                status            TEXT NOT NULL,
                drop_date         TEXT,
                buy_level         REAL,            -- limit-buy price (= surge_close)
                window_days_left  INTEGER,         -- trading days left in the 5-day buy window
                trigger_date      TEXT,            -- first day High reached buy_level
                note              TEXT,
                last_price        REAL,            -- latest price seen by the live monitor
                price_asof        TEXT,            -- bar date that price belongs to
                price_is_live     INTEGER DEFAULT 0,  -- 1 = today's still-forming bar
                last_checked      TEXT,
                first_seen        TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at        TEXT DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(ticker, surge_date)
            );

            CREATE INDEX IF NOT EXISTS idx_surge_signals_status
                ON surge_signals(status);

            -- Positions the user has marked as actually bought (phase 2+).
            -- Index joins / leaves, entered by hand in the Surge tab: a surge on the last trading day before
            -- effective_date gets a REBAL badge (market_events.py). Information only.
            CREATE TABLE IF NOT EXISTS index_changes (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker          TEXT NOT NULL,
                index_name      TEXT NOT NULL,
                action          TEXT NOT NULL CHECK (action IN ('join','leave')),
                effective_date  TEXT NOT NULL,         -- first day the change applies, 'YYYY-MM-DD'
                note            TEXT,
                created_at      TEXT DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(ticker, index_name, effective_date)
            );

            CREATE TABLE IF NOT EXISTS surge_positions (
                id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                signal_id          INTEGER UNIQUE REFERENCES surge_signals(id) ON DELETE CASCADE,
                ticker             TEXT NOT NULL,
                surge_date         TEXT NOT NULL,
                surge_close        REAL NOT NULL,
                buy_date           TEXT NOT NULL,
                buy_price          REAL NOT NULL,
                shares             REAL,
                partial_target     REAL,           -- surge_close * (1 + PARTIAL_TARGET_PCT)
                partial_date       TEXT,
                partial_price      REAL,
                status             TEXT NOT NULL DEFAULT 'holding',  -- holding / partial_sold / closed
                exit_date          TEXT,
                exit_price         REAL,
                exit_reason        TEXT,
                last_price         REAL,
                last_ma21          REAL,
                last_checked       TEXT,
                alert_state        TEXT DEFAULT 'ok',  -- ok / below_ma21 / sell
                ma21_break_date    TEXT,           -- day whose close broke MA21 (sell = next open confirmed)
                alert_note         TEXT,
                target_hit_date    TEXT,           -- first day close (or intraday) reached partial_target
                price_asof         TEXT,           -- bar date last_price belongs to
                price_is_live      INTEGER DEFAULT 0,  -- 1 = today's still-forming bar
                note               TEXT,
                created_at         TEXT DEFAULT CURRENT_TIMESTAMP
            );
        """)
        dropped_signals = _migrate(conn)
    if dropped_signals:
        with get_connection() as conn:
            conn.execute("VACUUM")
        print("  Reclaimed disk space from dropped breakout_signals table.")
    print(f"Database ready at: {DB_PATH}")


def _fix_existing_dates(conn):
    """Normalise any non-YYYY-MM-DD dates already stored in the database."""
    targets = [
        ("holdings",    ["buy_date"]),
        ("sold",        ["buy_date", "sell_date"]),
        ("monitor_list",["signal_date"]),
    ]
    fixed = 0
    for table, cols in targets:
        # Skip if table doesn't exist yet
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if not exists:
            continue
        for col in cols:
            col_exists = any(
                row[1] == col
                for row in conn.execute(f"PRAGMA table_info({table})")
            )
            if not col_exists:
                continue
            rows = conn.execute(
                f"SELECT id, {col} FROM {table} "
                f"WHERE {col} IS NOT NULL AND {col} NOT LIKE '____-__-__'"
            ).fetchall()
            for row in rows:
                normalised = _normalise_date(row[1])
                conn.execute(
                    f"UPDATE {table} SET {col} = ? WHERE id = ?",
                    (normalised, row[0])
                )
                fixed += 1
    if fixed:
        print(f"  Date fix: normalised {fixed} date value(s) to YYYY-MM-DD.")


def _migrate(conn):
    """Add columns / tables introduced after initial release without dropping existing data.
    Returns True if breakout_signals was dropped this run (caller should VACUUM)."""
    existing_cols = {
        "holdings": {row[1] for row in conn.execute("PRAGMA table_info(holdings)")},
        "sold":     {row[1] for row in conn.execute("PRAGMA table_info(sold)")},
    }
    if "buy_date" not in existing_cols["holdings"]:
        conn.execute("ALTER TABLE holdings ADD COLUMN buy_date TEXT")
    if "buy_date" not in existing_cols["sold"]:
        conn.execute("ALTER TABLE sold ADD COLUMN buy_date TEXT")

    monitor_cols = {row[1] for row in conn.execute("PRAGMA table_info(monitor_list)")}
    if "signal_date" not in monitor_cols:
        conn.execute("ALTER TABLE monitor_list ADD COLUMN signal_date TEXT")
    if "signal_price" not in monitor_cols:
        conn.execute("ALTER TABLE monitor_list ADD COLUMN signal_price REAL")
    if "comment" not in monitor_cols:
        conn.execute("ALTER TABLE monitor_list ADD COLUMN comment TEXT")

    existing_tables = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}

    # breakout_signals is unused (signals are computed live from stocks_daily) — drop it
    dropped_signals = False
    if "breakout_signals" in existing_tables:
        conn.execute("DROP TABLE breakout_signals")
        existing_tables.discard("breakout_signals")
        dropped_signals = True
        print("  Migration: dropped unused breakout_signals table.")

    # Add watchlists table and migrate monitor_list to support multiple watchlists
    if "watchlists" not in existing_tables:
        conn.execute("""
            CREATE TABLE watchlists (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                name       TEXT    NOT NULL UNIQUE,
                created_at TEXT    DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("INSERT OR IGNORE INTO watchlists (id, name) VALUES (1, 'Default')")

    if "watchlist_id" not in monitor_cols:
        # Recreate monitor_list with watchlist_id and new UNIQUE(watchlist_id, ticker)
        conn.execute("""
            CREATE TABLE monitor_list_new (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                watchlist_id INTEGER NOT NULL DEFAULT 1,
                ticker       TEXT    NOT NULL,
                stock_name   TEXT,
                reason       TEXT,
                comment      TEXT,
                signal_date  TEXT,
                signal_price REAL,
                added_at     TEXT    DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(watchlist_id, ticker)
            )
        """)
        conn.execute("""
            INSERT INTO monitor_list_new
                (id, watchlist_id, ticker, stock_name, reason, comment, signal_date, signal_price, added_at)
            SELECT id, 1, ticker, stock_name, reason, comment, signal_date, signal_price, added_at
            FROM monitor_list
        """)
        conn.execute("DROP TABLE monitor_list")
        conn.execute("ALTER TABLE monitor_list_new RENAME TO monitor_list")
        print("  Migration: monitor_list upgraded to support multiple watchlists.")

    # Ensure Default watchlist always exists
    conn.execute("INSERT OR IGNORE INTO watchlists (id, name) VALUES (1, 'Default')")

    # monitor_list target-price-range columns (added after the table first shipped). Queried fresh here
    # since the block above may have just recreated the table via the old-schema migration path.
    monitor_cols_now = {row[1] for row in conn.execute("PRAGMA table_info(monitor_list)")}
    for col, typ in (("range_low", "REAL"), ("range_high", "REAL"), ("range_hit", "INTEGER DEFAULT 0"),
                     ("range_hit_at", "TEXT"), ("last_price", "REAL"), ("last_checked", "TEXT")):
        if col not in monitor_cols_now:
            conn.execute(f"ALTER TABLE monitor_list ADD COLUMN {col} {typ}")

    # surge_positions live-monitor columns (added after the table first shipped)
    surge_pos_cols = {row[1] for row in conn.execute("PRAGMA table_info(surge_positions)")}
    for col, typ in (("alert_note", "TEXT"), ("target_hit_date", "TEXT"),
                     ("price_asof", "TEXT"), ("price_is_live", "INTEGER DEFAULT 0")):
        if surge_pos_cols and col not in surge_pos_cols:
            conn.execute(f"ALTER TABLE surge_positions ADD COLUMN {col} {typ}")

    # Morning Brief key levels (used by intraday_monitor.py alerts)
    pick_cols = {row[1] for row in conn.execute("PRAGMA table_info(daily_report_picks)")}
    for col in ("stop_level", "support_level", "resistance_level"):
        if pick_cols and col not in pick_cols:
            conn.execute(f"ALTER TABLE daily_report_picks ADD COLUMN {col} REAL")

    surge_sig_cols = {row[1] for row in conn.execute("PRAGMA table_info(surge_signals)")}
    for col, typ in (("last_price", "REAL"), ("price_asof", "TEXT"),
                     ("price_is_live", "INTEGER DEFAULT 0"), ("last_checked", "TEXT")):
        if surge_sig_cols and col not in surge_sig_cols:
            conn.execute(f"ALTER TABLE surge_signals ADD COLUMN {col} {typ}")

    pattern_cols = {row[1] for row in conn.execute("PRAGMA table_info(pattern_scan_results)")}
    if "mom_15d_start" not in pattern_cols:
        conn.execute("ALTER TABLE pattern_scan_results ADD COLUMN mom_15d_start REAL")
    if "mom_15d_gain_pct" not in pattern_cols:
        conn.execute("ALTER TABLE pattern_scan_results ADD COLUMN mom_15d_gain_pct REAL")
    if "ma9" not in pattern_cols:
        conn.execute("ALTER TABLE pattern_scan_results ADD COLUMN ma9 REAL")
    if "ma21" not in pattern_cols:
        conn.execute("ALTER TABLE pattern_scan_results ADD COLUMN ma21 REAL")
    if "ma100" not in pattern_cols:
        conn.execute("ALTER TABLE pattern_scan_results ADD COLUMN ma100 REAL")
    if "squeeze_spread_pct" not in pattern_cols:
        conn.execute("ALTER TABLE pattern_scan_results ADD COLUMN squeeze_spread_pct REAL")
    if "squeeze_days" not in pattern_cols:
        conn.execute("ALTER TABLE pattern_scan_results ADD COLUMN squeeze_days INTEGER")
    if "squeeze_fresh" not in pattern_cols:
        conn.execute("ALTER TABLE pattern_scan_results ADD COLUMN squeeze_fresh INTEGER")

    existing_tables = {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}
    if "extraction_tickers" not in existing_tables:
        conn.execute("""
            CREATE TABLE extraction_tickers (
                id       INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker   TEXT    NOT NULL UNIQUE,
                notes    TEXT,
                added_at TEXT    DEFAULT CURRENT_TIMESTAMP
            )
        """)

    if "pattern_scan_results" not in existing_tables:
        conn.execute("""
            CREATE TABLE pattern_scan_results (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                scan_date    TEXT    NOT NULL,
                ticker       TEXT    NOT NULL,
                pattern_name TEXT    NOT NULL,
                signal_detail TEXT,
                signal_date  TEXT,
                close        REAL,
                ma10         REAL,
                ma30         REAL,
                ma50         REAL,
                ma200        REAL,
                ma9          REAL,
                ma21         REAL,
                ma100        REAL,
                volume       INTEGER,
                vol_ma10     REAL,
                high_30d     REAL,
                low_30d      REAL,
                pct_change   REAL,
                mom_15d_start    REAL,
                mom_15d_gain_pct REAL,
                squeeze_spread_pct REAL,
                squeeze_days       INTEGER,
                squeeze_fresh      INTEGER,
                scanned_at   TEXT    DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(scan_date, ticker, pattern_name)
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_pattern_scan_date "
            "ON pattern_scan_results(scan_date)"
        )

    if "insider_signals" not in existing_tables:
        conn.execute("""
            CREATE TABLE insider_signals (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                filed_date       TEXT NOT NULL,
                transaction_date TEXT NOT NULL,
                ticker           TEXT NOT NULL,
                company_name     TEXT,
                insider_name     TEXT,
                role             TEXT,
                transaction_type TEXT DEFAULT 'Purchase',
                shares           REAL,
                price            REAL,
                total_value      REAL,
                cluster_buy      INTEGER DEFAULT 0,
                flag_10b51       INTEGER DEFAULT 0,
                filing_url       TEXT,
                source           TEXT DEFAULT 'Form 4',
                scan_run_at      TEXT DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(ticker, transaction_date, insider_name, shares)
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_insider_signals_date "
            "ON insider_signals(transaction_date DESC)"
        )

    if "congress_trades" not in existing_tables:
        conn.execute("""
            CREATE TABLE congress_trades (
                id                INTEGER PRIMARY KEY AUTOINCREMENT,
                tx_date           TEXT NOT NULL,
                filed_date        TEXT,
                ticker            TEXT,
                company           TEXT,
                politician_name   TEXT NOT NULL,
                chamber           TEXT,
                party             TEXT,
                state_or_district TEXT,
                role              TEXT,
                type              TEXT,
                amount_range      TEXT,
                source            TEXT,
                filing_url        TEXT,
                cluster_buy       INTEGER DEFAULT 0,
                dedup_key         TEXT UNIQUE,
                fetched_at        TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_congress_trades_date "
            "ON congress_trades(tx_date DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_congress_trades_ticker "
            "ON congress_trades(ticker)"
        )

    stocks_daily_cols = {row[1] for row in conn.execute("PRAGMA table_info(stocks_daily)")}
    if "rsi14" not in stocks_daily_cols:
        try:
            conn.execute("ALTER TABLE stocks_daily ADD COLUMN rsi14 REAL")
        except Exception:
            pass

    # Minervini Trend Template columns
    _tt_cols = {
        "ma100":       "REAL",
        "ma150":       "REAL",
        "high_52wk":   "REAL",
        "low_52wk":    "REAL",
        "low_alltime": "REAL",
        "low_alltime_date": "TEXT",
        "rs_raw":      "REAL",
        "rs_rank":     "INTEGER",
        "c1":          "INTEGER",
        "c2":          "INTEGER",
        "c3":          "INTEGER",
        "c4":          "INTEGER",
        "c5":          "INTEGER",
        "c6":          "INTEGER",
        "c7":          "INTEGER",
        "c8":          "INTEGER",
        "trend_score": "INTEGER",
    }
    for col, typ in _tt_cols.items():
        if col not in stocks_daily_cols:
            conn.execute(f"ALTER TABLE stocks_daily ADD COLUMN {col} {typ}")

    # universe_prices: widen from Close-only to full OHLCV + the same
    # indicator/Trend Template columns stocks_daily has, so MAs/Trend
    # Template can be computed for the full S&P500+Russell1000 universe too.
    universe_prices_cols = {row[1] for row in conn.execute("PRAGMA table_info(universe_prices)")}
    _up_cols = {
        "open":        "REAL",
        "high":        "REAL",
        "low":         "REAL",
        "volume":      "INTEGER",
        "ma6":         "REAL",
        "ma10":        "REAL",
        "ma30":        "REAL",
        "ma50":        "REAL",
        "ma150":       "REAL",
        "ma200":       "REAL",
        "high_30d":    "REAL",
        "low_30d":     "REAL",
        "high_52wk":   "REAL",
        "low_52wk":    "REAL",
        "low_alltime": "REAL",
        "low_alltime_date": "TEXT",
        "vol_ma10":    "REAL",
        "price_change": "REAL",
        "pct_change":  "REAL",
        "direction":   "TEXT",
        "rsi14":       "REAL",
        "rs_raw":      "REAL",
        "rs_rank":     "INTEGER",
        "c1":          "INTEGER",
        "c2":          "INTEGER",
        "c3":          "INTEGER",
        "c4":          "INTEGER",
        "c5":          "INTEGER",
        "c6":          "INTEGER",
        "c7":          "INTEGER",
        "c8":          "INTEGER",
        "trend_score": "INTEGER",
    }
    for col, typ in _up_cols.items():
        if col not in universe_prices_cols:
            conn.execute(f"ALTER TABLE universe_prices ADD COLUMN {col} {typ}")

    # skipped_stocks: keep at most one row per ticker (was growing unbounded — one
    # row per failed/skipped fetch attempt, even repeat attempts on the same day)
    idx_exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_skipped_stocks_ticker'"
    ).fetchone()
    if not idx_exists:
        conn.execute("""
            DELETE FROM skipped_stocks
            WHERE id NOT IN (SELECT MAX(id) FROM skipped_stocks GROUP BY ticker)
        """)
        conn.execute(
            "CREATE UNIQUE INDEX idx_skipped_stocks_ticker ON skipped_stocks(ticker)"
        )
        print("  Migration: deduplicated skipped_stocks and enforced one row per ticker.")

    _fix_existing_dates(conn)
    return dropped_signals


if __name__ == "__main__":
    setup_database()
