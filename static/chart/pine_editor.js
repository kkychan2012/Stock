/* Pine Script editor for the chart page: CodeMirror 5 (MIT, static/vendor/codemirror-5.65.20) with
 * Pine colouring, auto-complete limited to names the vendored PineTS engine has, and auto-indent. */
'use strict';
const PineEditor = (() => {
  // Members per namespace, as reported by PineTS 0.13.2 itself.
  const MEMBERS = {
    ta: 'accdist alma atr barssince bb bbw cci change cmo cog correlation cross crossover crossunder cum dev dmi ema falling highest highestbars hma iii kc kcw linreg lowest lowestbars macd max median mfi min mode mom nvi obv percentile_linear_interpolation percentile_nearest_rank percentrank pivot_point_levels pivothigh pivotlow pvi pvt range rci rising rma roc rsi sar sma stdev stoch supertrend swma tr tsi valuewhen variance vwap vwma wad wma wpr wvad',
    math: 'abs acos asin atan avg ceil cos e exp floor log log10 max min phi pi pow random round round_to_mintick rphi sign sin sqrt sum tan todegrees toradians',
    input: 'bool color enum float int price session source string symbol text_area time timeframe',
    request: 'security',
    str: 'contains endswith format format_time length lower match pos repeat replace replace_all split startswith substring tonumber tostring trim upper',
    color: 'aqua black blue fuchsia gray green lime maroon navy olive orange purple red silver teal white yellow new rgb from_gradient r g b t',
    strategy: 'entry exit order close close_all cancel cancel_all long short cash fixed percent_of_equity position_size position_avg_price equity netprofit openprofit grossprofit grossloss closedtrades opentrades wintrades losstrades initial_capital max_drawdown commission oca risk direction',
    array: 'abs avg binary_search clear concat copy covariance every fill first from get includes indexof insert join last lastindexof max median min mode new_bool new_box new_color new_float new_int new_label new_line new_linefill new_string new_table percentrank pop push range remove reverse set shift size slice some sort sort_indices standardize stdev sum unshift variance',
    map: 'clear contains copy get keys new put put_all remove size values',
    matrix: 'add_col add_row avg col columns concat copy det diff eigenvalues eigenvectors fill get inv max median min mode mult new pow rank remove_col remove_row reshape reverse row rows set sort submatrix sum swap_columns swap_rows trace transpose',
    label: 'all copy delete get_text get_x get_y new set_color set_size set_style set_text set_textalign set_textcolor set_tooltip set_x set_xloc set_xy set_y set_yloc style_arrowdown style_arrowup style_circle style_cross style_diamond style_flag style_label_center style_label_down style_label_left style_label_lower_left style_label_lower_right style_label_right style_label_up style_label_upper_left style_label_upper_right style_none style_square style_text_outline style_triangledown style_triangleup style_xcross',
    line: 'all copy delete get_price get_x1 get_x2 get_y1 get_y2 new set_color set_extend set_style set_width set_x1 set_x2 set_xloc set_xy1 set_xy2 set_y1 set_y2 style_arrow_both style_arrow_left style_arrow_right style_dashed style_dotted style_solid',
    box: 'all copy delete get_bottom get_left get_right get_top new set_bgcolor set_border_color set_border_style set_border_width set_bottom set_extend set_left set_lefttop set_right set_rightbottom set_text set_text_color set_text_halign set_text_size set_text_valign set_top set_xloc',
    linefill: 'all delete get_line1 get_line2 new set_color',
    polyline: 'all delete new',
    table: 'all cell cell_set_bgcolor cell_set_text cell_set_text_color clear delete merge_cells new set_bgcolor set_border_color set_border_width set_frame_color set_frame_width set_position',
    plot: 'linestyle_dashed linestyle_dotted linestyle_solid style_area style_areabr style_circles style_columns style_cross style_histogram style_line style_linebr style_stepline style_stepline_diamond style_steplinebr',
    hline: 'style_dashed style_dotted style_solid',
    shape: 'arrowdown arrowup circle cross diamond flag labeldown labelup square triangledown triangleup xcross',
    location: 'abovebar absolute belowbar bottom top',
    size: 'auto huge large normal small tiny',
    position: 'bottom_center bottom_left bottom_right middle_center middle_left middle_right top_center top_left top_right',
    display: 'all data_window none pane price_scale status_line',
    format: 'inherit mintick percent price volume',
    barmerge: 'gaps_off gaps_on lookahead_off lookahead_on',
    xloc: 'bar_index bar_time', yloc: 'abovebar belowbar price', extend: 'both left none right', order: 'ascending descending',
    text: 'align_bottom align_center align_left align_right align_top wrap_auto wrap_none',
    barstate: 'isconfirmed isfirst ishistory islast islastconfirmedhistory isnew isrealtime',
    syminfo: 'basecurrency currency description mintick pointvalue prefix root session ticker tickerid timezone type',
    timeframe: 'change in_seconds isdaily isdwm isintraday ismonthly isweekly multiplier period',
    chart: 'bg_color fg_color point',
  };
  const VARS = 'open high low close volume hl2 hlc3 hlcc4 ohlc4 time time_close timenow bar_index last_bar_index last_bar_time dayofmonth dayofweek month year weekofyear hour minute second na';
  const FUNCS = 'indicator strategy plot plotshape plotchar plotarrow plotbar plotcandle hline fill bgcolor barcolor nz fixnan timestamp alertcondition alert max_bars_back';
  const KEYWORDS = 'if else for to by in while switch break continue var varip and or not true false import export method type enum';
  const TYPES = 'int float bool string series simple const';
  // First arguments of the functions used most, shown beside the suggestion.
  const ARGS = {
    indicator: 'title, shorttitle, overlay', strategy: 'title, shorttitle, overlay', plot: 'series, title, color, linewidth, style',
    plotshape: 'series, title, style, location, color', plotchar: 'series, title, char, location, color', hline: 'price, title, color', fill: 'plot1, plot2, color',
    bgcolor: 'color', barcolor: 'color', nz: 'source, replacement',
    'input.int': 'defval, title, minval, maxval, step', 'input.float': 'defval, title, minval, maxval, step', 'input.bool': 'defval, title', 'input.string': 'defval, title, options',
    'input.source': 'defval, title', 'input.color': 'defval, title', 'input.timeframe': 'defval, title', 'input.symbol': 'defval, title',
    'ta.sma': 'source, length', 'ta.ema': 'source, length', 'ta.wma': 'source, length', 'ta.rma': 'source, length', 'ta.hma': 'source, length', 'ta.vwma': 'source, length',
    'ta.rsi': 'source, length', 'ta.atr': 'length', 'ta.macd': 'source, fast, slow, signal', 'ta.bb': 'source, length, mult', 'ta.kc': 'source, length, mult',
    'ta.stoch': 'source, high, low, length', 'ta.cci': 'source, length', 'ta.mfi': 'source, length', 'ta.dmi': 'diLength, adxSmoothing', 'ta.supertrend': 'factor, atrPeriod',
    'ta.highest': 'source, length', 'ta.lowest': 'source, length', 'ta.stdev': 'source, length', 'ta.change': 'source, length', 'ta.roc': 'source, length', 'ta.linreg': 'source, length, offset',
    'ta.crossover': 'a, b', 'ta.crossunder': 'a, b', 'ta.cross': 'a, b', 'ta.pivothigh': 'source, leftbars, rightbars', 'ta.pivotlow': 'source, leftbars, rightbars',
    'ta.barssince': 'condition', 'ta.valuewhen': 'condition, source, occurrence', 'request.security': 'symbol, timeframe, expression', 'color.new': 'color, transp', 'color.rgb': 'red, green, blue, transp',
    'strategy.entry': 'id, direction, qty', 'strategy.exit': 'id, from_entry, stop=, limit=', 'strategy.close': 'id', 'str.tostring': 'value, format',
    'label.new': 'x, y, text', 'line.new': 'x1, y1, x2, y2', 'box.new': 'left, top, right, bottom', 'table.new': 'position, columns, rows', 'table.cell': 'table_id, column, row, text',
  };
  const words = s => s.split(' ');
  const any = s => `(?:${words(s).join('|')})\\b`;
  const TOP = [...new Set([...words(VARS), ...words(FUNCS), ...words(KEYWORDS), ...words(TYPES), ...Object.keys(MEMBERS)])];

  CodeMirror.defineSimpleMode('pine', {
    start: [
      {regex: /\/\/\s*@\w+.*/, token: 'meta'},
      {regex: /\/\/.*/, token: 'comment'},
      {regex: /"(?:\\.|[^"\\])*(?:"|$)|'(?:\\.|[^'\\])*(?:'|$)/, token: 'string'},
      {regex: /#[0-9a-fA-F]{6,8}\b/, token: 'atom'},
      {regex: /(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?/i, token: 'number'},
      {regex: new RegExp(any(KEYWORDS)), token: 'keyword'},
      {regex: new RegExp(`(?:${Object.keys(MEMBERS).join('|')})\\.[a-zA-Z_][\\w.]*`), token: 'builtin'},
      {regex: new RegExp(any(FUNCS) + '(?=\\s*\\()'), token: 'builtin'},
      {regex: new RegExp(any(VARS)), token: 'variable-3'},
      {regex: new RegExp(any(TYPES)), token: 'type'},
      {regex: /[a-zA-Z_][\w.]*/, token: 'variable'},
      {regex: /[-+*\/%=<>!?:]+/, token: 'operator'},
    ],
    meta: {lineComment: '//'},
  });

  function hints(cm) {
    const cur = cm.getCursor(), before = cm.getLine(cur.line).slice(0, cur.ch);
    const typed = (before.match(/[a-zA-Z_][\w.]*$/) || [''])[0], dot = typed.lastIndexOf('.');
    const ns = dot < 0 ? '' : typed.slice(0, dot), part = typed.slice(dot + 1).toLowerCase();
    let names;
    if (ns) names = Object.hasOwn(MEMBERS, ns) ? words(MEMBERS[ns]) : [];
    else {
      const own = cm.getValue().replace(/\/\/.*|"[^"\n]*"|'[^'\n]*'/g, ' ').match(/(?<![\w.])[a-zA-Z_]\w+/g) || [];
      names = [...new Set([...TOP, ...own.filter(w => w !== typed)])];
    }
    const score = n => { const i = n.toLowerCase().indexOf(part); return i < 0 ? 9 : i ? 1 : 0; };
    const list = names.filter(n => score(n) < 9).sort((a, b) => score(a) - score(b) || a.localeCompare(b)).slice(0, 60).map(n => {
      const full = ns ? ns + '.' + n : n;
      return {text: n, render: node => {
        node.append(n);
        if (Object.hasOwn(ARGS, full)) { const a = document.createElement('span'); a.className = 'pine-args'; a.textContent = `(${ARGS[full]})`; node.append(a); }
      }};
    });
    // a finished word closes the list, so that Enter starts a new line
    return {list: names.includes(typed.slice(dot + 1)) ? [] : list, from: CodeMirror.Pos(cur.line, cur.ch - part.length), to: cur};
  }
  function newline(cm) {
    const cur = cm.getCursor(), line = cm.getLine(cur.line).slice(0, cur.ch), indent = line.match(/^\s*/)[0];
    const code = line.replace(/\/\/.*/, '').trimEnd();
    const opens = /^\s*(if|else|for|while|switch|type|enum)\b/.test(code) || /(=>|=\s*(if|switch|for|while)\b.*)$/.test(code);
    cm.replaceSelection('\n' + indent + (opens ? '    ' : ''), 'end', '+input');
    cm.scrollIntoView(null);
  }

  /* on: {change, run, save} */
  function create(host, value, on) {
    let marked = null;
    const cm = CodeMirror(host, {
      value, mode: 'pine', lineNumbers: true, indentUnit: 4, tabSize: 4, matchBrackets: true, autoCloseBrackets: true,
      hintOptions: {hint: hints, completeSingle: false, closeCharacters: /[\s()\[\]{};>,=+\-*\/]/},
      extraKeys: {
        Enter: newline, 'Ctrl-Enter': on.run, 'Cmd-Enter': on.run, 'Ctrl-S': on.save, 'Cmd-S': on.save,
        'Ctrl-Space': 'autocomplete', 'Ctrl-/': 'toggleComment', 'Cmd-/': 'toggleComment', 'Shift-Tab': 'indentLess',
        Tab: c => c.somethingSelected() ? c.indentSelection('add') : c.execCommand('insertSoftTab'),
        Esc: c => c.getInputField().blur(),                // so the keyboard can leave the editor
      },
    });
    cm.getInputField().setAttribute('aria-label', 'Pine Script code');
    const unmark = () => { if (marked) cm.removeLineClass(marked, 'wrap', 'pine-error-line'); marked = null; };
    cm.on('change', (_, c) => { unmark(); if (c.origin !== 'setValue') on.change(cm.getValue()); });
    cm.on('inputRead', (_, c) => {
      if (cm.state.completionActive || c.origin !== '+input' || c.text.length > 1 || !/[\w.]$/.test(c.text[0])) return;
      const at = cm.getCursor(), type = cm.getTokenTypeAt(at);
      if (/comment|string|number|meta/.test(type || '')) return;
      if (hints(cm).list.length) cm.showHint();
    });
    return {
      cm,
      set(text) { cm.setValue(text); cm.clearHistory(); },
      get: () => cm.getValue(),
      markError(line, jump) {
        unmark();
        if (!line || line > cm.lineCount()) return;
        marked = cm.addLineClass(line - 1, 'wrap', 'pine-error-line');
        if (jump) { cm.setCursor(line - 1, 0); cm.scrollIntoView({line: line - 1, ch: 0}, 60); }
      },
      unmark,
      refresh: () => cm.refresh(),
    };
  }
  return {create};
})();
