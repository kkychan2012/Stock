/* Runs Pine Script (v5 / v6) with PineTS, off the main thread.
 *
 * Isolation: api_server.py serves this file at /chart/pine-worker.js with a
 * Content-Security-Policy that blocks every network connection, so a pasted script can never
 * reach the dashboard's API or the internet. The only way out is postMessage: price bars are
 * requested from the page ('bars'), which decides what to answer.
 *
 * page -> worker  {type:'run', id, code, inputs:{name: value}, ticker, period, currency, bars:[{timestamp,open,...}]}
 *                 {type:'bars', req, bars | error}
 * worker -> page  {type:'bars', id, req, ticker}   daily bars of another symbol / timeframe
 *                 {type:'result', id, result} | {type:'error', id, message, line, inputs}
 * The pure functions are also loaded by scripts/test_pine.js (Node).
 */
'use strict';
const DAY = 864e5;
const TF = {day: 'D', week: 'W', month: 'M'};
const DEFAULT_COLOR = '#2962FF';

// ───────────── Symbols and timeframes ─────────────
const INDEX = {SPX: '^GSPC', NDX: '^NDX', IXIC: '^IXIC', DJI: '^DJI', RUT: '^RUT', VIX: '^VIX', DXY: 'DX-Y.NYB', HSI: '^HSI'};
function yahooTicker(id) {                     // TradingView 'NASDAQ:AAPL' / 'SP:SPX' / 'HKEX:700' -> Yahoo symbol
  const [, ex, sym] = String(id).trim().toUpperCase().match(/^(?:([A-Z_]+):)?(.+)$/);
  if (ex === 'HKEX') return /^\d+$/.test(sym) ? sym.padStart(4, '0') + '.HK' : sym;
  if (ex === 'LSE') return sym + '.L';
  if (ex === 'TSX') return sym.replace('.', '-') + '.TO';
  return INDEX[sym] || sym;
}
function parseTimeframe(tf) {
  const m = String(tf).toUpperCase().match(/^(\d*)([DWM])$/), n = m && +(m[1] || 1);
  if (!m || (m[2] !== 'M' && n !== 1))
    throw new Error(`Timeframe "${tf}" is not available: this chart has daily, weekly and monthly prices only`);
  return {unit: m[2], n};
}
/* Daily bars -> D / W / nM bars for PineTS. closeTime = end of the period's last trading day,
 * so a weekly value becomes visible on that week's last daily bar, as on TradingView. */
function rollBars(daily, tf) {
  const {unit, n} = parseTimeframe(tf), out = [];
  let prev = null;
  for (const b of daily) {
    const d = new Date(b.timestamp);
    const key = unit === 'D' ? b.timestamp : unit === 'W' ? Math.floor((b.timestamp / DAY + 3) / 7)
              : Math.floor((d.getUTCFullYear() * 12 + d.getUTCMonth()) / n);
    if (key !== prev) {
      out.push({openTime: b.timestamp, open: b.open, high: b.high, low: b.low, close: b.close, volume: b.volume, closeTime: b.timestamp + DAY});
      prev = key;
    } else {
      const o = out[out.length - 1];
      o.high = Math.max(o.high, b.high); o.low = Math.min(o.low, b.low);
      o.close = b.close; o.volume += b.volume; o.closeTime = b.timestamp + DAY;
    }
  }
  return out;
}
function chartBars(bars, period) {
  const span = {day: 1, week: 7, month: 31}[period] * DAY;
  return bars.map((b, i) => ({openTime: b.timestamp, open: b.open, high: b.high, low: b.low, close: b.close, volume: b.volume,
    closeTime: Math.min(b.timestamp + span, i + 1 < bars.length ? bars[i + 1].timestamp : Infinity)}));
}
function makeProvider(job, dailyBars) {
  const cache = new Map();
  const daily = t => { if (!cache.has(t)) cache.set(t, dailyBars(t)); return cache.get(t); };
  return {
    configure() {},
    async getMarketData(id, tf, limit, from, to) {
      const t = yahooTicker(id), {unit, n} = parseTimeframe(tf);
      let bars;
      if (t === job.ticker && n === 1 && unit === TF[job.period]) bars = chartBars(job.bars, job.period);
      else bars = rollBars(t === job.ticker && job.period === 'day' ? job.bars : await daily(t), tf);
      return bars.filter(b => (from == null || b.closeTime > from) && (to == null || b.openTime <= to));
    },
    async getSymbolInfo(id) {
      const t = yahooTicker(id);
      return {ticker: t, tickerid: t, main_tickerid: t, root: t, prefix: '', description: t, type: t[0] === '^' ? 'index' : 'stock',
        currency: job.currency || 'USD', basecurrency: '', country: '', timezone: 'Etc/UTC', session: '24x7', volumetype: 'base',
        mintick: 0.01, minmove: 1, pricescale: 100, pointvalue: 1, mincontract: 1};
    },
  };
}

// ───────────── Checks and messages ─────────────
function checkSource(code) {
  if (!code.trim()) throw new Error('The script is empty.');
  if (/\/\/\s*@pinets/i.test(code)) throw new Error('Only Pine Script is accepted here, not PineTS JavaScript.');
  const v = code.match(/^\s*\/\/\s*@version\s*=\s*(\d+)/m);
  if (!v) throw new Error('The first line must give the Pine version, e.g. //@version=6');
  if (+v[1] < 5) throw new Error(`This is Pine v${v[1]}. Only v5 and v6 run here. TradingView's Pine Editor can convert it for you (its menu has a "Convert code" command).`);
  if (/^\s*import\s+\w+\/\w+\/\d+/m.test(code)) throw new Error('import of TradingView libraries is not supported here. Paste the library\'s functions into the script instead.');
}
// code with strings and comments blanked out (same length, so positions stay valid)
const bare = code => code.replace(/"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|\/\/.*/g, s => ' '.repeat(s.length));
function unclosed(code) {                      // first bracket problem: {line, text} or null
  const open = [];
  for (const [n, row] of bare(code).split('\n').entries()) for (const c of row) {
    if ('([{'.includes(c)) open.push({c, line: n + 1});
    else if (')]}'.includes(c)) {
      const o = open.pop();
      if (!o || '([{'.indexOf(o.c) !== ')]}'.indexOf(c)) return {line: n + 1, text: `"${c}" has no matching opening bracket`};
    }
  }
  return open.length ? {line: open[0].line, text: `"${open[0].c}" is never closed`} : null;
}
/* Message + line for the editor. The engine gives a position for syntax errors only; for an
 * unknown name the first place it is used is shown. */
function explain(e, code) {
  const raw = String(e && e.message || e), message = friendly(e);
  if (/^Failed to transpile/.test(raw)) {
    const b = unclosed(code), at = raw.match(/ at (\d+):\d+$/);
    if (b) return {message: `Syntax error: ${b.text} (line ${b.line})`, line: b.line};
    if (at) return {message, line: Math.min(+at[1], code.trimEnd().split('\n').length)};
  }
  const name = (raw.match(/([\w.]+) is not a function/) || raw.match(/Undeclared identifier "([\w.]+)"/) || [])[1];
  if (name) {
    const re = new RegExp('(^|[^\\w.])' + name.replace(/\./g, '\\.') + '(?!\\w)');
    const i = bare(code).split('\n').findIndex(r => re.test(r));
    if (i >= 0) return {message: `${message} (line ${i + 1})`, line: i + 1};
  }
  return {message, line: null};
}
function friendly(e) {
  let m = String(e && e.message || e).replace(/^Failed to transpile Pine Script version \d+:\s*/, 'Syntax error: ');
  m = m.replace(/ at (\d+):(\d+)$/, ' (line $1, column $2)');
  if (/^Loop exceeded/.test(m)) return 'A loop ran more than 100,000 times on one bar, so the script was stopped.';
  const nf = m.match(/([\w.]+) is not a function/);
  return nf ? `${nf[1]}() is not available in this Pine engine` : m;
}

// ───────────── PineTS context -> compact, structured-clone-safe result ─────────────
const num = v => typeof v === 'number' && Number.isFinite(v) ? v : null;
const strip = s => String(s || '').replace(/^(style_|shape_|linestyle_)/, '');
function visible(d) { return d == null || (typeof d === 'string' ? /all|pane/.test(d) : true); }
function normalize(ctx) {
  const cfg = ctx.indicator || (ctx.strategy && ctx.strategy.config) || {};
  const res = {title: cfg.title || 'Pine', short: cfg.shorttitle || cfg.title || 'Pine', overlay: !!cfg.overlay,
    precision: Math.min(8, cfg.precision == null || cfg.precision > 8 ? 2 : cfg.precision),
    plots: [], fills: [], hlines: [], shapes: [], bgs: [], barColors: null, candles: [],
    labels: [], lines: [], boxes: [], linefills: [], polylines: [], tables: [], strategy: null, warnings: []};
  // one colour, or one per bar when they differ
  const colors = (data, def) => {
    const c = data.map(p => { const o = p.options; return (o && 'color' in o ? o.color : def) || null; });
    return c.every(x => x === c[0]) ? (c[0] || null) : c;
  };
  const drawings = (v, list) => { for (const g of v.data) for (const d of g.value || [])
    if (!d._deleted) list.push({...JSON.parse(JSON.stringify(d)), main: !!(res.overlay || v.options.overlay || d.force_overlay)}); };
  for (const [key, v] of Object.entries(ctx.plots)) {
    const o = v.options || {}, data = v.data || [], style = strip(o.style) || 'line';
    const main = !!(res.overlay || o.overlay || o.force_overlay)   // PineTS leaves o.overlay false in strategy() scripts
    const base = {key, title: /^(#\d+)?$/.test(v.title || key) ? 'Plot' : v.title || key, main, hidden: !visible(o.display)};
    const offset = o.offset || 0;
    if (key === '__labels__') drawings(v, res.labels);
    else if (key === '__lines__') drawings(v, res.lines);
    else if (key === '__boxes__') drawings(v, res.boxes);
    else if (key === '__linefills__') drawings(v, res.linefills);
    else if (key === '__polylines__') drawings(v, res.polylines);
    else if (key === '__tables__') drawings(v, res.tables);
    else if (style === 'hline')
      res.hlines.push({...base, value: num(data.length ? data[data.length - 1].value : null), color: o.color || '#787B86',
        width: o.linewidth || 1, line: strip(o.linestyle) || 'dashed'});
    else if (style === 'fill') {
      const color = colors(data, o.color);
      if (color) res.fills.push({a: o.plot1, b: o.plot2, color});
      else res.warnings.push('A gradient fill() is not drawn.');
    }
    else if (style === 'background') res.bgs.push({main, offset, color: data.map(p => p.options && p.options.color || null)});
    else if (style === 'barcolor') {
      res.barColors = res.barColors || data.map(() => null);
      data.forEach((p, i) => { const c = p.options && p.options.color; if (c) res.barColors[i] = c; });
    }
    else if (style === 'shape' || style === 'char') {
      const pts = [];
      data.forEach((p, i) => {
        const x = p.value, po = p.options || {}, loc = po.location || o.location || 'AboveBar';
        if (x == null || x === false || Number.isNaN(x) || (x === 0 && loc !== 'Absolute')) return;
        pts.push({i: i + offset, y: loc === 'Absolute' ? num(x) : null, loc, color: ('color' in po ? po.color : o.color) || DEFAULT_COLOR,
          shape: strip(po.shape || o.shape), char: style === 'char' ? po.char || o.char || '★' : null,
          text: po.text ?? o.text ?? '', textColor: po.textcolor || o.textcolor || null});
      });
      if (!base.hidden) res.shapes.push({...base, size: o.size || 'auto', pts});
    }
    else if (style === 'candle' || style === 'bar')
      res.candles.push({...base, bar: style === 'bar', rows: data.map(p => Array.isArray(p.value) && p.value.every(x => num(x) != null)
        ? {v: p.value, c: p.options && p.options.color, w: p.options && p.options.wickcolor, b: p.options && p.options.bordercolor} : null)});
    else
      res.plots.push({...base, style, line: strip(o.linestyle) || 'solid', width: o.linewidth || 1, offset, histbase: o.histbase || 0,
        showLast: o.show_last || 0, values: data.map(p => p.value === true ? 1 : num(p.value)), color: colors(data, o.color || DEFAULT_COLOR)});
  }
  const s = ctx.strategy;
  if (s && s.config && s.config.title != null && !ctx.indicator) {
    const t = x => ({id: x.entry_comment || x.entry_id, size: x.size, i: x.entry_bar_index, price: x.entry_price,
                     xi: x.exit_bar_index ?? null, xprice: x.exit_price ?? null, profit: num(x.profit)});
    res.strategy = {closed: s.closedtrades.map(t), open: s.opentrades.map(t), net: num(s.netprofit), openProfit: num(s.openprofit),
      grossProfit: num(s.grossprofit), grossLoss: num(s.grossloss), wins: s.wintrades, maxDrawdown: num(s.max_drawdown), capital: num(s.initial_capital)};
  }
  for (const w of ctx.warnings || []) res.warnings.push(String(w && w.message || w).slice(0, 200));
  res.warnings = [...new Set(res.warnings)].slice(0, 5);
  return res;
}
const inputKey = m => m.varId || m.title || m.id;
/* Indicator with the user's settings applied. Settings that no longer fit the script (renamed
 * input, new limits) fall back to the script's default and are left out of the returned values. */
function withInputs(lib, code, inputs) {
  const ind = new lib.Indicator(code), meta = [], notes = [];
  for (const m of ind.getInputsMeta()) {
    const key = inputKey(m);
    let value = m.defval;
    if (inputs && Object.hasOwn(inputs, key)) {
      try { ind.input[m.id] = inputs[key]; value = inputs[key]; }
      catch { notes.push(`The saved setting for "${m.title || key}" no longer fits the script, so its default is used.`); }
    }
    meta.push({key, title: m.title || key, type: m.type, defval: m.defval, value, group: m.group || '', tooltip: m.tooltip || '',
      options: m.options || null, min: m.minval ?? null, max: m.maxval ?? null, step: m.step ?? null});
  }
  return {ind, meta, notes};
}
async function runPine(lib, job, dailyBars) {
  checkSource(job.code);
  const {ind, meta, notes} = withInputs(lib, job.code, job.inputs);
  const p = new lib.PineTS(makeProvider(job, dailyBars), job.ticker, TF[job.period]);
  p.setMaxLoops(100000);
  try {
    const res = normalize(await p.run(ind));
    res.inputs = meta; res.warnings.push(...notes);
    return res;
  } catch (e) { throw Object.assign(e, {pineInputs: meta}); }    // keep the settings on screen so a bad value can be fixed
}

// ───────────── Worker wiring ─────────────
if (typeof importScripts === 'function') {
  importScripts('/static/vendor/pinets-0.13.2/pinets.min.browser.js');
  const waiting = new Map();
  let req = 0;
  const cut = x => ({...x, message: x.message.slice(0, 600)});
  self.onmessage = async ({data: m}) => {
    if (m.type === 'bars') {
      const w = waiting.get(m.req);
      waiting.delete(m.req);
      if (w) m.error ? w.reject(new Error(m.error)) : w.resolve(m.bars);
      return;
    }
    const daily = ticker => new Promise((resolve, reject) => {
      waiting.set(++req, {resolve, reject});
      self.postMessage({type: 'bars', id: m.id, req, ticker});
    });
    try { self.postMessage({type: 'result', id: m.id, result: await runPine(self.PineTSLib, m, daily)}); }
    catch (e) { self.postMessage({type: 'error', id: m.id, line: null, ...cut(explain(e, m.code)), inputs: e.pineInputs || null}); }
  };
}
if (typeof module !== 'undefined') module.exports = {yahooTicker, parseTimeframe, rollBars, chartBars, checkSource, friendly, explain, normalize, runPine};
