/* Draws a Pine result (static/chart/pine_worker.js -> normalize()) as KLineChart indicators:
 * one on the price pane for overlay output and, when the script needs it, one in its own pane.
 * All drawing is done here in draw(); the KLineChart figures only feed the y-axis scale. */
'use strict';
const PineRender = (() => {
  let chart = null, res = null, times = [], futureIndex = null;
  const BLUE = '#2962FF';
  const DASH = {solid: [], dashed: [6, 4], dotted: [2, 3]};
  const TEXT_PX = {tiny: 9, small: 11, auto: 12, normal: 13, large: 17, huge: 24};
  const SHAPE_PX = {tiny: 6, small: 9, auto: 10, normal: 13, large: 19, huge: 28};
  const at = (c, i) => Array.isArray(c) ? c[i] : c;
  const lineStyle = s => String(s || 'solid').replace(/^(style_|linestyle_)/, '');
  const px = (map, s) => typeof s === 'number' && s > 0 ? s : map[s] || map.auto;
  const lines = t => String(t ?? '').split('\n');

  function indexOf(t) {                        // bar time (ms) -> bar index, also past the last bar
    const n = times.length;
    if (!n) return 0;
    if (t > times[n - 1]) return futureIndex(t);
    let lo = 0, hi = n - 1;
    while (lo < hi) { const m = (lo + hi + 1) >> 1; times[m] <= t ? lo = m : hi = m - 1; }
    return lo;
  }

  // ── primitives ──
  function stroke(ctx, color, width, style) {
    ctx.strokeStyle = color; ctx.lineWidth = width; ctx.setLineDash(DASH[style] || []);
  }
  function textBox(ctx, x, y, text, size, color, align = 'center') {     // y = vertical centre
    ctx.font = `${size}px Segoe UI, Roboto, sans-serif`; ctx.fillStyle = color; ctx.textAlign = align; ctx.textBaseline = 'middle';
    const t = lines(text), lh = size * 1.25;
    t.forEach((s, k) => ctx.fillText(s, x, y + (k - (t.length - 1) / 2) * lh));
  }
  function measure(ctx, text, size) {
    ctx.font = `${size}px Segoe UI, Roboto, sans-serif`;
    const t = lines(text);
    return {w: Math.max(...t.map(s => ctx.measureText(s).width)), h: t.length * size * 1.25};
  }
  function shape(ctx, kind, x, y, r, color, dir) {      // dir: -1 = sits above y, 1 = below y, 0 = centred
    y += dir * r;
    ctx.fillStyle = color; ctx.beginPath();
    if (kind === 'triangle_up') { ctx.moveTo(x, y - r); ctx.lineTo(x + r, y + r); ctx.lineTo(x - r, y + r); }
    else if (kind === 'triangle_down') { ctx.moveTo(x, y + r); ctx.lineTo(x + r, y - r); ctx.lineTo(x - r, y - r); }
    else if (kind === 'arrow_up' || kind === 'arrow_down') {
      const s = kind === 'arrow_up' ? 1 : -1;
      ctx.moveTo(x, y - s * r); ctx.lineTo(x + r, y); ctx.lineTo(x + r * .35, y); ctx.lineTo(x + r * .35, y + s * r);
      ctx.lineTo(x - r * .35, y + s * r); ctx.lineTo(x - r * .35, y); ctx.lineTo(x - r, y);
    }
    else if (kind === 'square') ctx.rect(x - r, y - r, 2 * r, 2 * r);
    else if (kind === 'diamond') { ctx.moveTo(x, y - r); ctx.lineTo(x + r, y); ctx.lineTo(x, y + r); ctx.lineTo(x - r, y); }
    else if (kind === 'flag') { ctx.rect(x - r, y - r, 1.5, 2 * r); ctx.rect(x - r, y - r, 2 * r, r); }
    else if (kind === 'circle') ctx.arc(x, y, r, 0, 7);
    else {                                                // xcross (default), cross
      stroke(ctx, color, Math.max(1.5, r / 3), 'solid');
      if (kind === 'cross') { ctx.moveTo(x - r, y); ctx.lineTo(x + r, y); ctx.moveTo(x, y - r); ctx.lineTo(x, y + r); }
      else { ctx.moveTo(x - r, y - r); ctx.lineTo(x + r, y + r); ctx.moveTo(x + r, y - r); ctx.lineTo(x - r, y + r); }
      ctx.stroke();
      return;
    }
    ctx.closePath(); ctx.fill();
  }
  // label with a pointer. point: 'down' = box above (x, y), 'up' = below, 'left' / 'right' = beside, 'center'
  function bubble(ctx, x, y, text, size, bg, fg, point) {
    const m = measure(ctx, text || ' ', size), w = m.w + 10, h = m.h + 4, tip = 5;
    let cx = x, cy = y;
    if (point === 'down') cy = y - tip - h / 2; else if (point === 'up') cy = y + tip + h / 2;
    else if (point === 'left') cx = x + tip + w / 2; else if (point === 'right') cx = x - tip - w / 2;
    if (bg) {
      ctx.fillStyle = bg; ctx.beginPath(); ctx.roundRect(cx - w / 2, cy - h / 2, w, h, 3); ctx.fill();
      ctx.beginPath();
      if (point === 'down') { ctx.moveTo(x, y); ctx.lineTo(x - 5, y - tip); ctx.lineTo(x + 5, y - tip); }
      else if (point === 'up') { ctx.moveTo(x, y); ctx.lineTo(x - 5, y + tip); ctx.lineTo(x + 5, y + tip); }
      else if (point === 'left') { ctx.moveTo(x, y); ctx.lineTo(x + tip, y - 5); ctx.lineTo(x + tip, y + 5); }
      else if (point === 'right') { ctx.moveTo(x, y); ctx.lineTo(x - tip, y - 5); ctx.lineTo(x - tip, y + 5); }
      ctx.fill();
    }
    if (text) textBox(ctx, cx, cy, text, size, fg);
  }

  // ── parts ──
  function drawPlot(ctx, p, g) {
    const {X, Y, from, to, bar} = g, n = p.values.length, first = p.showLast ? n - p.showLast : 0;
    const a = Math.max(first, from - p.offset - 1, 0), b = Math.min(n - 1, to - p.offset + 1);
    const base = Y(p.histbase), w = Math.max(1, bar * .8);
    if (p.style === 'histogram' || p.style === 'columns') {
      const bw = p.style === 'columns' ? w : Math.min(p.width, Math.max(1, bar));
      for (let i = a; i <= b; i++) {
        const v = p.values[i], c = at(p.color, i);
        if (v == null || !c) continue;
        const y = Y(v);
        ctx.fillStyle = c; ctx.fillRect(X(i + p.offset) - bw / 2, Math.min(y, base), bw, Math.max(1, Math.abs(y - base)));
      }
      return;
    }
    if (p.style === 'circles' || p.style === 'cross') {
      for (let i = a; i <= b; i++) {
        const v = p.values[i], c = at(p.color, i);
        if (v != null && c) shape(ctx, p.style === 'circles' ? 'circle' : 'cross', X(i + p.offset), Y(v), p.style === 'circles' ? Math.max(1, p.width) : p.width + 2, c, 0);
      }
      return;
    }
    const breaks = /br$/.test(p.style), step = /^stepline/.test(p.style), area = /^area/.test(p.style);
    let prev = -1, cur = null, open = false;
    const flush = () => { if (open) ctx.stroke(); open = false; };
    // 'line' joins across na gaps like TradingView, so start from the last value left of the screen
    if (!breaks) for (let i = a - 1; i >= first; i--) if (p.values[i] != null) { prev = i; break; }
    for (let i = a; i <= b; i++) {
      const v = p.values[i];
      if (v == null) { if (breaks) { flush(); prev = -1; } continue; }
      const c = at(p.color, i);
      if (prev >= 0 && c) {
        const x0 = X(prev + p.offset), y0 = Y(p.values[prev]), x1 = X(i + p.offset), y1 = Y(v);
        if (area) {
          ctx.fillStyle = c; ctx.globalAlpha *= .3; ctx.beginPath();
          ctx.moveTo(x0, base); ctx.lineTo(x0, y0); ctx.lineTo(x1, y1); ctx.lineTo(x1, base); ctx.fill(); ctx.globalAlpha /= .3;
        }
        if (!open || c !== cur) { flush(); stroke(ctx, c, p.width, p.line); ctx.beginPath(); ctx.moveTo(x0, y0); cur = c; open = true; }
        if (step) ctx.lineTo(x1, y0);
        ctx.lineTo(x1, y1);
      } else flush();
      if (p.style === 'stepline_diamond' && c) { flush(); shape(ctx, 'diamond', X(i + p.offset), Y(v), p.width + 2, c, 0); }
      prev = i;
    }
    flush();
    // the line continues to the next value right of the screen
    if (!breaks && prev >= 0 && p.values[b] == null) for (let i = b + 1; i < n; i++) if (p.values[i] != null) {
      const c = at(p.color, i);
      if (c) { stroke(ctx, c, p.width, p.line); ctx.beginPath(); ctx.moveTo(X(prev + p.offset), Y(p.values[prev])); ctx.lineTo(X(i + p.offset), Y(p.values[i])); ctx.stroke(); }
      break;
    }
  }
  function drawFill(ctx, f, g) {
    const {X, Y, from, to, width} = g;
    const ha = res.hlines.find(h => h.key === f.a), hb = res.hlines.find(h => h.key === f.b);
    if (ha && hb) {
      const c = Array.isArray(f.color) ? f.color[f.color.length - 1] : f.color;
      if (c) { ctx.fillStyle = c; ctx.fillRect(0, Math.min(Y(ha.value), Y(hb.value)), width, Math.abs(Y(ha.value) - Y(hb.value))); }
      return;
    }
    const a = res.plots.find(p => p.key === f.a), b = res.plots.find(p => p.key === f.b);
    if (!a || !b) return;
    const o = a.offset;
    for (let i = Math.max(1, from - o); i <= Math.min(a.values.length - 1, to - o + 1); i++) {
      const c = at(f.color, i), v = [a.values[i - 1], a.values[i], b.values[i], b.values[i - 1]];
      if (!c || v.some(x => x == null)) continue;
      const x0 = X(i - 1 + o), x1 = X(i + o);
      ctx.fillStyle = c; ctx.beginPath(); ctx.moveTo(x0, Y(v[0])); ctx.lineTo(x1, Y(v[1])); ctx.lineTo(x1, Y(v[2])); ctx.lineTo(x0, Y(v[3])); ctx.fill();
    }
  }
  function drawCandles(ctx, c, g) {
    const w = Math.max(1, g.bar * .8);
    for (let i = Math.max(0, g.from); i <= Math.min(c.rows.length - 1, g.to); i++) {
      const r = c.rows[i];
      if (!r) continue;
      const x = g.X(i), [o, h, l, k] = r.v.map(g.Y), col = r.c || BLUE;
      stroke(ctx, c.bar ? col : r.w || col, 1, 'solid');
      ctx.beginPath(); ctx.moveTo(x, h); ctx.lineTo(x, l);
      if (c.bar) { ctx.moveTo(x - w / 2, o); ctx.lineTo(x, o); ctx.moveTo(x, k); ctx.lineTo(x + w / 2, k); }
      ctx.stroke();
      if (!c.bar) { ctx.fillStyle = col; ctx.fillRect(x - w / 2, Math.min(o, k), w, Math.max(1, Math.abs(o - k)));
        if (r.b) { ctx.strokeStyle = r.b; ctx.strokeRect(x - w / 2, Math.min(o, k), w, Math.max(1, Math.abs(o - k))); } }
    }
  }
  function drawShapes(ctx, s, g) {
    const r = Math.max(2.5, Math.min(px(SHAPE_PX, s.size) / 2 * 1.2, 16)), bars = g.bars, size = Math.max(9, Math.min(px(TEXT_PX, s.size), 16));
    for (const p of s.pts) {
      if (p.i < from0(g) || p.i > g.to + 1) continue;
      const b = bars[p.i], x = g.X(p.i);
      let y, dir;
      if (p.loc === 'Top') [y, dir] = [6, 1]; else if (p.loc === 'Bottom') [y, dir] = [g.height - 6, -1];
      else if (p.loc === 'Absolute') { if (p.y == null) continue; [y, dir] = [g.Y(p.y), 0]; }
      else { if (!b) continue; [y, dir] = p.loc === 'BelowBar' ? [g.Y(b.low) + 4, 1] : [g.Y(b.high) - 4, -1]; }
      const fg = p.textColor || (/^label_/.test(p.shape) && !p.char ? '#fff' : p.color);
      if (p.char) {
        const h = size + 4;
        textBox(ctx, x, y + dir * h / 2, p.char, size + 2, p.color);
        if (p.text) textBox(ctx, x, y + (dir || -1) * (h + measure(ctx, p.text, size).h / 2), p.text, size, fg);
      } else if (/^label_/.test(p.shape)) bubble(ctx, x, y, p.text, size, p.color, fg, p.shape === 'label_up' ? 'up' : 'down');
      else {
        shape(ctx, p.shape, x, y, r, p.color, dir);
        if (p.text) textBox(ctx, x, y + (dir || -1) * (2 * r + 3 + measure(ctx, p.text, size).h / 2), p.text, size, fg);
      }
    }
  }
  const from0 = g => g.from - 1;
  function ends(l, g) {                                    // line end points in pixels, extended when asked
    const t = l.xloc === 'bt', x = v => g.X(t ? indexOf(v) : v);
    let p = {x: x(l.x1), y: g.Y(l.y1)}, q = {x: x(l.x2), y: g.Y(l.y2)};
    if (p.x > q.x) [p, q] = [q, p];
    const at = X => ({x: X, y: q.x === p.x ? p.y : p.y + (q.y - p.y) * (X - p.x) / (q.x - p.x)});
    const e = String(l.extend || 'none')[0];
    if (p.x === q.x) return e === 'n' ? [p, q] : [{x: p.x, y: e === 'r' ? p.y : -10}, {x: p.x, y: e === 'l' ? p.y : g.height + 10}];
    return [e === 'l' || e === 'b' ? at(Math.min(p.x, -10)) : p, e === 'r' || e === 'b' ? at(Math.max(q.x, g.width + 10)) : q];
  }
  const bad = (...v) => v.some(x => x == null || !Number.isFinite(x));
  function drawObjects(ctx, g, main) {
    for (const f of res.linefills) if (f.main === main && f.color && !bad(f.line1.y1, f.line1.y2, f.line2.y1, f.line2.y2)) {
      const [a, b] = ends(f.line1, g), [c, d] = ends(f.line2, g);
      ctx.fillStyle = f.color; ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.lineTo(d.x, d.y); ctx.lineTo(c.x, c.y); ctx.fill();
    }
    for (const b of res.boxes) if (b.main === main && !bad(b.left, b.right, b.top, b.bottom)) {
      const x = v => g.X(b.xloc === 'bt' ? indexOf(v) : v), e = String(b.extend || 'none')[0];
      const x0 = e === 'l' || e === 'b' ? -10 : x(b.left), x1 = e === 'r' || e === 'b' ? g.width + 10 : x(b.right), y0 = g.Y(b.top), y1 = g.Y(b.bottom);
      if (x1 < 0 || x0 > g.width) continue;
      ctx.fillStyle = b.bgcolor || BLUE; ctx.fillRect(x0, y0, x1 - x0, y1 - y0);
      if (b.border_width) { stroke(ctx, b.border_color || BLUE, b.border_width, lineStyle(b.border_style)); ctx.strokeRect(x0, y0, x1 - x0, y1 - y0); }
      if (b.text) {
        const size = px(TEXT_PX, b.text_size), h = measure(ctx, b.text, size).h, ha = b.text_halign, va = b.text_valign;
        textBox(ctx, ha === 'left' ? x0 + 4 : ha === 'right' ? x1 - 4 : (x0 + x1) / 2,
          va === 'top' ? y0 + h / 2 + 2 : va === 'bottom' ? y1 - h / 2 - 2 : (y0 + y1) / 2, b.text, size, b.text_color || '#000',
          ha === 'left' || ha === 'right' ? ha : 'center');
      }
    }
    for (const l of res.lines) if (l.main === main && !bad(l.x1, l.x2, l.y1, l.y2)) {
      const [a, b] = ends(l, g);
      if (b.x < 0 || a.x > g.width) continue;
      const c = l.color || BLUE, st = lineStyle(l.style);
      stroke(ctx, c, l.width || 1, st); ctx.beginPath(); ctx.moveTo(a.x, a.y); ctx.lineTo(b.x, b.y); ctx.stroke();
      if (/^arrow/.test(st)) {
        const head = (p, q) => { const t = Math.atan2(q.y - p.y, q.x - p.x); ctx.setLineDash([]); ctx.beginPath();
          for (const d of [-.45, .45]) { ctx.moveTo(q.x, q.y); ctx.lineTo(q.x - 9 * Math.cos(t + d), q.y - 9 * Math.sin(t + d)); } ctx.stroke(); };
        const flip = g.X(l.xloc === 'bt' ? indexOf(l.x1) : l.x1) > g.X(l.xloc === 'bt' ? indexOf(l.x2) : l.x2);
        if (st !== 'arrow_left') flip ? head(b, a) : head(a, b);
        if (st !== 'arrow_right') flip ? head(a, b) : head(b, a);
      }
    }
    for (const p of res.polylines) if (p.main === main && p.points.length > 1) {
      ctx.beginPath();
      for (const q of p.points) if (!bad(q.price)) ctx.lineTo(g.X(p.xloc === 'bt' ? indexOf(q.time) : q.index), g.Y(q.price));
      if (p.closed) ctx.closePath();
      if (p.fill_color) { ctx.fillStyle = p.fill_color; ctx.fill(); }
      stroke(ctx, p.line_color || BLUE, p.line_width || 1, lineStyle(p.line_style)); ctx.stroke();
    }
    for (const l of res.labels) if (l.main === main && !bad(l.x)) {
      const i = l.xloc === 'bt' ? indexOf(l.x) : l.x, x = g.X(i), b = g.bars[i], st = String(l.style || '').replace(/^style_/, '');
      if (x < -200 || x > g.width + 200) continue;
      let y = l.yloc === 'ab' ? b && g.Y(b.high) - 4 : l.yloc === 'bl' ? b && g.Y(b.low) + 4 : g.Y(l.y);
      if (bad(y)) continue;
      const size = px(TEXT_PX, l.size), bg = l.color || BLUE, m = st.match(/^label_(?:(?:upper|lower)_)?(\w+)$/);
      if (st === 'none' || st === 'text_outline') textBox(ctx, x, y, l.text, size, l.textcolor || '#000');
      else if (m) bubble(ctx, x, y, l.text, size, bg, l.textcolor || '#fff', m[1]);
      else {
        shape(ctx, {triangleup: 'triangle_up', triangledown: 'triangle_down', arrowup: 'arrow_up', arrowdown: 'arrow_down'}[st] || st, x, y, size / 2, bg, 0);
        if (l.text) textBox(ctx, x, y - size, l.text, size, l.textcolor || bg);
      }
    }
  }
  function drawTable(ctx, t, g) {
    const cells = t.cells || [], rows = cells.length, cols = Math.max(0, ...cells.map(r => (r || []).length));
    const cw = Array(cols).fill(0), rh = Array(rows).fill(0);
    cells.forEach((r, y) => (r || []).forEach((c, x) => {
      if (!c) return;
      const m = measure(ctx, c.text || '', px(TEXT_PX, c.text_size));
      cw[x] = Math.max(cw[x], m.w + 12, (c.width || 0) / 100 * g.width); rh[y] = Math.max(rh[y], m.h + 6, (c.height || 0) / 100 * g.height);
    }));
    const W = cw.reduce((a, b) => a + b, 0), H = rh.reduce((a, b) => a + b, 0), [v, h] = String(t.position || 'top_right').split('_');
    const x0 = h === 'left' ? 8 : h === 'center' ? (g.width - W) / 2 : g.width - W - 8;
    const y0 = v === 'top' ? 8 : v === 'middle' ? (g.height - H) / 2 : g.height - H - 8;
    if (t.bgcolor) { ctx.fillStyle = t.bgcolor; ctx.fillRect(x0, y0, W, H); }
    let y = y0;
    cells.forEach((r, j) => {
      let x = x0;
      (r || []).forEach((c, i) => {
        if (c) {
          if (c.bgcolor) { ctx.fillStyle = c.bgcolor; ctx.fillRect(x, y, cw[i], rh[j]); }
          const al = c.text_halign === 'left' || c.text_halign === 'right' ? c.text_halign : 'center';
          textBox(ctx, al === 'left' ? x + 6 : al === 'right' ? x + cw[i] - 6 : x + cw[i] / 2, y + rh[j] / 2, c.text || '', px(TEXT_PX, c.text_size), c.text_color || '#000', al);
          if (t.border_width) { stroke(ctx, t.border_color || '#94a3b8', t.border_width, 'solid'); ctx.strokeRect(x, y, cw[i], rh[j]); }
        }
        x += cw[i];
      });
      y += rh[j];
    });
    if (t.frame_width) { stroke(ctx, t.frame_color || '#64748b', t.frame_width, 'solid'); ctx.strokeRect(x0, y0, W, H); }
  }
  function drawTrades(ctx, g) {
    const s = res.strategy;
    if (!s) return;
    const mark = (i, buy, text) => {
      const b = g.bars[i];
      if (!b || i < g.from - 1 || i > g.to + 1) return;
      const c = buy ? '#2962FF' : '#E91E63', y = buy ? g.Y(b.low) + 6 : g.Y(b.high) - 6, d = buy ? 1 : -1;
      shape(ctx, buy ? 'arrow_up' : 'arrow_down', g.X(i), y, 6, c, d);
      if (g.bar > 2.5) textBox(ctx, g.X(i), y + d * 20, text, 10, c);
    };
    for (const t of [...s.closed, ...s.open]) {
      mark(t.i, t.size > 0, String(t.id || (t.size > 0 ? 'Long' : 'Short')));
      if (t.xi != null) mark(t.xi, t.size < 0, 'Exit');
    }
  }

  function draw({ctx, bounding, xAxis, yAxis, indicator, barSpace}) {
    if (!res) return true;
    const main = indicator.extendData.main, vr = chart.getVisibleRange();
    const g = {X: i => xAxis.convertToPixel(i), Y: v => yAxis.convertToPixel(v), from: Math.floor(vr.realFrom ?? vr.from), to: Math.ceil(vr.realTo ?? vr.to),
      bar: (barSpace || chart.getBarSpace()).bar, width: bounding.width, height: bounding.height, bars: chart.getDataList()};
    ctx.save();
    ctx.beginPath(); ctx.rect(0, 0, g.width, g.height); ctx.clip();
    for (const b of res.bgs) if (b.main === main)
      for (let i = Math.max(0, g.from - b.offset - 1); i <= Math.min(b.color.length - 1, g.to - b.offset + 1); i++)
        if (b.color[i]) { ctx.fillStyle = b.color[i]; const x = g.X(i + b.offset) - g.bar / 2; ctx.fillRect(x, 0, g.X(i + b.offset + 1) - g.bar / 2 - x, g.height); }
    if (main && res.barColors) {
      const w = Math.max(1, g.bar * .8);
      for (let i = Math.max(0, g.from); i <= Math.min(res.barColors.length - 1, g.to); i++) {
        const c = res.barColors[i], b = g.bars[i];
        if (!c || !b) continue;
        ctx.fillStyle = c; ctx.fillRect(g.X(i) - .5, g.Y(b.high), 1, g.Y(b.low) - g.Y(b.high));
        ctx.fillRect(g.X(i) - w / 2, g.Y(Math.max(b.open, b.close)), w, Math.max(1, Math.abs(g.Y(b.open) - g.Y(b.close))));
      }
    }
    const plotOf = k => res.plots.find(p => p.key === k) || res.hlines.find(h => h.key === k);
    for (const f of res.fills) if (plotOf(f.a)?.main === main) drawFill(ctx, f, g);
    for (const h of res.hlines) if (h.main === main && !h.hidden && h.value != null) {
      stroke(ctx, h.color, h.width, h.line); const y = g.Y(h.value); ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(g.width, y); ctx.stroke();
    }
    for (const c of res.candles) if (c.main === main && !c.hidden) drawCandles(ctx, c, g);
    for (const p of res.plots) if (p.main === main && !p.hidden) drawPlot(ctx, p, g);
    ctx.setLineDash([]);
    for (const s of res.shapes) if (s.main === main) drawShapes(ctx, s, g);
    drawObjects(ctx, g, main);
    if (main) drawTrades(ctx, g);
    ctx.setLineDash([]);
    // tables go with the script's own pane (the engine reports them as overlay)
    if (main === (res.overlay || !hasSub())) for (const t of res.tables) drawTable(ctx, t, g);
    ctx.restore();
    return true;                               // skip KLineChart's own figures
  }

  const parts = main => [...res.plots, ...res.candles, ...res.hlines, ...res.bgs, ...res.shapes, ...res.labels, ...res.lines, ...res.boxes, ...res.polylines, ...res.linefills].some(x => x.main === main);
  const hasSub = () => !res.overlay && parts(false);
  const hasMain = () => res.overlay || parts(true) || !!res.barColors || !!res.strategy || !parts(false);

  // per-bar values that set the y-axis scale of a pane
  function scaleColumns(main) {
    const cols = [];
    for (const p of res.plots) if (p.main === main && !p.hidden) {
      const n = p.values.length;
      cols.push(i => i - p.offset >= (p.showLast ? n - p.showLast : 0) ? p.values[i - p.offset] : null);
      if (!main && (p.style === 'columns' || p.style === 'histogram')) cols.push(() => p.histbase);
    }
    for (const c of res.candles) if (c.main === main && !c.hidden) cols.push(i => c.rows[i]?.v[1], i => c.rows[i]?.v[2]);
    if (!main) for (const h of res.hlines) if (!h.main && !h.hidden) cols.push(() => h.value);
    for (const s of res.shapes) if (s.main === main && !main) { const m = new Map(s.pts.map(p => [p.i, p.y])); cols.push(i => m.get(i)); }
    return cols;
  }
  function tooltip({indicator, crosshair, chart: ch}) {
    const main = indicator.extendData.main, n = ch.getDataList().length;
    const i = Math.min(n - 1, crosshair.dataIndex ?? n - 1), legends = [];
    if (res) for (const p of res.plots) if (p.main === main && !p.hidden && legends.length < 12) {
      const v = p.values[i - p.offset], color = at(p.color, Math.max(0, Math.min(p.values.length - 1, i - p.offset))) || '#64748b';
      const solid = color.slice(0, 7);
      legends.push({title: {text: p.title + ': ', color: solid}, value: {text: v == null ? '–' : Math.abs(v) >= 1e6 ? klinecharts.utils.formatBigNumber(v) : v.toFixed(res.precision), color: solid}});
    }
    return {name: res ? res.short : 'Pine', calcParamsText: '', features: [], legends};
  }

  klinecharts.registerIndicator({
    name: 'PINE', shortName: 'Pine', figures: [], calcParams: [],
    shouldUpdate: () => ({calc: true, draw: true}),
    calc: (data, ind) => {
      const cols = res ? scaleColumns(ind.extendData.main) : [];
      return data.map((_, i) => { const o = {}; cols.forEach((f, k) => { const v = f(i); if (v != null) o['v' + k] = v; }); return o; });
    },
    draw, createTooltipDataSource: tooltip,
  });

  function remove() { if (chart) chart.removeIndicator({name: 'PINE'}); }
  return {
    init(c, future) { chart = c; futureIndex = future; },
    /* Show a result; bars = the bars it was calculated on. Panes are reused when the layout did not change. */
    show(result, bars) {
      const before = chart.getIndicators({name: 'PINE'});
      res = result; times = bars.map(b => b.timestamp);
      const want = [];
      if (hasMain()) want.push(true);
      if (hasSub()) want.push(false);
      const figs = main => scaleColumns(main).map((_, k) => ({key: 'v' + k, type: 'line'}));
      const same = before.length === want.length && want.every(m => before.some(b => b.extendData.main === m));
      if (!same) remove();
      for (const main of want) {
        const old = same && before.find(b => b.extendData.main === main);
        const def = {name: 'PINE', extendData: {main}, figures: figs(main), precision: res.precision, shortName: res.short};
        if (old) chart.overrideIndicator({...def, id: old.id});
        else chart.createIndicator(main ? {...def, paneId: 'candle_pane'} : def, true);
      }
    },
    restore(bars) { if (res) { remove(); this.show(res, bars); } },    // after the built-in indicators were rebuilt
    clear() { res = null; remove(); },
    blank() { if (res) { res = null; for (const i of chart.getIndicators({name: 'PINE'})) chart.overrideIndicator({name: 'PINE', id: i.id, figures: []}); } },
    get result() { return res; },
  };
})();
