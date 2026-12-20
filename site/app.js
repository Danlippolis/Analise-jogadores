// Página do Moneyball: lê data.json (gerado por `python -m moneyball export`) e desenha tudo no navegador.
// Não calcula score nem percentil: isso vem pronto do banco (views do schema mart).
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var LS = 'moneyball-real-ui-v1';
  var SER = ['var(--s1)', 'var(--s2)', 'var(--s3)'];
  var GROUPS = { GK: 'Goleiros', DEF: 'Defensores', MID: 'Meio-campistas', ATT: 'Atacantes', gk: 'Goleiro (manual)', cb: 'Zagueiro', fb: 'Lateral', dm: 'Volante', b2b: 'Box-to-box', am: 'Meia criativo', w: 'Extremo', st: 'Centroavante', UNK: 'Sem posição' };
  var NF = [0, 1, 2].map(function (d) { return new Intl.NumberFormat('pt-BR', { minimumFractionDigits: d, maximumFractionDigits: d }); });

  var D = null, MET = {}, ui = {};
  try { ui = JSON.parse(localStorage.getItem(LS) || '{}') || {}; } catch (e) { ui = {}; }
  ui = Object.assign({ comp: '', group: 'MID', minMins: 900, ageMax: '', search: '', sel: [], sortKey: 'score', sortDir: -1, x: '', y: '' }, ui);
  function save() { try { localStorage.setItem(LS, JSON.stringify(ui)); } catch (e) { /* sem armazenamento */ } }

  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  function fin(x) { return typeof x === 'number' && isFinite(x); }
  function money(v, cur) {
    if (!fin(v)) return '—';
    var s = v >= 1e6 ? NF[v >= 1e8 ? 0 : 1].format(v / 1e6) + ' mi' : v >= 1e3 ? NF[0].format(v / 1e3) + ' mil' : NF[0].format(v);
    return ({ EUR: '€', BRL: 'R$', USD: 'US$', GBP: '£' }[cur] || cur || '') + ' ' + s;
  }
  function fmt(k, v) {
    if (!fin(v)) return '—';
    if (k === 'wage' || k === 'value') return money(v);
    var m = MET[k];
    if (m && m.kind === 'rate') return NF[0].format(v * 100) + '%';
    if (k === 'score' || k === 'mins') return NF[0].format(v);
    return NF[Math.abs(v) >= 10 ? 1 : 2].format(v);
  }
  function pctBg(pc) {
    if (!fin(pc)) return '';
    var d = (pc - 50) / 50, a = Math.min(0.42, Math.abs(d) * 0.42);
    return 'background:rgba(var(' + (d >= 0 ? '--pos' : '--neg') + '),' + a.toFixed(3) + ')';
  }
  function key(p) { return p.comp + '|' + p.season + '|' + p.id; }
  function label(k) { return k === 'score' ? 'Score do perfil' : k === 'wage' ? 'Salário anual' : k === 'value' ? 'Valor de mercado' : k === 'mins' ? 'Minutos' : (MET[k] ? MET[k].label : k); }
  function val(p, k) { return k === 'score' ? p.score : k === 'wage' ? p.wage : k === 'value' ? p.value : k === 'mins' ? p.mins : (p.m[k] ? p.m[k][0] : null); }
  function pct(p, k) { return p.m[k] ? p.m[k][1] : null; }

  // ---------- recorte atual ----------

  var C = {};
  function slice() {
    var comp = ui.comp, pool = D.players.filter(function (p) { return p.comp + '|' + p.season === comp; });
    var groups = {};
    pool.forEach(function (p) { groups[p.group] = (groups[p.group] || 0) + 1; });
    if (!groups[ui.group]) ui.group = groups.MID ? 'MID' : Object.keys(groups)[0];
    var inGroup = pool.filter(function (p) { return p.group === ui.group; });
    var keys = (D.weights[ui.group] || []).map(function (w) { return w[0]; });
    var q = ui.search.trim().toLowerCase(), ageMax = +ui.ageMax || 0;
    var shown = inGroup.filter(function (p) {
      if (p.mins < ui.minMins) return false;
      if (ageMax && fin(p.age) && p.age > ageMax) return false;
      if (q && (p.name + ' ' + p.team + ' ' + (p.nat || '')).toLowerCase().indexOf(q) < 0) return false;
      return true;
    });
    var ranked = inGroup.filter(function (p) { return fin(p.score); }).sort(function (a, b) { return b.score - a.score; });
    var rank = {}; ranked.forEach(function (p, i) { rank[key(p)] = i + 1; });
    var byKey = {}; pool.forEach(function (p) { byKey[key(p)] = p; });
    ui.sel = ui.sel.filter(function (k) { return byKey[k]; });
    if (!ui.sel.length && ranked.length) ui.sel = [key(ranked[0])];
    C = { pool: pool, groups: groups, inGroup: inGroup, keys: keys, shown: shown, ranked: ranked, rank: rank, byKey: byKey,
      hasWage: inGroup.some(function (p) { return fin(p.wage); }), hasValue: inGroup.some(function (p) { return fin(p.value); }) };
  }

  // ---------- controles ----------

  function renderControls() {
    $('fComp').innerHTML = D.competitions.map(function (c) { var k = c.id + '|' + c.season; return '<option value="' + k + '">' + esc(c.name) + ' ' + c.season + '</option>'; }).join('');
    $('fComp').value = ui.comp;
    $('fGroup').innerHTML = Object.keys(C.groups).sort().map(function (g) { return '<option value="' + g + '">' + esc(GROUPS[g] || g) + ' (' + C.groups[g] + ')</option>'; }).join('');
    $('fGroup').value = ui.group;
    $('fMin').value = ui.minMins;
    $('fMinOut').textContent = ui.minMins + ' min';
    $('fAge').value = ui.ageMax;
    $('fSearch').value = ui.search;
    var opts = ['score'].concat(C.hasWage ? ['wage'] : [], C.hasValue ? ['value'] : [], ['mins'], C.keys, D.metrics.map(function (m) { return m.key; }).filter(function (k) { return C.keys.indexOf(k) < 0; }));
    if (opts.indexOf(ui.x) < 0) ui.x = C.hasWage ? 'wage' : (C.keys[0] || 'mins');
    if (opts.indexOf(ui.y) < 0) ui.y = 'score';
    var html = opts.map(function (k) { return '<option value="' + k + '">' + esc(label(k)) + '</option>'; }).join('');
    $('axX').innerHTML = html; $('axY').innerHTML = html;
    $('axX').value = ui.x; $('axY').value = ui.y;
    $('dbMin').textContent = D.settings.minMinutes + ' min';
  }

  function kpi(k, v, s) { return '<div class="kpi"><div class="k">' + k + '</div><div class="v">' + v + '</div><div class="s">' + s + '</div></div>'; }
  function renderKpis() {
    var best = C.ranked[0], comp = D.competitions.filter(function (c) { return c.id + '|' + c.season === ui.comp; })[0];
    var when = D.lastLoad && D.lastLoad.at ? new Date(D.lastLoad.at).toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' }) : '—';
    $('kpis').innerHTML =
      kpi('Jogadores', NF[0].format(C.pool.length), (comp ? esc(comp.name) + ' ' + comp.season : '')) +
      kpi(esc(GROUPS[ui.group] || ui.group), NF[0].format(C.ranked.length), 'com score (' + D.settings.minMinutes + '+ min)') +
      kpi('Melhor score', best ? NF[0].format(best.score) : '—', best ? esc(best.name) + ' · ' + esc(best.team) : 'sem jogadores no grupo') +
      kpi('Última carga', when, D.lastLoad ? (D.lastLoad.status === 'ok' ? 'completa' : 'parcial ou com erro') : 'nenhuma');
    $('subtitle').textContent = 'Score por perfil e percentis por posição · dados exportados em ' + new Date(D.generatedAt).toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' });
  }

  // ---------- dispersão ----------

  function ticksLog(lo, hi) {
    var out = [];
    for (var e = Math.floor(Math.log10(lo)); e <= Math.ceil(Math.log10(hi)); e++) [1, 2, 5].forEach(function (s) { var v = s * Math.pow(10, e); if (v >= lo && v <= hi) out.push(v); });
    return out.length > 7 ? out.filter(function (v) { return /^1/.test(String(v)); }) : out;
  }
  function ticksLin(lo, hi) {
    var step = Math.pow(10, Math.floor(Math.log10((hi - lo) / 5 || 1)));
    [1, 2, 5, 10].some(function (m) { if ((hi - lo) / (step * m) <= 6) { step *= m; return true; } return false; });
    var out = []; for (var v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(10));
    return out;
  }
  function renderScatter() {
    var el = $('scatter'), X = ui.x, Y = ui.y, logX = X === 'wage' || X === 'value', logY = Y === 'wage' || Y === 'value';
    var pts = C.inGroup.filter(function (p) { return p.mins >= D.settings.minMinutes && fin(val(p, X)) && fin(val(p, Y)) && (!logX || val(p, X) > 0) && (!logY || val(p, Y) > 0); });
    if (pts.length < 2) { el.innerHTML = '<p class="hint">Poucos jogadores com essas duas métricas no grupo.</p>'; $('scatterLegend').innerHTML = ''; el._pts = null; return; }
    var W = Math.max(320, el.clientWidth || 640), H = Math.round(Math.min(440, Math.max(280, W * 0.56)));
    var m = { l: 48, r: 18, t: 14, b: 42 }, iw = W - m.l - m.r, ih = H - m.t - m.b;
    function dom(k, log) {
      var vs = pts.map(function (p) { return val(p, k); }), lo = Math.min.apply(null, vs), hi = Math.max.apply(null, vs);
      if (log) return [lo / 1.3, hi * 1.3];
      if (k === 'score') return [0, 100];
      var pad = (hi - lo) * 0.06 || 1; return [Math.max(0, lo - pad), hi + pad];
    }
    var dx = dom(X, logX), dy = dom(Y, logY);
    var sx = function (v) { return m.l + (logX ? (Math.log(v) - Math.log(dx[0])) / (Math.log(dx[1]) - Math.log(dx[0])) : (v - dx[0]) / (dx[1] - dx[0])) * iw; };
    var sy = function (v) { return m.t + (1 - (logY ? (Math.log(v) - Math.log(dy[0])) / (Math.log(dy[1]) - Math.log(dy[0])) : (v - dy[0]) / (dy[1] - dy[0]))) * ih; };
    var s = '<svg viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="' + esc(label(Y) + ' por ' + label(X)) + '">';
    (logY ? ticksLog(dy[0], dy[1]) : ticksLin(dy[0], dy[1])).forEach(function (v) { s += '<line class="gl" x1="' + m.l + '" x2="' + (W - m.r) + '" y1="' + sy(v) + '" y2="' + sy(v) + '"/><text x="' + (m.l - 6) + '" y="' + (sy(v) + 4) + '" text-anchor="end">' + esc(fmt(Y, v).replace(/^\S+ /, logY ? '' : '$&')) + '</text>'; });
    (logX ? ticksLog(dx[0], dx[1]) : ticksLin(dx[0], dx[1])).forEach(function (v) { s += '<line class="gl" x1="' + sx(v) + '" x2="' + sx(v) + '" y1="' + m.t + '" y2="' + (m.t + ih) + '"/><text x="' + sx(v) + '" y="' + (H - m.b + 16) + '" text-anchor="middle">' + esc(fmt(X, v)) + '</text>'; });
    s += '<line class="ax" x1="' + m.l + '" x2="' + (W - m.r) + '" y1="' + (m.t + ih) + '" y2="' + (m.t + ih) + '"/>';
    s += '<text x="' + (m.l + iw / 2) + '" y="' + (H - 6) + '" text-anchor="middle">' + esc(label(X) + (logX ? ' (escala log)' : '')) + '</text>';
    s += '<text x="12" y="' + (m.t + ih / 2) + '" text-anchor="middle" transform="rotate(-90 12 ' + (m.t + ih / 2) + ')">' + esc(label(Y)) + '</text>';
    // custo × score: linha do esperado e destaque de barganha/caro
    var fit = null, cls = {};
    if (logX && Y === 'score' && pts.length >= 4) {
      var n = pts.length, mx = 0, my = 0;
      pts.forEach(function (p) { mx += Math.log(val(p, X)); my += p.score; }); mx /= n; my /= n;
      var sxy = 0, sxx = 0; pts.forEach(function (p) { var d = Math.log(val(p, X)) - mx; sxy += d * (p.score - my); sxx += d * d; });
      var b = sxx ? sxy / sxx : 0, a = my - b * mx, ss = 0;
      pts.forEach(function (p) { var r = p.score - (a + b * Math.log(val(p, X))); p._r = r; ss += r * r; });
      var thr = Math.max(6, 0.6 * Math.sqrt(ss / Math.max(1, n - 2)));
      pts.forEach(function (p) { cls[key(p)] = p._r >= thr ? 'good' : p._r <= -thr ? 'bad' : 'mid'; });
      fit = { a: a, b: b, thr: thr };
      var path = []; for (var i = 0; i <= 24; i++) { var cx = Math.exp(Math.log(dx[0]) + (Math.log(dx[1]) - Math.log(dx[0])) * i / 24); path.push(sx(cx).toFixed(1) + ' ' + sy(Math.max(0, Math.min(100, a + b * Math.log(cx)))).toFixed(1)); }
      s += '<path class="fit" d="M' + path.join('L') + '"/>';
    }
    var color = function (p) { var c = cls[key(p)]; return c === 'good' ? 'var(--s1)' : c === 'bad' ? 'var(--s2)' : fit ? 'var(--neutral)' : 'var(--s1)'; };
    var order = pts.slice().sort(function (a, b) { return (ui.sel.indexOf(key(a)) >= 0) - (ui.sel.indexOf(key(b)) >= 0); });
    order.forEach(function (p) { var on = ui.sel.indexOf(key(p)) >= 0; s += '<circle class="dot' + (on ? ' sel' : '') + '" cx="' + sx(val(p, X)).toFixed(1) + '" cy="' + sy(val(p, Y)).toFixed(1) + '" r="' + (on ? 6.5 : 4.5) + '" fill="' + color(p) + '"' + (fit ? '' : ' fill-opacity="' + (on ? 1 : 0.55) + '"') + '/>'; });
    // rótulos: selecionados e os 3 mais altos no eixo Y
    var lab = pts.filter(function (p) { return ui.sel.indexOf(key(p)) >= 0; });
    pts.slice().sort(function (a, b) { return (fit ? b._r - a._r : val(b, Y) - val(a, Y)); }).slice(0, 3).forEach(function (p) { if (lab.indexOf(p) < 0) lab.push(p); });
    var boxes = pts.map(function (p) { return [sx(val(p, X)) - 5, sy(val(p, Y)) - 5, sx(val(p, X)) + 5, sy(val(p, Y)) + 5]; });
    lab.forEach(function (p) {
      var x = sx(val(p, X)), y0 = sy(val(p, Y)), w = p.name.length * 6.6 + 4, end = x > W - w - 20, tx = end ? x - 9 : x + 9, bx = end ? tx - w : tx;
      var spot = [y0 - 9, y0 + 16, y0 - 23, y0 + 30].filter(function (yy) { return !boxes.some(function (q) { return bx < q[2] && bx + w > q[0] && yy - 11 < q[3] && yy + 3 > q[1]; }); })[0];
      if (spot == null) { if (ui.sel.indexOf(key(p)) < 0) return; spot = y0 - 9; }
      boxes.push([bx, spot - 11, bx + w, spot + 3]);
      s += '<text class="lbl" x="' + tx.toFixed(1) + '" y="' + spot.toFixed(1) + '" text-anchor="' + (end ? 'end' : 'start') + '">' + esc(p.name) + '</text>';
    });
    pts.forEach(function (p, i) { s += '<circle class="hit" data-i="' + i + '" cx="' + sx(val(p, X)).toFixed(1) + '" cy="' + sy(val(p, Y)).toFixed(1) + '" r="10"/>'; });
    el.innerHTML = s + '</svg>';
    el._pts = pts;
    $('scatterLegend').innerHTML = fit ?
      '<span><i style="background:var(--s1)"></i>Barganha: ' + NF[0].format(fit.thr) + '+ pts acima do esperado</span><span><i style="background:var(--neutral)"></i>Dentro do esperado</span><span><i style="background:var(--s2)"></i>Caro para o que rende</span><span><i class="line"></i>Score esperado para o custo</span>' :
      '<span>' + pts.length + ' jogadores com ' + D.settings.minMinutes + '+ min. Clique num ponto para comparar.</span>';
  }

  // ---------- comparação ----------

  function radarSvg(ps, keys) {
    var N = keys.length, S = 380, cx = S / 2, cy = S / 2 + 4, R = 118;
    if (N < 3) return '<p class="hint">O perfil tem poucas métricas para um radar.</p>';
    var ang = function (i) { return -Math.PI / 2 + i * 2 * Math.PI / N; };
    var pt = function (i, v) { return [cx + Math.cos(ang(i)) * R * v / 100, cy + Math.sin(ang(i)) * R * v / 100]; };
    var s = '<svg viewBox="0 0 ' + S + ' ' + (S + 8) + '" role="img" aria-label="Radar de percentis">';
    [25, 50, 75, 100].forEach(function (v) { s += '<polygon class="ring' + (v === 50 ? ' mid' : '') + '" points="' + keys.map(function (k, i) { return pt(i, v).join(','); }).join(' ') + '"/>'; });
    keys.forEach(function (k, i) {
      var e = pt(i, 100), l = pt(i, 124), a = Math.cos(ang(i));
      s += '<line class="ring" x1="' + cx + '" y1="' + cy + '" x2="' + e[0] + '" y2="' + e[1] + '"/>';
      s += '<text x="' + l[0].toFixed(1) + '" y="' + (l[1] + 4).toFixed(1) + '" text-anchor="' + (a > 0.3 ? 'start' : a < -0.3 ? 'end' : 'middle') + '">' + esc(short(k)) + '</text>';
    });
    ps.forEach(function (p, j) { s += '<polygon class="area" points="' + keys.map(function (k, i) { return pt(i, fin(pct(p, k)) ? Math.max(2, pct(p, k)) : 0).join(','); }).join(' ') + '" fill="' + SER[j] + '" stroke="' + SER[j] + '"/>'; });
    ps.forEach(function (p, j) { keys.forEach(function (k, i) { if (!fin(pct(p, k))) return; var q = pt(i, Math.max(2, pct(p, k))); s += '<circle class="vx" cx="' + q[0].toFixed(1) + '" cy="' + q[1].toFixed(1) + '" r="4" fill="' + SER[j] + '"/><circle class="hit" data-j="' + j + '" data-k="' + k + '" cx="' + q[0].toFixed(1) + '" cy="' + q[1].toFixed(1) + '" r="9"/>'; }); });
    return s + '</svg>';
  }
  function short(k) {
    return ({ rating: 'Nota', np_goals90: 'Gols s/ pên', goals90: 'Gols', assists90: 'Assist.', ga90: 'G+A', shots90: 'Finaliz.', shots_on90: 'No gol', shot_on_pct: 'No gol %', conversion: 'Conversão', key_passes90: 'Passe dec.', passes90: 'Passes', tackles90: 'Desarmes', interceptions90: 'Intercep.', blocks90: 'Bloqueios', recoveries90: 'Recup.', duels_won90: 'Duelos G', duel_pct: 'Duelos %', dribbles90: 'Dribles', dribble_pct: 'Drible %', dribbled_past90: 'Driblado', fouls_drawn90: 'F sofridas', fouls_committed90: 'Faltas', cards90: 'Cartões', saves90: 'Defesas', conceded90: 'Sofridos', save_pct: 'Defesa %' })[k] || k;
  }
  function renderCompare() {
    var ps = ui.sel.map(function (k) { return C.byKey[k]; }).filter(Boolean);
    $('selList').innerHTML = ps.length ? ps.map(function (p, j) { return '<span class="sel"><i style="background:' + SER[j] + '"></i>' + esc(p.name) + '<button type="button" data-unsel="' + esc(key(p)) + '" aria-label="Tirar ' + esc(p.name) + '">✕</button></span>'; }).join('') : '<span class="hint">Clique em jogadores no ranking ou no gráfico.</span>';
    if (!ps.length) { $('radar').innerHTML = ''; $('cmp').innerHTML = ''; return; }
    var keys = (D.weights[ps[0].group] || []).map(function (w) { return w[0]; });
    $('radar').innerHTML = radarSvg(ps, keys);
    $('radar')._ps = ps;
    var h = '<table class="cmp"><thead><tr><th>Métrica</th>' + ps.map(function (p, j) { return '<th><span style="color:' + SER[j] + '">●</span> ' + esc(p.name.split(' ').slice(-1)[0]) + '</th>'; }).join('') + '</tr></thead><tbody>';
    h += '<tr><td><b>Score</b> <small>' + esc(GROUPS[ps[0].group] || ps[0].group) + '</small></td>' + ps.map(function (p) { return '<td><b>' + fmt('score', p.score) + '</b>' + (p.group !== ps[0].group ? ' <small>' + esc(p.group) + '</small>' : '') + '</td>'; }).join('') + '</tr>';
    keys.forEach(function (k) { h += '<tr><td>' + esc(label(k)) + (MET[k] && MET[k].dir < 0 ? ' <small>(menos é melhor)</small>' : '') + '</td>' + ps.map(function (p) { return '<td style="' + pctBg(pct(p, k)) + '">' + fmt(k, val(p, k)) + (fin(pct(p, k)) ? ' <small>p' + NF[0].format(pct(p, k)) + '</small>' : '') + '</td>'; }).join('') + '</tr>'; });
    h += '<tr><td>Time · idade</td>' + ps.map(function (p) { return '<td>' + esc(p.team) + (fin(p.age) ? ' · ' + p.age : '') + '</td>'; }).join('') + '</tr>';
    h += '<tr><td>Minutos</td>' + ps.map(function (p) { return '<td>' + fmt('mins', p.mins) + '</td>'; }).join('') + '</tr>';
    if (ps.some(function (p) { return fin(p.wage); })) h += '<tr><td>Salário anual</td>' + ps.map(function (p) { return '<td>' + money(p.wage, p.wageCur) + (p.wage != null && !p.wageVerified ? ' <small>est.</small>' : '') + '</td>'; }).join('') + '</tr>';
    $('cmp').innerHTML = h + '</tbody></table>';
  }

  // ---------- parecidos ----------

  function renderSimilar() {
    var base = C.byKey[ui.sel[0]];
    $('simName').textContent = base ? base.name : '—';
    if (!base) { $('similar').innerHTML = ''; return; }
    var keys = (D.weights[base.group] || []).map(function (w) { return w[0]; }).filter(function (k) { return fin(pct(base, k)); });
    var cands = C.pool.filter(function (p) { return p !== base && p.group === base.group && p.mins >= D.settings.minMinutes; });
    var res = cands.map(function (p) {
      var n = 0, s = 0;
      keys.forEach(function (k) { if (fin(pct(p, k))) { n++; s += Math.pow(pct(p, k) - pct(base, k), 2); } });
      return { p: p, sim: n >= Math.max(3, keys.length * 0.6) ? 100 - Math.sqrt(s / n) : null };
    }).filter(function (r) { return r.sim != null; }).sort(function (a, b) { return b.sim - a.sim; }).slice(0, 8);
    if (!res.length) { $('similar').innerHTML = '<p class="hint">Sem jogadores comparáveis no grupo (é preciso ter o mínimo de minutos).</p>'; return; }
    $('similar').innerHTML = '<div class="sim">' + res.map(function (r) {
      var p = r.p, cheaper = fin(p.wage) && fin(base.wage) && p.wage < base.wage;
      return '<button type="button" data-pick="' + esc(key(p)) + '"><b>' + esc(p.name) + '</b><small>' + esc(p.team) + (fin(p.age) ? ' · ' + p.age + ' anos' : '') + ' · ' + fmt('mins', p.mins) + ' min</small>' +
        '<small>Semelhança <b style="color:var(--text)">' + NF[0].format(r.sim) + '</b> · score ' + fmt('score', p.score) + (cheaper ? ' · <span class="tag">salário menor</span>' : '') + '</small>' +
        '<span class="bar"><i style="width:' + Math.max(0, r.sim).toFixed(0) + '%"></i></span></button>';
    }).join('') + '</div>';
  }

  // ---------- ranking ----------

  function renderTable() {
    var cols = [
      { k: 'rank', l: '#', get: function (p) { return C.rank[key(p)] || Infinity; }, dir: 1 },
      { k: 'name', l: 'Jogador', cls: 'l', get: function (p) { return p.name.toLowerCase(); }, dir: 1 },
      { k: 'age', l: 'Idade', get: function (p) { return p.age; }, dir: 1 },
      { k: 'mins', l: 'Min', get: function (p) { return p.mins; } },
      { k: 'score', l: 'Score', get: function (p) { return p.score; } }
    ];
    if (C.hasWage) cols.push({ k: 'wage', l: 'Salário/ano', get: function (p) { return p.wage; } });
    if (C.hasValue) cols.push({ k: 'value', l: 'Valor', get: function (p) { return p.value; } });
    C.keys.forEach(function (k) { cols.push({ k: 'm:' + k, l: short(k), title: label(k) + (MET[k] && MET[k].dir < 0 ? ' (menos é melhor)' : ''), get: function (p) { return fin(pct(p, k)) ? pct(p, k) : -1; } }); });
    var sc = cols.filter(function (c) { return c.k === ui.sortKey; })[0] || cols[4];
    var rows = C.shown.slice().sort(function (a, b) {
      var va = sc.get(a), vb = sc.get(b), fa = typeof va === 'string' || fin(va), fb = typeof vb === 'string' || fin(vb);
      if (fa !== fb) return fa ? -1 : 1;
      if (va === vb) return (b.score || 0) - (a.score || 0);
      return (va < vb ? -1 : 1) * ui.sortDir;
    });
    var h = '<thead><tr>' + cols.map(function (c) {
      var s = c.k === ui.sortKey ? (ui.sortDir < 0 ? 'descending' : 'ascending') : null;
      return '<th class="' + (c.cls || '') + '" data-sort="' + c.k + '"' + (s ? ' aria-sort="' + s + '"' : '') + (c.title ? ' title="' + esc(c.title) + '"' : '') + '>' + esc(c.l) + '</th>';
    }).join('') + '</tr></thead><tbody>';
    rows.slice(0, 400).forEach(function (p) {
      var k = key(p), on = ui.sel.indexOf(k) >= 0;
      h += '<tr data-key="' + esc(k) + '" class="' + (on ? 'on' : '') + '"><td class="dim">' + (C.rank[k] || '—') + '</td>' +
        '<td class="l"><span class="pn">' + esc(p.name) + '</span>' + (p.teams > 1 ? ' <span class="tag" title="Jogou por mais de um time na temporada">' + p.teams + ' times</span>' : '') + '<span class="pc">' + esc(p.team) + (p.nat ? ' · ' + esc(p.nat) : '') + '</span></td>' +
        '<td>' + (fin(p.age) ? p.age : '—') + '</td><td>' + fmt('mins', p.mins) + '</td>' +
        '<td>' + (fin(p.score) ? '<span class="sb"><span><i style="width:' + p.score.toFixed(0) + '%"></i></span><b>' + fmt('score', p.score) + '</b></span>' : '<span class="dim">—</span>') + '</td>' +
        (C.hasWage ? '<td>' + money(p.wage, p.wageCur) + '</td>' : '') + (C.hasValue ? '<td>' + money(p.value, p.valueCur) + '</td>' : '') +
        C.keys.map(function (k) { return '<td style="' + pctBg(pct(p, k)) + '" title="' + (fin(pct(p, k)) ? 'Percentil ' + NF[0].format(pct(p, k)) : 'Fora do percentil') + '">' + fmt(k, val(p, k)) + '</td>'; }).join('') + '</tr>';
    });
    $('table').innerHTML = h + '</tbody>';
    $('tableHint').textContent = '· ' + rows.length + ' jogadores' + (rows.length > 400 ? ' (mostrando 400)' : '');
  }

  // ---------- tooltip e eventos ----------

  function tip(html, ev) {
    var t = $('tip'); t.innerHTML = html; t.hidden = false;
    var x = ev.clientX + 14, y = ev.clientY + 14;
    if (x + t.offsetWidth > innerWidth - 8) x = ev.clientX - t.offsetWidth - 14;
    if (y + t.offsetHeight > innerHeight - 8) y = ev.clientY - t.offsetHeight - 14;
    t.style.left = Math.max(8, x) + 'px'; t.style.top = Math.max(8, y) + 'px';
  }
  function untip() { $('tip').hidden = true; }

  function toggle(k) {
    var i = ui.sel.indexOf(k);
    if (i >= 0) ui.sel.splice(i, 1); else { ui.sel.push(k); if (ui.sel.length > 3) ui.sel.shift(); }
    render();
  }

  function bind() {
    $('fComp').addEventListener('change', function (e) { ui.comp = e.target.value; ui.sel = []; render(); });
    $('fGroup').addEventListener('change', function (e) { ui.group = e.target.value; ui.sortKey = 'score'; ui.sortDir = -1; render(); });
    $('fMin').addEventListener('input', function (e) { ui.minMins = +e.target.value; render(); });
    $('fAge').addEventListener('input', function (e) { ui.ageMax = e.target.value; render(); });
    $('fSearch').addEventListener('input', function (e) { ui.search = e.target.value; slice(); renderTable(); save(); });
    $('axX').addEventListener('change', function (e) { ui.x = e.target.value; render(); });
    $('axY').addEventListener('change', function (e) { ui.y = e.target.value; render(); });
    $('table').addEventListener('click', function (e) {
      var th = e.target.closest('th[data-sort]');
      if (th) { var k = th.getAttribute('data-sort'); if (ui.sortKey === k) ui.sortDir = -ui.sortDir; else { ui.sortKey = k; ui.sortDir = ['rank', 'name', 'age'].indexOf(k) >= 0 ? 1 : -1; } renderTable(); save(); return; }
      var tr = e.target.closest('tr[data-key]'); if (tr) toggle(tr.getAttribute('data-key'));
    });
    $('selList').addEventListener('click', function (e) { var b = e.target.closest('[data-unsel]'); if (b) toggle(b.getAttribute('data-unsel')); });
    $('similar').addEventListener('click', function (e) { var b = e.target.closest('[data-pick]'); if (b) toggle(b.getAttribute('data-pick')); });
    var sc = $('scatter');
    sc.addEventListener('mousemove', function (e) {
      var h = e.target.closest('.hit'); if (!h || !sc._pts) return untip();
      var p = sc._pts[+h.getAttribute('data-i')];
      tip('<b>' + esc(p.name) + '</b> <span class="m">' + esc(p.team) + (fin(p.age) ? ' · ' + p.age : '') + '</span><br>' + esc(label(ui.x)) + ': ' + fmt(ui.x, val(p, ui.x)) + '<br>' + esc(label(ui.y)) + ': ' + fmt(ui.y, val(p, ui.y)) + (fin(p._r) && ui.y === 'score' ? '<br>Vs. esperado: <b>' + (p._r > 0 ? '+' : '') + NF[0].format(p._r) + ' pts</b>' : '') + '<br><span class="m">' + fmt('mins', p.mins) + ' min</span>', e);
    });
    sc.addEventListener('mouseleave', untip);
    sc.addEventListener('click', function (e) { var h = e.target.closest('.hit'); if (h && sc._pts) { untip(); toggle(key(sc._pts[+h.getAttribute('data-i')])); } });
    var rd = $('radar');
    rd.addEventListener('mousemove', function (e) {
      var h = e.target.closest('.hit'); if (!h || !rd._ps) return untip();
      var p = rd._ps[+h.getAttribute('data-j')], k = h.getAttribute('data-k');
      tip('<b>' + esc(p.name) + '</b><br>' + esc(label(k)) + '<br>' + fmt(k, val(p, k)) + ' · percentil <b>' + NF[0].format(pct(p, k)) + '</b>', e);
    });
    rd.addEventListener('mouseleave', untip);
    var lastW = 0;
    if (window.ResizeObserver) new ResizeObserver(function () { var w = sc.clientWidth; if (D && Math.abs(w - lastW) > 8) { lastW = w; renderScatter(); } }).observe(sc);
  }

  function render() {
    slice();
    renderControls();
    renderKpis();
    renderScatter();
    renderCompare();
    renderSimilar();
    renderTable();
    save();
  }

  function fail(text) { var m = $('msg'); m.hidden = false; m.textContent = text; $('subtitle').textContent = 'Sem dados'; }

  fetch('data.json', { cache: 'no-cache' }).then(function (r) {
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return r.json();
  }).then(function (data) {
    D = data;
    D.metrics.forEach(function (m) { MET[m.key] = m; });
    if (D.sample) { var m = $('msg'); m.hidden = false; m.textContent = 'Dados de exemplo inventados, só para mostrar a página. Os números reais aparecem depois da primeira carga da API.'; }
    if (!D.competitions.length) return fail('O banco ainda não tem jogadores. Rode `python -m moneyball ingest` e depois `python -m moneyball export`.');
    if (!D.competitions.some(function (c) { return c.id + '|' + c.season === ui.comp; })) ui.comp = D.competitions[0].id + '|' + D.competitions[0].season;
    bind();
    render();
  }).catch(function (e) {
    fail('Não consegui ler data.json (' + e.message + '). Gere com `python -m moneyball export` e abra a página por um servidor (`python -m moneyball serve`), não direto do disco.');
  });
})();
