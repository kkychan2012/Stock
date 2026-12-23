/* Tests for the Pine Script engine wiring (static/chart/pine_worker.js + the vendored PineTS):
 * runs every script in scripts/pine_samples and compares the numbers with independent
 * implementations of the same formulas. No network, no database.
 *
 * Run from the project root:  node scripts/test_pine.js
 */
'use strict';
const fs = require('fs'), path = require('path');
const root = path.join(__dirname, '..');
require('vm').runInThisContext(fs.readFileSync(path.join(root, 'static/vendor/pinets-0.13.2/pinets.min.browser.js'), 'utf8'));  // as a browser script
const lib = PineTSLib;
const W = require(path.join(root, 'static/chart/pine_worker.js'));
const DAY = 864e5;
let fails = 0;
function check(name, ok, extra) { console.log((ok ? 'PASS ' : 'FAIL ') + name + (ok || extra === undefined ? '' : `  [${JSON.stringify(extra)}]`)); if (!ok) fails++; }

// deterministic price series on weekdays
function series(seed, n) {
  let s = seed, p = 100; const out = [];
  const rnd = () => (s = (s * 16807) % 2147483647) / 2147483647;
  for (let t = Date.UTC(2023, 0, 2); out.length < n; t += DAY) {
    if ([0, 6].includes(new Date(t).getUTCDay())) continue;
    const o = p * (1 + (rnd() - .5) * .01), c = o * (1 + (rnd() - .49) * .04);
    out.push({timestamp: t, open: o, high: Math.max(o, c) * (1 + rnd() * .01), low: Math.min(o, c) * (1 - rnd() * .01), close: c, volume: Math.round(1e6 * (1 + rnd()))});
    p = c;
  }
  return out;
}
const bars = series(42, 600), spy = series(7, 600);
const H = bars.map(b => b.high), L = bars.map(b => b.low), C = bars.map(b => b.close), V = bars.map(b => b.volume);
const win = (a, i, n) => i + 1 >= n ? a.slice(i + 1 - n, i + 1) : null;
const roll = (a, n, f) => a.map((_, i) => { const w = win(a, i, n); return w && w.every(x => x != null) ? f(w, i) : null; });
const mean = w => w.reduce((x, y) => x + y, 0) / w.length;
const sma = (a, n) => roll(a, n, mean);
function smooth(a, n, k) {                      // EMA / RMA seeded with the SMA of the first n values
  const st = a.findIndex(x => x != null), out = a.map(() => null);
  for (let i = st + n - 1; i < a.length; i++) out[i] = i === st + n - 1 ? mean(a.slice(st, st + n)) : a[i] * k + out[i - 1] * (1 - k);
  return out;
}
const ema = (a, n) => smooth(a, n, 2 / (n + 1)), rma = (a, n) => smooth(a, n, 1 / n);
const wma = (a, n) => roll(a, n, w => w.reduce((s, x, i) => s + x * (i + 1), 0) / (n * (n + 1) / 2));
const sub = (a, b, f = (x, y) => x - y) => a.map((x, i) => x == null || b[i] == null ? null : f(x, b[i]));
const chg = C.map((c, i) => i ? c - C[i - 1] : null);
const tr = C.map((_, i) => i ? Math.max(H[i], C[i - 1]) - Math.min(L[i], C[i - 1]) : H[0] - L[0]);
function same(name, plot, ref, from = 0) {
  if (!plot) return check(name, false, 'plot missing');
  let worst = 0, n = 0;
  ref.forEach((r, i) => { if (i < from) return; const v = plot.values[i];
    if ((r == null) !== (v == null)) { worst = Infinity; return; }
    if (r != null) { n++; worst = Math.max(worst, Math.abs(v - r) / Math.max(1, Math.abs(r))); } });
  check(name, n > 50 && worst < 1e-6, {worst, n});
}
const src = f => fs.readFileSync(path.join(__dirname, 'pine_samples', f), 'utf8');
const run = (code, extra) => W.runPine(lib, {code, ticker: 'TST', period: 'day', currency: 'USD', bars, ...extra},
  async t => { if (t === 'SPY') return spy; if (t === 'TST') return bars; throw new Error('No price data for ' + t); });
const fail = async (code) => { try { await run(code); return null; } catch (e) { return W.friendly(e); } };

(async () => {
  const P = r => Object.fromEntries(r.plots.map(p => [p.title, p]));
  let r = await run(src('01_ma_ribbon.pine')), p = P(r);
  same('EMA', p.EMA, ema(C, 21)); same('SMA', p.SMA, sma(C, 50)); same('WMA', p.WMA, wma(C, 10));
  check('per-bar colours, fill and overlay', r.overlay && Array.isArray(p.EMA.color) && r.fills.length === 1 && r.fills[0].a === 'EMA');

  check('v4 script gets a clear message', /Pine v4/.test(await fail(src('02_rsi_v4.pine'))));

  r = await run(src('03_macd.pine')); p = P(r);
  const m = sub(ema(C, 12), ema(C, 26)), sig = ema(m, 9);
  same('MACD', p.MACD, m); same('MACD signal', p.Signal, sig); same('MACD histogram', p.Hist, sub(m, sig));
  check('columns style + hline', p.Hist.style === 'columns' && r.hlines[0].value === 0);

  r = await run(src('04_supertrend.pine')); p = P(r);
  const atr = rma(tr, 10), st = [], dir = []; let up, dn;
  C.forEach((c, i) => {
    if (atr[i] == null) { st.push(null); dir.push(null); return; }
    const mid = (H[i] + L[i]) / 2; let u = mid + 3 * atr[i], l = mid - 3 * atr[i];
    const first = atr[i - 1] == null;
    if (!first) { l = l > dn || C[i - 1] < dn ? l : dn; u = u < up || C[i - 1] > up ? u : up; }
    const d = first ? 1 : st[i - 1] === up ? (c > u ? -1 : 1) : (c < l ? 1 : -1);
    up = u; dn = l; dir.push(d); st.push(d === -1 ? l : u);
  });
  same('Supertrend up line', p.Up, st.map((x, i) => dir[i] < 0 ? x : null), 10);
  same('Supertrend down line', p.Down, st.map((x, i) => dir[i] > 0 ? x : null), 10);
  const buys = dir.map((d, i) => i > 10 && d < dir[i - 1] ? i : -1).filter(i => i >= 0);
  check('buy markers on the flip bars', JSON.stringify(r.shapes[0].pts.map(x => x.i)) === JSON.stringify(buys) && r.shapes[0].pts[0].shape === 'label_up', buys);

  r = await run(src('05_bb_squeeze.pine')); p = P(r);
  const sd = roll(C, 20, w => Math.sqrt(mean(w.map(x => (x - mean(w)) ** 2))));
  same('Bollinger upper', p.Upper, sub(sma(C, 20), sd, (a, b) => a + 2 * b));
  const rng = sma(tr, 20), sq = C.map((_, i) => sd[i] != null && 2 * sd[i] < 1.5 * rng[i]);
  check('squeeze background bars', r.bgs[0].color.every((c, i) => !!c === sq[i]) && sq.some(Boolean));

  r = await run(src('06_var_loop.pine')); p = P(r);
  same('for loop average', p.LoopAvg, sma(C, 10));
  let o = 0; same('var accumulation (OBV)', p.OBV, C.map((c, i) => o += i ? Math.sign(chg[i]) * V[i] : 0));
  same('array average', p.ArrAvg, C.map((_, i) => mean(C.slice(Math.max(0, i - 4), i + 1))));

  r = await run(src('07_htf.pine')); p = P(r);
  const wk = W.rollBars(bars, 'W'), ws = sma(wk.map(b => b.close), 10);
  const wref = bars.map(b => { let k = -1; wk.forEach((w, j) => { if (w.closeTime <= b.timestamp + DAY) k = j; }); return k < 0 ? null : ws[k]; });
  same('request.security weekly, no look-ahead', p.WeeklySMA, wref);
  same('request.security other symbol', p.RS, C.map((c, i) => c / spy[i].close));

  r = await run(src('08_pivots_labels.pine')); p = P(r);
  let last = null; const ph = H.map((_, i) => { const j = i - 5; if (j >= 5 && H.slice(j - 5, j + 6).every((x, k) => k === 5 || x < H[j])) last = H[j]; return last; });
  same('pivot highs', p.PH, ph);
  check('labels and lines returned', r.labels.length > 10 && r.lines.length > 5 && r.labels[0].main);

  r = await run(src('09_oscillators.pine')); p = P(r);
  const hh = (n) => roll(H, n, w => Math.max(...w)), ll = n => roll(L, n, w => Math.min(...w));
  same('Stochastic', p.Stoch, C.map((c, i) => hh(14)[i] == null ? null : 100 * (c - ll(14)[i]) / (hh(14)[i] - ll(14)[i])));
  same('CCI', p.CCI, roll(C, 20, (w) => { const a = mean(w); return (w[19] - a) / (.015 * mean(w.map(x => Math.abs(x - a)))); }));
  const tp = C.map((c, i) => (H[i] + L[i] + c) / 3), flow = s => tp.map((t, i) => i ? (Math.sign(t - tp[i - 1]) === s ? t * V[i] : 0) : 0);
  same('MFI', p.MFI, sub(roll(flow(1), 14, mean), roll(flow(-1), 14, mean), (a, b) => 100 - 100 / (1 + a / b)), 20);
  same('ATR', p.ATR, rma(tr, 14));
  same('HMA', p.HMA, wma(sub(wma(C, 8), wma(C, 16), (a, b) => 2 * a - b), 4));
  same('Highest', p.HH, hh(20));
  same('Linear regression', p.LinReg, roll(C, 20, w => { const x = 9.5, y = mean(w); const b = w.reduce((s, v, i) => s + (i - x) * (v - y), 0) / 665; return y + b * 9.5; }));
  const trn = tr.map((x, i) => i ? x : null), pdm = H.map((h, i) => i ? (h - H[i - 1] > L[i - 1] - L[i] && h > H[i - 1] ? h - H[i - 1] : 0) : null),
        mdm = L.map((l, i) => i ? (L[i - 1] - l > H[i] - H[i - 1] && l < L[i - 1] ? L[i - 1] - l : 0) : null);
  const T = rma(trn, 14), pdi = sub(rma(pdm, 14), T, (a, b) => 100 * a / b), mdi = sub(rma(mdm, 14), T, (a, b) => 100 * a / b);
  same('ADX', p.ADX, rma(sub(pdi, mdi, (a, b) => 100 * Math.abs(a - b) / (a + b || 1)), 14), 100);

  r = await run(src('10_strategy.pine'));
  const f = sma(C, 10), s = sma(C, 30), trades = []; let open = null;
  for (let i = 31; i < bars.length - 1; i++) {
    if (f[i] > s[i] && f[i - 1] <= s[i - 1] && !open) open = {i: i + 1, p: bars[i + 1].open};
    else if (f[i] < s[i] && f[i - 1] >= s[i - 1] && open) { trades.push({...open, x: i + 1, pl: bars[i + 1].open - open.p}); open = null; }
  }
  const net = trades.reduce((a, t) => a + t.pl, 0);
  check('strategy(overlay=true) plots go on the price pane', r.overlay && r.plots.length === 2 && r.plots.every(x => x.main));
  check('strategy trades fill at the next open', JSON.stringify(r.strategy.closed.map(t => [t.i, t.xi])) === JSON.stringify(trades.map(t => [t.i, t.x])), [r.strategy.closed.length, trades.length]);
  check('strategy net profit (1 share, on the 0.01 tick grid)', Math.abs(r.strategy.net - net) < .011 * trades.length, [r.strategy.net, net]);

  r = await run(src('11_table_barcolor.pine'));
  check('table, bar colours, plotchar', r.tables.length === 1 && r.barColors.some(Boolean) && r.shapes[0].pts[0].char === '★');
  console.log('     table cells[0][1]:', JSON.stringify(r.tables[0].cells[0][1]).slice(0, 90));

  r = await run(src('13_styles.pine')); p = P(r);
  check('every plot style and drawing type', r.candles.length === 2 && r.shapes.length === 3 && r.boxes.length === 1 && r.polylines.length === 1
    && r.linefills.length === 1 && r.lines.length === 2 && p.ovl.main && !p.ln.main && p.off.hidden && p.off.offset === 5 && r.plots.filter(x => x.title === 'same').length === 2);

  check('syntax error names the line', /Syntax error.*line 5/.test(await fail(src('12_error.pine'))), await fail(src('12_error.pine')));
  check('endless loop stopped', /more than 100,000 times/.test(await fail('//@version=5\nindicator("x")\nx=0.0\nwhile true\n    x += 1\nplot(x)')));
  check('unknown function named', /ta\.nosuch\(\) is not available/.test(await fail('//@version=5\nindicator("x")\nplot(ta.nosuch(close))')));
  check('no JavaScript access', /Undeclared identifier "fetch"/.test(await fail('//@version=5\nindicator("x")\nplot(close)\nfetch("x")')));
  check('PineTS JavaScript refused', /Only Pine Script/.test(await fail('//@version=5\n//@PineTS\nindicator("x")')));
  check('missing version', /first line/.test(await fail('plot(close)')));
  check('intraday request explained', /Timeframe "60"/.test(await fail('//@version=5\nindicator("x")\nplot(request.security("TST","60",close))')), await fail('//@version=5\nindicator("x")\nplot(request.security("TST","60",close))'));
  check('symbol mapping', W.yahooTicker('NASDAQ:AAPL') === 'AAPL' && W.yahooTicker('SP:SPX') === '^GSPC' && W.yahooTicker('HKEX:700') === '0700.HK');
  check('quarterly roll-up', W.rollBars(bars, '3M')[1].openTime === Date.UTC(2023, 3, 3));

  // ── settings ──
  const inp = `//@version=6
indicator("Inp")
n = input.int(5, "Len", minval=1, maxval=50, group="G", tooltip="tip")
n2 = input.int(9, "Len")
m = input.string("A", "Mode", options=["A", "B"])
s = input.source(close, "Src")
c = input.color(color.red, "Col")
b = input.bool(true, "Show")
plot(ta.sma(s, n) * (m == "B" ? 2 : 1), "x", c)
plot(b ? n2 : na, "n2")`;
  const withIn = async i => { const r = await run(inp, {inputs: i}); return {r, p: P(r)}; };
  let q = await withIn({});
  same('default settings', q.p.x, sma(C, 5));
  check('settings described for the panel', q.r.inputs.length === 6 && q.r.inputs[0].key === 'n' && q.r.inputs[0].max === 50 && q.r.inputs[0].tooltip === 'tip' && q.r.inputs[2].options.length === 2, q.r.inputs);
  q = await withIn({n: 20, s: 'high', m: 'B', c: '#00FF00', n2: 11});
  same('changed length, source and option', q.p.x, sma(H, 20).map(x => x == null ? null : 2 * x));
  check('changed colour; two inputs with the same title stay separate', q.p.x.color === '#00FF00' && q.p.n2.values[99] === 11 && q.r.inputs[0].value === 20);
  q = await withIn({n: 0, gone: 1, b: false});
  same('a value outside the limits falls back to the default', q.p.x, sma(C, 5));
  check('... with a note; checkbox off works', q.r.warnings.length === 1 && q.r.inputs[0].value === 5 && q.p.n2.values[99] === null, q.r.warnings);

  // ── error lines for the editor ──
  const where = async code => { try { await run(code); } catch (e) { return W.explain(e, code); } };
  let x = await where(src('12_error.pine'));
  check('unclosed bracket: line where it was opened', x.line === 3 && /never closed/.test(x.message), x);
  x = await where('//@version=6\nindicator("foo")\n// foo here\ny = close\nplot(foo)');
  check('unknown name: line where it is used', x.line === 5, x);
  x = await where('//@version=6\nindicator("x")\ny = ta.sma(close, 5)\nif y >\n    y := 1\nplot(y)');
  check('other syntax error has a line', x.line >= 4 && x.line <= 5, x);
  console.log(`\n${fails} failure(s)`);
  process.exit(fails ? 1 : 0);
})();
