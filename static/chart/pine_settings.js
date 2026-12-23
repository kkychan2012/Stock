/* Settings boxes built from a script's input.*() calls (the list comes from pine_worker.js). */
'use strict';
const PineSettings = (() => {
  const mk = (tag, props, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
  const TIMEFRAMES = [['', 'Same as chart'], ['D', '1 day'], ['W', '1 week'], ['M', '1 month'], ['3M', '3 months'], ['12M', '12 months']];

  function select(options, value) {                // options: [value, label]
    const s = mk('select', {});
    if (!options.some(o => String(o[0]) === String(value))) options = [...options, [value, String(value)]];
    options.forEach(([v, label], i) => s.add(new Option(label, i, false, String(v) === String(value))));
    return {node: s, read: () => options[+s.value][0]};
  }
  function color(value) {
    const m = /^#([0-9a-f]{6})([0-9a-f]{2})?$/i.exec(value || '') || [0, '000000', '00'];
    const c = mk('input', {type: 'color', value: '#' + m[1].toLowerCase()});
    const o = mk('input', {type: 'range', min: 0, max: 100, value: Math.round(parseInt(m[2] || 'ff', 16) / 2.55), title: 'Opacity'});
    o.setAttribute('aria-label', 'Opacity');
    return {node: mk('span', {className: 'pine-color'}, c, o),
      read: () => (c.value + (+o.value === 100 ? '' : Math.round(o.value * 2.55).toString(16).padStart(2, '0'))).toUpperCase()};
  }
  function control(m) {
    if (m.type === 'bool') { const b = mk('input', {type: 'checkbox', checked: !!m.value}); return {node: b, read: () => b.checked}; }
    if (m.type === 'color') return color(m.value);
    if (m.options) return select(m.options.map(o => [o, String(o)]), m.value);
    if (m.type === 'timeframe') return select(TIMEFRAMES, m.value);
    if (['int', 'float', 'price'].includes(m.type)) {
      const n = mk('input', {type: 'number', value: m.value, step: m.step ?? (m.type === 'int' ? 1 : 'any'), required: true});
      if (m.min != null) n.min = m.min;
      if (m.max != null) n.max = m.max;
      // the step only drives the arrows: 1.55 is fine with step 0.1, but int stays whole
      const ok = () => n.value !== '' && !n.validity.badInput && !n.validity.rangeUnderflow && !n.validity.rangeOverflow && (m.type !== 'int' || Number.isInteger(+n.value));
      const limits = [m.min != null && `at least ${m.min}`, m.max != null && `at most ${m.max}`].filter(Boolean).join(' and ');
      return {node: n, read: () => ok() ? +n.value : undefined, need: `${m.type === 'int' ? 'a whole number' : 'a number'}${limits ? ', ' + limits : ''}`};
    }
    if (m.type === 'time') {
      const t = mk('input', {type: 'datetime-local', value: new Date(+m.value || 0).toISOString().slice(0, 16)});
      return {node: t, read: () => t.value ? Date.parse(t.value + 'Z') : undefined, need: 'a date and time'};
    }
    const t = m.type === 'text_area' ? mk('textarea', {rows: 3, value: m.value ?? ''}) : mk('input', {type: 'text', value: m.value ?? ''});
    return {node: t, read: () => t.value};
  }

  /* Fill host with one row per input; change(key, value) is called for valid values only. */
  function render(host, inputs, change, reset) {
    host.replaceChildren();
    if (!inputs.length) { host.append(mk('div', {className: 'hint', textContent: 'This script has no settings. Add some with input.int(), input.float(), input.color() and so on.'})); return; }
    // ungrouped settings first, then the groups in the order they appear
    const groups = ['', ...new Set(inputs.map(m => m.group).filter(Boolean))];
    let group = '';
    groups.flatMap(g => inputs.filter(m => m.group === g)).forEach((m, i) => {
      if (m.group !== group) { group = m.group; if (group) host.append(mk('h3', {textContent: group})); }
      const c = control(m), note = mk('span', {className: 'pine-need'});
      const box = c.node.matches('span') ? c.node.firstChild : c.node;
      box.id = 'pine-in-' + i;
      c.node.addEventListener('change', () => {
        const v = c.read(), bad = v === undefined;
        box.classList.toggle('bad', bad); note.textContent = bad ? `Needs ${c.need}` : '';
        if (!bad) change(m.key, v);
      });
      const label = mk('label', {htmlFor: box.id, textContent: m.title, title: m.tooltip});
      if (m.tooltip) label.append(mk('span', {className: 'pine-tip', textContent: ' ⓘ'}));
      host.append(mk('div', {className: 'pine-set'}, label, c.node, note));
    });
    host.append(mk('button', {className: 'btn', textContent: 'Reset to defaults', onclick: reset}));
  }
  return {render};
})();
