// Página do Moneyball: lê data.json (gerado por `python -m moneyball export`) e desenha tudo no navegador.
// Não calcula score nem percentil: isso vem pronto do banco (views do schema mart).
(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var LS = 'moneyball-real-ui-v1';
  var SER = ['var(--s1)', 'var(--s2)', 'var(--s3)'];
  // funções (volante, ponta...) vêm da escalação ou das estatísticas; os setores em maiúscula são de quem ficou sem função
  var GROUPS = { gk: 'Goleiros', cb: 'Zagueiros', fb: 'Laterais e alas', dm: 'Volantes', b2b: 'Meias centrais', am: 'Meias ofensivos', w: 'Pontas', st: 'Centroavantes',
    GK: 'Goleiros (sem função)', DEF: 'Defensores (sem função)', MID: 'Meio-campistas (sem função)', ATT: 'Atacantes (sem função)', UNK: 'Sem posição' };
  var ROLE = { gk: 'Goleiro', cb: 'Zagueiro', fb: 'Lateral/ala', dm: 'Volante', b2b: 'Meia central', am: 'Meia ofensivo', w: 'Ponta', st: 'Centroavante',
    GK: 'Goleiro', DEF: 'Defensor', MID: 'Meio-campista', ATT: 'Atacante', UNK: 'Sem posição' };
  var ORDER = ['gk', 'cb', 'fb', 'dm', 'b2b', 'am', 'w', 'st', 'GK', 'DEF', 'MID', 'ATT', 'UNK'];
  function byOrder(a, b) { return (ORDER.indexOf(a) + 1 || 99) - (ORDER.indexOf(b) + 1 || 99); }
  var NF = [0, 1, 2].map(function (d) { return new Intl.NumberFormat('pt-BR', { minimumFractionDigits: d, maximumFractionDigits: d }); });

  var D = null, MET = {}, ui = {};
  try { ui = JSON.parse(localStorage.getItem(LS) || '{}') || {}; } catch (e) { ui = {}; }
  ui = Object.assign({ hist: { lvl: true, adj: true, ctry: false, own: false }, skRef: { l: true, c: true, w: true }, comp: '', group: 'MID', minMins: 900, ageMax: '', search: '', sel: [], sortKey: 'score', sortDir: -1, x: '', y: '' }, ui);
  function save() { try { localStorage.setItem(LS, JSON.stringify(ui)); } catch (e) { /* sem armazenamento */ } }

  function esc(s) { return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]; }); }
  function fin(x) { return typeof x === 'number' && isFinite(x); }
  function money(v, cur) {
    if (!fin(v)) return '—';
    var s = v >= 1e6 ? NF[v >= 1e8 ? 0 : 1].format(v / 1e6) + ' mi' : v >= 1e3 ? NF[0].format(v / 1e3) + ' mil' : NF[0].format(v);
    return ({ EUR: '€', BRL: 'R$', USD: 'US$', GBP: '£' }[cur] || cur || '') + ' ' + s;
  }
  function fdate(d) { return d ? d.slice(8, 10) + '/' + d.slice(5, 7) + '/' + d.slice(0, 4) : ''; }
  function eur2(v) { return fin(v) ? money(v, 'EUR') : '—'; }   // valores de mercado sempre em euro
  function eurRange(lo, hi) {
    if (lo >= 1e6 && hi >= 1e6) return '€ ' + NF[hi >= 1e8 ? 0 : 1].format(lo / 1e6) + ' a ' + NF[hi >= 1e8 ? 0 : 1].format(hi / 1e6) + ' mi';
    return eur2(lo) + ' a ' + eur2(hi);
  }
  function xCell(r) { return '<b class="' + (r >= 1.5 ? 'vfm-good' : r <= 0.67 ? 'vfm-bad' : '') + '">' + NF[1].format(r) + '×</b>'; }
  function cap1(t) { return t.charAt(0).toUpperCase() + t.slice(1); }
  // produção pelo preço (value.py): percentil do score entre quem custa parecido (mesma liga, função e idade)
  function ppVerdict(x) {
    return x >= 75 ? 'produz bem mais que quem custa o mesmo' : x >= 60 ? 'produz mais que quem custa o mesmo' : x > 40 ? 'produz o esperado pelo preço'
      : x > 25 ? 'produz menos que quem custa o mesmo' : 'produz bem menos que quem custa o mesmo';
  }
  function ppCell(x) {
    if (!fin(x)) return '<span class="dim">—</span>';
    return '<b class="' + (x >= 70 ? 'vfm-good' : x <= 30 ? 'vfm-bad' : '') + '" title="Percentil da produção entre quem custa parecido: ' + ppVerdict(x) + '">' + NF[0].format(x) + '</b>';
  }
  function fmt(k, v) {
    if (!fin(v)) return '—';
    if (k === 'wage' || k === 'value') return money(v);
    var m = MET[k];
    if (k === 'npxg_shot') return NF[2].format(v);
    if (m && m.kind === 'rate') return NF[0].format(v * 100) + '%';
    if (m && m.kind === 'diff') return (v > 0 ? '+' : '') + NF[Math.abs(v) >= 10 ? 1 : 2].format(v);
    if (k === 'score' || k === 'scoreAdj' || k === 'scoreCountry' || k === 'mins') return NF[0].format(v);
    return NF[Math.abs(v) >= 10 ? 1 : 2].format(v);
  }
  function pctBg(pc) {
    if (!fin(pc)) return '';
    var d = (pc - 50) / 50, a = Math.min(0.42, Math.abs(d) * 0.42);
    return 'background:rgba(var(' + (d >= 0 ? '--pos' : '--neg') + '),' + a.toFixed(3) + ')';
  }
  // linha do ranking por função (roleRows) tem chave própria: o mesmo jogador aparece em mais de uma função
  function key(p) { return p._rk || (p.comp + '|' + p.season + '|' + p.id); }
  // abaixo do mínimo de minutos o score existe, mas boa parte dele é a média da função
  function small(p) { return p.mins < D.settings.minMinutes && fin(p.score); }
  function relText(r) { return fin(r) ? NF[0].format(100 * r) + '% do número é do próprio jogador; o resto é a média da função' : ''; }
  // foto do jogador (a da API, por id); sem foto ou com erro ficam as iniciais
  var PHOTOS = {};
  function avatar(p, cls) {
    var u = p.photo || PHOTOS[p.id], ini = String(p.name || '?').replace(/\./g, '').split(' ').filter(Boolean).map(function (w) { return w[0]; }).slice(-2).join('').toUpperCase();
    return '<span class="av' + (cls ? ' ' + cls : '') + '" aria-hidden="true"><i>' + esc(ini) + '</i>' + (u ? '<img src="' + esc(u) + '" alt="" loading="lazy" onerror="this.remove()">' : '') + '</span>';
  }
  function smallTag(p) {
    return small(p) ? ' <span class="tag small" title="Menos de ' + D.settings.minMinutes + ' min: fora da régua do ranking. ' + esc(relText(p.rel)) + '">amostra pequena</span>' : '';
  }
  // desvios-padrão acima da média da régua, de volta do score (score = 100/(1+e^(-1,7017x))): separa o topo,
  // onde o score fica todo acima de 95
  function sig(s) {
    if (!fin(s) || (D.settings && D.settings.scoreMethod === 'pct')) return null;
    var x = Math.min(99.95, Math.max(0.05, s));
    return Math.log(x / (100 - x)) / 1.7017;
  }
  function fromSig(z) { return fin(z) ? Math.round(1000 / (1 + Math.exp(-1.7017 * z))) / 10 : null; }
  // score da temporada (o de antes): o nível ficou em score/scoreCountry/scoreAdj, a temporada em ss = [liga, país, mundo]
  function seasonAdj(p) { return p.ss ? p.ss[2] : p.scoreAdj; }
  // nível numa função: o nível dele, trocando a parte da temporada atual (peso lv[3]) pelo desempenho só naquela função
  function roleLevel(p, b) {
    var rl = p.rl && p.rl[b[0]];   // nível calculado naquela função (level.py)
    if (rl) return { scoreAdj: rl[0], score: rl[1], scoreCountry: rl[2] };
    if (!p.lv || !p.ss || !fin(b[3]) || !fin(p.ss[2])) return { scoreAdj: b[3], score: b[4], scoreCountry: b[5] };
    var d = (sig(b[3]) - sig(p.ss[2])) * p.lv[3];
    var at = function (cur, sd) { return fin(cur) && sd ? fromSig(sig(cur) + d / sd) : null; };
    return { scoreAdj: at(p.scoreAdj, p.lv[4]), score: at(p.score, p.lv[5]), scoreCountry: at(p.scoreCountry, p.lv[6]) };
  }
  function sigTxt(s) { var z = sig(s); return z == null ? '' : (z >= 0 ? '+' : '−') + NF[1].format(Math.abs(z)) + 'σ'; }
  function sigCell(s) { var t = sigTxt(s); return t ? ' <small class="sig" title="Desvios-padrão acima da média dos da mesma função nesta régua">' + t + '</small>' : ''; }
  function label(k) { return k === 'scoreAdj' ? 'Nível mundo (todas as ligas)' : k === 'scoreCountry' ? 'Nível país' : k === 'score' ? 'Nível liga' : k === 'wage' ? 'Salário anual' : k === 'value' ? 'Valor de mercado' : k === 'mins' ? 'Minutos' : (MET[k] ? MET[k].label : k); }
  function val(p, k) { return k === 'scoreAdj' ? p.scoreAdj : k === 'scoreCountry' ? p.scoreCountry : k === 'score' ? p.score : k === 'wage' ? p.wage : k === 'value' ? p.value : k === 'mins' ? p.mins : (p.m[k] ? p.m[k][0] : null); }
  function pct(p, k) { return p.m[k] ? p.m[k][1] : null; }

  // ---------- recorte atual ----------

  var C = {}, ROLE_ROWS = {};
  // Quem jogou em mais de uma função (score combinado) entra no ranking de cada uma, com os minutos, o score e as
  // métricas só dos jogos naquela função (mart.player_role_score/metric) — a mesma conta da visão por função do
  // perfil. A produção pelo preço dessas linhas sai da mesma conta do perfil (valueView).
  function roleRows(comp, pool) {
    if (ROLE_ROWS[comp]) return ROLE_ROWS[comp];
    var out = [];
    pool.forEach(function (p) {
      var bl = D.settings.roleBlend && (p.rs || []).filter(function (b) { return fin(b[3]); });
      if (!bl || bl.length < 2) { out.push(p); return; }
      bl.forEach(function (b) {
        var rl = roleLevel(p, b);
        var q = Object.assign({}, p, { group: b[0], mins: b[1], _matches: b[2], scoreAdj: rl.scoreAdj, score: rl.score, scoreCountry: rl.scoreCountry,
          ss: [b[4], b[5], b[3]], m: b[6] || {}, _season: p, _view: b[0], _orig: p, _blocks: bl, _rk: key(p) + '|' + b[0], groupSrc: null });
        var vv = valueView(q); q.vp = vv.vp; q.vfm = vv.vp ? vv.vp[0] : null;
        out.push(q);
      });
    });
    return (ROLE_ROWS[comp] = out);
  }
  function roleTag(p) {
    if (!p._season) return '';
    var other = p._blocks.filter(function (b) { return b[0] !== p.group; }).map(function (b) { return (ROLE[b[0]] || b[0]).toLowerCase() + ' ' + fmt('mins', b[1]) + ' min'; });
    return ' <span class="tag role-split" title="Score, minutos e números só dos ' + p._matches + ' jogos como ' + esc((ROLE[p.group] || p.group).toLowerCase()) +
      '. Na temporada também jogou de ' + esc(other.join(', ')) + '; o nível na função principal (' + esc((ROLE[p._season.group] || p._season.group).toLowerCase()) + ') é ' + fmt('scoreAdj', p._season.scoreAdj) + ' no mundo.">+ ' +
      esc(p._blocks.filter(function (b) { return b[0] !== p.group; }).map(function (b) { return (ROLE[b[0]] || b[0]).toLowerCase(); }).join(', ')) + '</span>';
  }
  function slice() {
    var comp = ui.comp, pool = D.players.filter(function (p) { return p.comp + '|' + p.season === comp; });
    var split = roleRows(comp, pool);
    var groups = {};
    // só funções com alguém no mínimo de minutos do score: as outras não teriam ranking
    split.forEach(function (p) { if (p.mins >= D.settings.minMinutes) groups[p.group] = (groups[p.group] || 0) + 1; });
    if (!groups[ui.group]) ui.group = groups.dm ? 'dm' : Object.keys(groups).sort(byOrder)[0];
    var inGroup = split.filter(function (p) { return p.group === ui.group; });
    var keys = (D.weights[ui.group] || []).map(function (w) { return w[0]; });
    var q = ui.search.trim().toLowerCase(), ageMax = +ui.ageMax || 0;
    var shown = inGroup.filter(function (p) {
      if (p.mins < ui.minMins) return false;
      if (ageMax && fin(p.age) && p.age > ageMax) return false;
      if (q && (p.name + ' ' + p.team + ' ' + (p.nat || '')).toLowerCase().indexOf(q) < 0) return false;
      return true;
    });
    var ranked = inGroup.filter(function (p) { return fin(p.score) && p.mins >= D.settings.minMinutes; }).sort(function (a, b) { return b.score - a.score; });
    var rank = {}; ranked.forEach(function (p, i) { rank[key(p)] = i + 1; });
    var byKey = {}; pool.forEach(function (p) { byKey[key(p)] = p; }); split.forEach(function (p) { byKey[key(p)] = p; });
    ui.sel = ui.sel.filter(function (k) { return byKey[k]; });
    if (!ui.sel.length && ranked.length) ui.sel = [key(ranked[0])];
    C = { pool: pool, split: split, groups: groups, inGroup: inGroup, keys: keys, shown: shown, ranked: ranked, rank: rank, byKey: byKey,
      hasWage: inGroup.some(function (p) { return fin(p.wage); }), hasValue: inGroup.some(function (p) { return fin(p.value); }) };
  }

  // ---------- controles ----------

  function renderControls() {
    // País -> competições do país -> temporadas da competição (ui.comp continua 'id|temporada')
    var cur = curComp(), countries = countryList();
    $('fCountry').innerHTML = countries.map(function (k) { return '<option value="' + esc(k) + '">' + esc(countryLabel(k)) + '</option>'; }).join('');
    $('fCountry').value = cur.country || '';
    var comps = compsOf(cur.country);
    $('fComp').innerHTML = comps.map(function (c) {
      return '<option value="' + c.id + '">' + esc(c.name + (c.strength !== 1 ? ' (nível ' + NF[2].format(c.strength) + ')' : '')) + '</option>';
    }).join('');
    $('fComp').value = String(cur.id);
    $('fSeason').innerHTML = seasonsOf(cur.id).map(function (y) { return '<option value="' + y + '">' + esc(seasonLabel(cur, y)) + '</option>'; }).join('');
    $('fSeason').value = String(cur.season);
    var gOpts = Object.keys(C.groups).sort(byOrder).map(function (g) { return '<option value="' + g + '">' + esc(GROUPS[g] || g) + ' (' + C.groups[g] + ')</option>'; }).join('');
    var tv = VIEW === 'team';
    $('fGroup').innerHTML = (tv ? '<option value="">Todas as funções</option>' : '') + gOpts;
    $('fGroup').value = tv ? (C.groups[ui.teamGroup] ? ui.teamGroup : '') : ui.group;
    $('fTeamWrap').hidden = !tv;
    if (tv) {
      var ts = teamsOf(ui.comp);
      if (ts.indexOf(ui.team) < 0) ui.team = ts[0] || '';
      $('fTeam').innerHTML = ts.map(function (t) { return '<option>' + esc(t) + '</option>'; }).join('');
      $('fTeam').value = ui.team;
    }
    var mm = VIEW === 'team' ? (ui.teamMin || 0) : ui.minMins;   // cada aba guarda o seu mínimo de minutos
    $('fMin').value = mm;
    $('fMinOut').textContent = mm + ' min';
    $('fAge').value = ui.ageMax;
    $('fSearch').value = ui.search;
    var opts = ['score', 'scoreCountry', 'scoreAdj'].concat(C.hasWage ? ['wage'] : [], C.hasValue ? ['value'] : [], ['mins'], C.keys, D.metrics.map(function (m) { return m.key; }).filter(function (k) { return C.keys.indexOf(k) < 0; }));
    if (opts.indexOf(ui.x) < 0) ui.x = C.hasWage ? 'wage' : (C.keys[0] || 'mins');
    if (opts.indexOf(ui.y) < 0) ui.y = 'score';
    var html = opts.map(function (k) { return '<option value="' + k + '">' + esc(label(k)) + '</option>'; }).join('');
    $('axX').innerHTML = html; $('axY').innerHTML = html;
    $('axX').value = ui.x; $('axY').value = ui.y;
    $('dbMin').textContent = D.settings.minMinutes + ' min';
    Array.prototype.forEach.call(document.querySelectorAll('.js-smin'), function (el) { el.textContent = D.settings.scoreMinMinutes + ' min'; });
    Array.prototype.forEach.call(document.querySelectorAll('.js-min'), function (el) { el.textContent = D.settings.minMinutes; });
  }

  function kpi(k, v, s) { return '<div class="kpi"><div class="k">' + k + '</div><div class="v">' + v + '</div><div class="s">' + s + '</div></div>'; }
  function renderKpis() {
    var best = C.ranked[0], comp = D.competitions.filter(function (c) { return c.id + '|' + c.season === ui.comp; })[0];
    var when = D.lastLoad && D.lastLoad.at ? new Date(D.lastLoad.at).toLocaleString('pt-BR', { dateStyle: 'short', timeStyle: 'short' }) : '—';
    $('kpis').innerHTML =
      kpi('Jogadores', NF[0].format(C.pool.length), comp ? esc(compName(comp)) : '') +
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
    return ({ rating: 'Nota', np_goals90: 'Gols s/ pên', goals90: 'Gols', assists90: 'Assist.', ga90: 'G+A', shots90: 'Finaliz.', shots_on90: 'No gol', shot_on_pct: 'No gol %', conversion: 'Conversão', key_passes90: 'Passe dec.', passes90: 'Passes', tackles90: 'Desarmes', interceptions90: 'Intercep.', blocks90: 'Bloqueios', recoveries90: 'Recup.', duels_won90: 'Duelos G', duel_pct: 'Duelos %', dribbles90: 'Dribles', dribble_pct: 'Drible %', dribbled_past90: 'Driblado', fouls_drawn90: 'F sofridas', fouls_committed90: 'Faltas', cards90: 'Cartões', saves90: 'Defesas', conceded90: 'Sofridos', save_pct: 'Defesa %', prog_passes90: 'Passe prog.', passes_box90: 'Passe área', prog_carries90: 'Cond. prog.', carries_final3_90: 'Cond. 3º terço', sca90: 'Ações finaliz.', xag90: 'xA', xg_buildup90: 'xG constr.', xt90: 'xT', clearances90: 'Cortes', aerials_won90: 'Aéreos G', aerial_pct: 'Aéreo %', sca_open90: 'Ações finaliz. (rolando)', losses90: 'Perdas', vaep_off90: 'VAEP of.', vaep_def90: 'VAEP def.', gk_sweeper90: 'Líbero', gk_claim_pct: 'Aéreas %', npxg90: 'npxG', npxg_shot: 'xG/final.', goals_xg90: 'G − xG', gk_prevented90: 'Gols evitados' })[k] || k;
  }
  function renderCompare() {
    var ps = ui.sel.map(function (k) { return C.byKey[k]; }).filter(Boolean);
    $('selList').innerHTML = ps.length ? ps.map(function (p, j) { return '<span class="sel"><i style="background:' + SER[j] + '"></i>' + avatar(p, 'xs') + '<a href="#perfil-' + p.id + '">' + esc(p.name) + '</a><button type="button" data-unsel="' + esc(key(p)) + '" aria-label="Tirar ' + esc(p.name) + '">✕</button></span>'; }).join('') : '<span class="hint">Clique em jogadores no ranking ou no gráfico.</span>';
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
    var cands = C.split.filter(function (p) { return p.id !== base.id && p.group === base.group && p.mins >= D.settings.minMinutes; });
    var res = cands.map(function (p) {
      var n = 0, s = 0;
      keys.forEach(function (k) { if (fin(pct(p, k))) { n++; s += Math.pow(pct(p, k) - pct(base, k), 2); } });
      return { p: p, sim: n >= Math.max(3, keys.length * 0.6) ? 100 - Math.sqrt(s / n) : null };
    }).filter(function (r) { return r.sim != null; }).sort(function (a, b) { return b.sim - a.sim; }).slice(0, 8);
    if (!res.length) { $('similar').innerHTML = '<p class="hint">Sem jogadores comparáveis no grupo (é preciso ter o mínimo de minutos).</p>'; return; }
    $('similar').innerHTML = '<div class="sim">' + res.map(function (r) {
      var p = r.p, cheaper = fin(p.wage) && fin(base.wage) && p.wage < base.wage;
      return '<button type="button" data-pick="' + esc(key(p)) + '"><span class="head">' + avatar(p, 'sm') + '<b>' + esc(p.name) + '</b></span><small>' + esc(p.team) + (fin(p.age) ? ' · ' + p.age + ' anos' : '') + ' · ' + fmt('mins', p.mins) + ' min</small>' +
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
      { k: 'score', l: 'Liga', title: 'Nível liga: só contra os da mesma função nesta competição (três últimas temporadas juntas)', get: function (p) { return p.score; } },
      { k: 'scoreCountry', l: 'País', title: 'Nível país: contra os da mesma função em todas as competições do país, com o nível de cada uma', get: function (p) { return p.scoreCountry; } },
      { k: 'scoreAdj', l: 'Mundo', title: 'Nível mundo: contra os da mesma função em todas as ligas carregadas, com o nível de cada uma. O número pequeno (σ) é quantos desvios-padrão acima da média ele está', get: function (p) { return p.scoreAdj; } },
      { k: 'season', l: 'Temp.', title: 'Score só desta temporada (mundo), sem juntar as anteriores', get: function (p) { return seasonAdj(p); } }
    ];
    if (C.hasWage) cols.push({ k: 'wage', l: 'Salário/ano', get: function (p) { return p.wage; } });
    if (C.hasValue) {
      cols.push({ k: 'value', l: 'Valor', title: 'Valor de mercado no fim da temporada (Transfermarkt), em euros', get: function (p) { return p.value; } });
      cols.push({ k: 'vfm', l: 'Pelo preço', title: 'Produção pelo preço: percentil do score mundo entre jogadores da mesma liga e função com preço e idade parecidos (todas as temporadas carregadas). 50 = produz o esperado pelo que custa; acima de 50, mais', get: function (p) { return p.vfm; } });
    }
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
        '<td class="l"><div class="who">' + avatar(p) + '<div><a class="pn" href="#perfil-' + p.id + '" title="Abrir perfil' + (p._season ? ' na visão ' + esc((ROLE[p.group] || p.group).toLowerCase()) : '') + '"' +
          (p._season ? ' data-rv="' + p.group + '" data-pk="' + esc(key(p._season)) + '"' : '') + '>' + esc(p.name) + '</a>' + roleTag(p) + (p.teams > 1 ? ' <span class="tag" title="Jogou por mais de um time na temporada">' + p.teams + ' times</span>' : '') +
          (p.groupSrc === 'stats' ? ' <span class="tag" title="Poucos jogos como titular: função estimada pelas estatísticas">est.</span>' : '') + smallTag(p) + '<span class="pc">' + esc(p.team) + (p.nat ? ' · ' + esc(p.nat) : '') + '</span></div></div></td>' +
        '<td>' + (fin(p.age) ? p.age : '—') + '</td><td>' + fmt('mins', p.mins) + '</td>' +
        '<td>' + (fin(p.score) ? '<span class="sb"><span><i style="width:' + p.score.toFixed(0) + '%"></i></span><b>' + fmt('score', p.score) + '</b></span>' + sigCell(p.score) : '<span class="dim">—</span>') + '</td>' +
        '<td>' + (fin(p.scoreCountry) ? '<b>' + fmt('scoreCountry', p.scoreCountry) + '</b>' + sigCell(p.scoreCountry) : '<span class="dim">—</span>') + '</td>' +
        '<td>' + (fin(p.scoreAdj) ? '<b>' + fmt('scoreAdj', p.scoreAdj) + '</b>' + sigCell(p.scoreAdj) : '<span class="dim">—</span>') + '</td>' +
        '<td class="dim">' + (fin(seasonAdj(p)) ? fmt('scoreAdj', seasonAdj(p)) : '—') + '</td>' +
        (C.hasWage ? '<td>' + money(p.wage, p.wageCur) + '</td>' : '') + (C.hasValue ? '<td>' + money(p.value, p.valueCur) + (p.valEst ? ' <span class="tag" title="Estimado (faixa provável ' + esc(eur2(p.val[9])) + ' a ' + esc(eur2(p.val[10])) + '): o último valor oficial da Transfermarkt é de ' + esc(fdate(p.val[8])) + '">est.</span>' : '') + '</td><td>' + ppCell(p.vfm) + '</td>' : '') +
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
    $('fCountry').addEventListener('change', function (e) {
      var c = compsOf(e.target.value)[0];  // primeira competição do país, temporada mais recente
      if (c) { ui.comp = c.id + '|' + seasonsOf(c.id)[0]; ui.sel = []; render(); }
    });
    $('fComp').addEventListener('change', function (e) {
      var id = +e.target.value, ys = seasonsOf(id), y = curComp().season;
      ui.comp = id + '|' + (ys.indexOf(y) >= 0 ? y : ys[0]); ui.sel = []; render();
    });
    $('fSeason').addEventListener('change', function (e) { ui.comp = curComp().id + '|' + e.target.value; ui.sel = []; render(); });
    $('fGroup').addEventListener('change', function (e) {
      if (VIEW === 'team') ui.teamGroup = e.target.value; else { ui.group = e.target.value; ui.sortKey = 'score'; ui.sortDir = -1; }
      render();
    });
    $('fTeam').addEventListener('change', function (e) { ui.team = e.target.value; render(); document.title = ui.team + ' · Times · Moneyball'; });
    $('fMin').addEventListener('input', function (e) { if (VIEW === 'team') ui.teamMin = +e.target.value; else ui.minMins = +e.target.value; render(); });
    $('fAge').addEventListener('input', function (e) { ui.ageMax = e.target.value; render(); });
    $('fSearch').addEventListener('input', function (e) { ui.search = e.target.value; slice(); renderTable(); renderTeam(); save(); });
    $('tMode').addEventListener('click', function (e) {
      var b = e.target.closest('[data-mode]'); if (!b) return;
      ui.teamMode = b.getAttribute('data-mode'); if (/^(sk|m):/.test(ui.teamSort || '')) ui.teamSort = 'mins';
      save(); renderTeam();
    });
    $('tBody').addEventListener('click', function (e) {
      var th = e.target.closest('th[data-tsort]'); if (!th) return;
      var k = th.getAttribute('data-tsort');
      if ((ui.teamSort || 'mins') === k) ui.teamDir = -(ui.teamDir || -1); else { ui.teamSort = k; ui.teamDir = ['name', 'age'].indexOf(k) >= 0 ? 1 : -1; }
      renderTeam(); save();
    });
    $('axX').addEventListener('change', function (e) { ui.x = e.target.value; render(); });
    $('axY').addEventListener('change', function (e) { ui.y = e.target.value; render(); });
    $('table').addEventListener('click', function (e) {
      var th = e.target.closest('th[data-sort]');
      if (th) { var k = th.getAttribute('data-sort'); if (ui.sortKey === k) ui.sortDir = -ui.sortDir; else { ui.sortKey = k; ui.sortDir = ['rank', 'name', 'age'].indexOf(k) >= 0 ? 1 : -1; } renderTable(); save(); return; }
      var a = e.target.closest('a');
      if (a) {   // link do nome abre o perfil; da linha de uma função, já na visão daquela função e temporada
        if (a.hasAttribute('data-rv')) { ui.roleView = a.getAttribute('data-rv'); P.id = +a.getAttribute('href').replace('#perfil-', ''); P.key = a.getAttribute('data-pk'); }
        return;
      }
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

  // ---------- perfil do jogador ----------

  function compOf(p) { return D.competitions.filter(function (c) { return c.id === p.comp && c.season === p.season; })[0]; }
  // ---------- país, competição e temporada ----------
  var COUNTRY = { Brazil: ['Brasil', '🇧🇷'], England: ['Inglaterra', '\u{1F3F4}\u{E0067}\u{E0062}\u{E0065}\u{E006E}\u{E0067}\u{E007F}'], Spain: ['Espanha', '🇪🇸'], Italy: ['Itália', '🇮🇹'],
    Germany: ['Alemanha', '🇩🇪'], France: ['França', '🇫🇷'], Portugal: ['Portugal', '🇵🇹'], Argentina: ['Argentina', '🇦🇷'],
    Netherlands: ['Holanda', '🇳🇱'], Belgium: ['Bélgica', '🇧🇪'], USA: ['Estados Unidos', '🇺🇸'], Mexico: ['México', '🇲🇽'],
    'Saudi-Arabia': ['Arábia Saudita', '🇸🇦'], Turkey: ['Turquia', '🇹🇷'], Japan: ['Japão', '🇯🇵'], World: ['Internacional', '🌍'] };
  // explicação do nível da liga: o usado, o da Opta e o medido com quem trocou de liga
  function levelNote(c) {
    if (!c) return '';
    var t = 'Nível usado: ' + NF[2].format(c.strength);
    if (c.ext === '71') return t + ' (referência).';
    if (fin(c.prior)) t += ' · Opta: ' + NF[2].format(c.prior);
    if (fin(c.measured)) t += ' · medido com ' + c.movers + ' jogadores que trocaram de liga: ' + NF[2].format(c.measured);
    if (fin(c.full) && Math.abs(c.full - c.strength) > 0.005) t += ' · diferença de produção ' + NF[2].format(c.full) + ', da qual o score usa ' + NF[0].format(100 * (D.settings.levelScale || 0)) + '% (o resto não se repete no score de quem troca de liga)';
    return t + '.';
  }
  function countryLabel(k) { var c = COUNTRY[k]; return c ? c[1] + ' ' + c[0] : (k || 'Sem país'); }
  function countryName(k) { return COUNTRY[k] ? COUNTRY[k][0] : (k || ''); }
  function curComp() {
    var c = D.competitions.filter(function (x) { return x.id + '|' + x.season === ui.comp; })[0] || D.competitions[0];
    return { id: c.id, season: c.season, country: c.country, name: c.name, ext: c.ext };
  }
  function countryList() {
    var seen = {};
    D.competitions.forEach(function (c) { seen[c.country || ''] = 1; });
    return Object.keys(seen).sort(function (a, b) { return countryName(a).localeCompare(countryName(b), 'pt-BR'); });
  }
  function compsOf(country) {  // uma por competição; ordem: mais forte primeiro
    var by = {};
    D.competitions.forEach(function (c) { if ((c.country || '') === (country || '') && !by[c.id]) by[c.id] = c; });
    return Object.keys(by).map(function (k) { return by[k]; }).sort(function (a, b) { return b.strength - a.strength || a.name.localeCompare(b.name); });
  }
  function seasonsOf(id) {
    return D.competitions.filter(function (c) { return c.id === id; }).map(function (c) { return c.season; }).sort(function (a, b) { return b - a; });
  }
  // ligas europeias: a API usa o ano de início (2025 = 2025/26)
  var SPLIT = { '39': 1, '140': 1, '135': 1, '78': 1, '61': 1, '94': 1, '88': 1, '144': 1, '2': 1, '3': 1 };
  function seasonLabel(c, y) { return SPLIT[c.ext] ? y + '/' + String(y + 1).slice(2) : String(y); }

  function compName(c) { return c.name + ' ' + seasonLabel(c, c.season) + (c.strength !== 1 ? ' (nível ' + NF[2].format(c.strength) + ')' : ''); }
  function isGK(g) { return g === 'GK' || g === 'gk'; }
  function pctAdj(p, k) { return p.m[k] ? p.m[k][2] : null; }
  function pctCountry(p, k) { return p.m[k] ? p.m[k][3] : null; }
  var P = { id: null, key: null }, pIndex = null;

  // índice de jogadores: um por jogador (não por time ou temporada), buscável pelo nome sem acento
  function norm(t) { return String(t || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase(); }
  function buildPlayerIndex() {
    var by = {};
    D.players.forEach(function (p) {
      var b = by[p.id] || (by[p.id] = { id: p.id, latest: p, first: p.season, last: p.season, mins: 0 });
      if (p.season > b.latest.season || (p.season === b.latest.season && p.mins > b.latest.mins)) b.latest = p;
      b.first = Math.min(b.first, p.season); b.last = Math.max(b.last, p.season); b.mins += p.mins || 0;
    });
    var count = {};
    Object.keys(by).forEach(function (id) { var n = by[id].latest.name; count[n] = (count[n] || 0) + 1; });
    pIndex = Object.keys(by).map(function (id) {
      var b = by[id], p = b.latest, born = p.birth ? p.birth.slice(0, 4) : null;
      return {
        id: +id, name: p.name, n: norm(p.name), last: b.last, mins: b.mins,
        // nome repetido: o ano de nascimento separa os homônimos
        label: p.name + (count[p.name] > 1 && born ? ' (' + born + ')' : ''),
        sub: [ROLE[p.group] || '', fin(p.age) ? p.age + ' anos' : '', b.first === b.last ? String(b.first) : b.first + '–' + b.last].filter(Boolean).join(' · '),
        photo: p.photo
      };
    });
  }
  function searchPlayers(q) {
    q = norm(q).trim();
    if (q.length < 2) return [];
    var words = q.split(/\s+/);
    return pIndex.filter(function (x) { return words.every(function (w) { return x.n.indexOf(w) >= 0; }); })
      .map(function (x) { return { x: x, start: x.n.indexOf(q) === 0 || x.n.indexOf(' ' + q) >= 0 }; })
      .sort(function (a, b) { return (b.start - a.start) || (b.x.last - a.x.last) || (b.x.mins - a.x.mins); })
      .slice(0, 12).map(function (r) { return r.x; });
  }
  function showResults(list) {
    var box = $('pResults');
    box.hidden = !list.length;
    $('pSearch').setAttribute('aria-expanded', String(!!list.length));
    box.innerHTML = list.map(function (x, i) {
      return '<button type="button" role="option" data-pid="' + x.id + '"' + (i === 0 ? ' class="first"' : '') + '>' +
        (x.photo ? '<img src="' + esc(x.photo) + '" alt="" loading="lazy" onerror="this.remove()">' : '<span class="ph"></span>') +
        '<span><b>' + esc(x.label) + '</b><small>' + esc(x.sub) + '</small></span></button>';
    }).join('');
  }

  function profileRows(id) {
    var rows = D.players.filter(function (p) { return p.id === id; }).sort(function (a, b) { return b.season - a.season || b.mins - a.mins; });
    var played = rows.filter(function (p) { return p.mins > 0; });
    return played.length ? played : rows; // linhas de 0 minuto (só inscrito) não viram botão
  }

  function roleHtml(p) {
    var src = p.groupSrc, n = p.roleStarts, tag, tip;
    if (src === 'lineup') { tag = NF[0].format(100 * p.roleShare) + '% de ' + n + ' jogos como titular'; tip = 'Função mais frequente nas escalações (formação do time e casa do jogador no desenho)'; }
    else if (src === 'stats') { tag = 'estimada'; tip = (n ? 'Só ' + n + ' jogo' + (n > 1 ? 's' : '') + ' como titular' : 'Sem jogos como titular') + ': função do perfil estatístico mais parecido entre os já classificados pela escalação'; }
    else if (src === 'manual') { tag = 'definida à mão'; tip = 'Marcada em core.player_role'; }
    else { tag = 'só o setor'; tip = 'Sem escalação nem minutos suficientes para estimar a função: vale o setor que a API dá'; }
    return esc(ROLE[p.group] || p.group) + ' <span class="lvl" title="' + esc(tip) + '">' + esc(tag) + '</span>';
  }
  function rolesLine(p) {
    var r = p.roles, ks = r ? Object.keys(r).sort(function (a, b) { return r[b] - r[a] || byOrder(a, b); }) : [];
    if (ks.length < 2 && p.groupSrc !== 'stats') return '';
    if (!ks.length) return '';
    return '<p class="roles">Como titular: ' + ks.map(function (k) { return esc(ROLE[k] || k) + ' <b>' + r[k] + '</b>'; }).join(' · ') + '</p>';
  }
  function skillList(p) {
    return D.skills.filter(function (s) { return s.applies === 'all' || (s.applies === 'gk') === isGK(p.group); });
  }

  // médias da mesma função e temporada (quem tem o mínimo de minutos), na escala do mundo: liga, país e mundo
  var SK_REFS = [
    // mesmas cores do gráfico de score por temporada: país laranja, liga tracejada
    { k: 'l', label: 'Liga', color: 'var(--muted)', dash: '4 3' },
    { k: 'c', label: 'País', color: 'var(--s2)', dash: '' },
    { k: 'w', label: 'Mundo', color: 'var(--s3)', dash: '' }
  ];
  function skillRefs(p) {
    var b = D.bench && D.bench[p.season] && D.bench[p.season][p.group], c = compOf(p);
    if (!b) return {};
    var out = { l: b.l[p.comp] || null, c: (c && b.c[c.country]) || null, w: b.w || null };
    // país com uma competição só carregada nessa função: a média do país é a da liga
    if (out.c && out.l && out.c.n === out.l.n) out.c.same = true;
    return out;
  }
  function refOn(r) { return ui.skRef[r.k] !== false; }
  function refVal(ref, sk) { var i = D.skills.indexOf(sk); return ref && fin(ref.v[i]) ? ref.v[i] : null; }
  // fases do jogo → skills → métricas. Goleiro começa pelo gol; os demais pela posse (construção → finalização)
  var PHASES = [
    { phase: 'Gol', sk: 'gk_defesas', title: 'Defesas', keys: ['saves90', 'save_pct', 'gk_prevented90'] },
    { phase: 'Gol', sk: 'gk_vazado', title: 'Gols sofridos', keys: ['conceded90'] },
    { phase: 'Gol', sk: null, title: 'Fora da linha', keys: ['gk_sweeper90', 'gk_claim_pct'] },
    { phase: 'Com a bola', sk: 'passe', title: 'Construção', keys: ['passes90', 'prog_passes90', 'xg_buildup90', 'losses90'] },
    { phase: 'Com a bola', sk: 'drible', title: 'Progressão', keys: ['dribbles90', 'dribble_pct', 'prog_carries90', 'carries_final3_90', 'fouls_drawn90'] },
    { phase: 'Com a bola', sk: 'criacao', title: 'Criação', keys: ['key_passes90', 'passes_box90', 'sca90', 'sca_open90', 'xag90', 'xt90', 'assists90'] },
    { phase: 'Com a bola', sk: 'finalizacao', title: 'Finalização', keys: ['shots90', 'shots_on90', 'shot_on_pct', 'conversion', 'npxg90', 'npxg_shot', 'goals90', 'np_goals90', 'goals_xg90', 'ga90'] },
    { phase: 'Sem a bola', sk: 'defesa', title: 'Recuperação', keys: ['tackles90', 'interceptions90', 'recoveries90', 'blocks90', 'clearances90', 'dribbled_past90'] },
    { phase: 'Sem a bola', sk: 'duelos', title: 'Duelos', keys: ['duels_won90', 'duel_pct', 'aerials_won90', 'aerial_pct'] },
    { phase: 'Sem a bola', sk: 'disciplina', title: 'Disciplina', keys: ['fouls_committed90', 'cards90'] },
    { phase: 'Geral', sk: null, title: 'Nota da API', keys: ['rating'] },
    { phase: 'Geral', sk: null, title: 'Valor das ações (VAEP)', keys: ['vaep_off90', 'vaep_def90'] }
  ];
  // métricas que vêm da PitchAPI: por 90 só dos jogos que ela cobre (p.adv = [minutos, jogos])
  var PITCH = ['prog_passes90', 'passes_box90', 'prog_carries90', 'carries_final3_90', 'sca90', 'xag90', 'xg_buildup90', 'xt90', 'clearances90', 'aerials_won90', 'aerial_pct',
    'sca_open90', 'losses90', 'vaep_off90', 'vaep_def90', 'gk_sweeper90', 'gk_claim_pct', 'npxg90', 'npxg_shot', 'goals_xg90', 'gk_prevented90'];
  function metricPhases(p) {
    return isGK(p.group) ? PHASES : PHASES.filter(function (g) { return g.phase !== 'Gol'; }).concat(PHASES.filter(function (g) { return g.phase === 'Gol'; }));
  }
  function playerSk(p, sk) { var x = p.sk[sk.key]; return x && fin(x[1]) ? x[1] : null; }
  function refsShown(refs) { return SK_REFS.filter(function (r) { return refs[r.k] && refOn(r) && !(r.k === 'c' && refs[r.k].same); }); }

  function profileRadar(p, skills, refs) {
    var N = skills.length, S = 380, cx = S / 2, cy = S / 2 + 4, R = 120;
    if (N < 3) return '<p class="hint">Poucas skills para um radar.</p>';
    var ang = function (i) { return -Math.PI / 2 + i * 2 * Math.PI / N; };
    var pt = function (i, v) { return [cx + Math.cos(ang(i)) * R * v / 100, cy + Math.sin(ang(i)) * R * v / 100]; };
    var poly = function (get) { return skills.map(function (k, i) { var v = get(k); return pt(i, fin(v) ? Math.max(2, v) : 0).map(function (z) { return z.toFixed(1); }).join(','); }).join(' '); };
    var s = '<svg viewBox="0 0 ' + S + ' ' + (S + 8) + '" role="img" aria-label="Radar de skills de ' + esc(p.name) + ' comparado com as médias da função">';
    [25, 50, 75, 100].forEach(function (v) { s += '<polygon class="ring" points="' + skills.map(function (k, i) { return pt(i, v).join(','); }).join(' ') + '"/>'; });
    skills.forEach(function (k, i) {
      var e = pt(i, 100), l = pt(i, 122), a = Math.cos(ang(i));
      s += '<line class="ring" x1="' + cx + '" y1="' + cy + '" x2="' + e[0] + '" y2="' + e[1] + '"/>';
      s += '<text x="' + l[0].toFixed(1) + '" y="' + (l[1] + 4).toFixed(1) + '" text-anchor="' + (a > 0.3 ? 'start' : a < -0.3 ? 'end' : 'middle') + '">' + esc(k.label) + '</text>';
    });
    s += '<polygon class="area" points="' + poly(function (k) { return playerSk(p, k); }) + '" fill="var(--s1)" stroke="var(--s1)"/>';
    refsShown(refs).reverse().forEach(function (r) {
      s += '<polygon class="ref" points="' + poly(function (k) { return refVal(refs[r.k], k); }) + '" stroke="' + r.color + '"' + (r.dash ? ' stroke-dasharray="' + r.dash + '"' : '') + '/>';
    });
    skills.forEach(function (k, i) {
      var v = playerSk(p, k); if (!fin(v)) return;
      var q = pt(i, Math.max(2, v));
      s += '<circle class="vx" cx="' + q[0].toFixed(1) + '" cy="' + q[1].toFixed(1) + '" r="4" fill="var(--s1)"/>';
    });
    // área de passar o mouse: a fatia inteira do eixo, não só o ponto
    var rh = Math.min(52, R * Math.PI / N * 0.9);
    skills.forEach(function (k, i) { var q = pt(i, 62); s += '<circle class="hit" data-sk="' + k.key + '" cx="' + q[0].toFixed(1) + '" cy="' + q[1].toFixed(1) + '" r="' + rh.toFixed(0) + '"/>'; });
    return s + '</svg>';
  }
  function skillTip(p, sk, refs) {
    var x = p.sk[sk.key] || [], v = playerSk(p, sk);
    var h = '<b>' + esc(sk.label) + '</b><br>' + esc(p.name) + ' <b>' + (fin(v) ? NF[0].format(v) : '—') + '</b>' +
      (fin(x[0]) ? ' <span class="m">· na própria liga p' + NF[0].format(x[0]) + '</span>' : '');
    SK_REFS.forEach(function (r) {
      var ref = refs[r.k], rv = refVal(ref, sk); if (!ref) return;
      h += '<br><i class="sw" style="background:' + r.color + '"></i>Média ' + r.label.toLowerCase() + ' <b>' + (fin(rv) ? NF[0].format(rv) : '—') + '</b>' +
        (fin(rv) && fin(v) ? ' <span class="m">(' + (v - rv >= 0 ? '+' : '−') + NF[0].format(Math.abs(v - rv)) + ')</span>' : '');
    });
    return h + '<br><span class="m">' + esc(sk.metrics.map(label).join(', ')) + '</span>';
  }


  // ---------- jogador como entidade: cabeçalho, histórico de score e carreira ----------
  function seasonScore(h) { return h[1]; }
  function levelScore(h) { return fin(h[9]) ? h[9] : null; }
  function renderPlayerHead(p, rows, pv) {
    pv = pv || p;
    var latest = rows[0], car = D.career[p.id] || [], hist = D.hist[p.id] || [];
    var tot = { apps: 0, mins: 0, gls: 0, ast: 0 }, seasons = {}, teams = {};
    car.forEach(function (r) { seasons[r[0]] = 1; teams[r[2]] = 1; tot.apps += r[3] || 0; tot.mins += r[4] || 0; tot.gls += r[5] || 0; tot.ast += r[6] || 0; });
    var scored = hist.filter(function (h) { return fin(seasonScore(h)); });
    var last = scored[scored.length - 1], prev = scored[scored.length - 2];
    var lc = compOf(latest);
    var born = latest.birth ? new Date(latest.birth + 'T12:00:00').toLocaleDateString('pt-BR') : null;
    var facts = [
      ['Equipe atual', esc(latest.team) + ' <small>' + esc(lc.name + ' ' + seasonLabel(lc, lc.season)) + '</small>'],
      ['Função', roleHtml(latest)],
      ['Temporadas', Object.keys(seasons).length], ['Equipes', Object.keys(teams).length],
      ['Jogos', NF[0].format(tot.apps)], ['Minutos', NF[0].format(tot.mins)], ['Gols', tot.gls], ['Assist.', tot.ast]
    ];
    // o placar do topo é o da temporada selecionada, na função escolhida no seletor (ou combinado)
    var roleOn = pv._view && pv._view !== 'all', sc = pv.scoreAdj, pc = compOf(p);
    var isMain = !pv._view || pv._view === p.group;
    // variação: nível na função principal contra o da temporada anterior
    var before = hist.filter(function (h) { return h[0] < p.season && fin(levelScore(h)); }).sort(function (a, b) { return a[0] - b[0]; });
    prev = before[before.length - 1];
    var delta = isMain && fin(sc) && prev ? sc - levelScore(prev) : null;
    var roleName = (ROLE[pv.group] || pv.group);
    $('pHead').innerHTML = (latest.photo ? '<img src="' + esc(latest.photo) + '" alt="" loading="lazy" onerror="this.remove()">' : '') +
      '<div><h2>' + esc(latest.name) + '</h2><p class="sub">' + (latest.nat ? esc(latest.nat) : '') +
      (fin(latest.age) ? ' · ' + latest.age + ' anos' : '') + (born ? ' (' + born + ')' : '') +
      (latest.height ? ' · ' + latest.height + ' cm' : '') + (latest.weight ? ' · ' + latest.weight + ' kg' : '') + '</p>' +
      '<div class="facts">' + facts.map(function (f) { return '<div><span>' + f[0] + '</span> <b>' + f[1] + '</b></div>'; }).join('') + '</div>' +
      '<p class="roles">Totais nas competições carregadas.</p></div>' +
      '<div class="scorebox"><div class="k" title="Nível: o quanto ele é bom na função, contra os da mesma função no mundo. Junta as três últimas temporadas (as recentes pesam mais), com o desconto da liga, da força dos adversários e da idade, e puxa para a média quando há poucos minutos">Nível mundo · ' + esc(seasonLabel(pc, p.season)) +
        (!roleOn && small(p) ? ' <span class="tag small" title="' + esc(fmt('mins', p.mins) + ' min. ' + relText(p.rel)) + '">amostra pequena</span>' : '') +
        '<br><span class="view">' + (pv._view === 'all' ? 'combinado (funções pelos minutos)' : 'como ' + esc(roleName.toLowerCase()) + (pv._matches ? ' · ' + pv._matches + ' jogos nela' : '')) + '</span></div>' +
      '<div class="big">' + (fin(sc) ? NF[0].format(sc) : '—') +
        (sig(sc) != null ? '<small class="bigsig" title="Desvios-padrão acima da média dos da mesma função nesta régua; separam o topo, onde os scores se juntam perto de 100">' + sigTxt(sc) + '</small>' : '') + '</div>' +
      '<div class="d">' + (fin(sc) ? (fin(pv.scoreCountry) ? 'País <b>' + NF[0].format(pv.scoreCountry) + '</b> · ' : '') + (fin(pv.score) ? 'Liga <b>' + NF[0].format(pv.score) + '</b>' : '') + '<br>' +
        (fin(seasonAdj(pv)) && pv.ss ? 'Só esta temporada: <b>' + NF[0].format(seasonAdj(pv)) + '</b>' + (isMain && p.lv ? ' · nível com ' + p.lv[1] + ' temporada' + (p.lv[1] > 1 ? 's' : '') + ' na função, ' + fmt('mins', p.lv[2]) + ' min' : '') : '') +
        (delta != null ? ' · ' + (Math.abs(delta) < 0.5 ? '= ' : '<span class="' + (delta > 0 ? 'up' : 'down') + '">' + (delta > 0 ? '▲ +' : '▼ ') + NF[0].format(delta) + '</span> ') + 'vs ' + prev[0] : '')
        : 'sem score: menos de ' + D.settings.scoreMinMinutes + ' min') + '</div></div>';
  }

  var HIST_SERIES = [
    { k: 'lvl', j: 9, cls: 'hist-lvl', color: 'var(--s3)', label: 'Nível (3 temporadas)' },
    { k: 'adj', j: 1, cls: 'hist-adj', color: 'var(--s1)', label: 'Temporada mundo' },
    { k: 'ctry', j: 7, cls: 'hist-ctry', color: 'var(--s2)', label: 'País' },
    { k: 'own', j: 2, cls: 'hist-own', color: 'var(--muted)', label: 'Liga' }
  ];
  function renderHistory(p, pv) {
    var el = $('pHist'), hist = (D.hist[p.id] || []).slice().sort(function (a, b) { return a[0] - b[0]; });
    if (!hist.length) { el.innerHTML = '<p class="hint">Sem temporadas carregadas.</p>'; $('pHistLegend').innerHTML = ''; return; }
    var y0 = hist[0][0], y1 = hist[hist.length - 1][0];
    if (y1 - y0 < 2) { y0 -= 1; y1 += 1; }
    var W = Math.max(320, el.clientWidth || 700), H = 230, m = { l: 36, r: 16, t: 26, b: 30 }, iw = W - m.l - m.r, ih = H - m.t - m.b;
    var sx = function (y) { return m.l + (y - y0) / (y1 - y0) * iw; }, sy = function (v) { return m.t + (1 - v / 100) * ih; };
    var s = '<svg viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="Score por temporada de ' + esc(p.name) + '">';
    [0, 25, 50, 75, 100].forEach(function (v) {
      s += '<line class="gl" x1="' + m.l + '" x2="' + (W - m.r) + '" y1="' + sy(v) + '" y2="' + sy(v) + '"' + (v === 50 ? ' stroke-dasharray="3 3"' : '') + '/><text x="' + (m.l - 6) + '" y="' + (sy(v) + 4) + '" text-anchor="end">' + v + '</text>';
    });
    for (var y = y0; y <= y1; y++) s += '<text x="' + sx(y) + '" y="' + (H - 8) + '" text-anchor="middle">' + y + '</text>';
    function path(j) {
      var d = '', on = false;
      hist.forEach(function (h) { if (fin(h[j])) { d += (on ? 'L' : 'M') + sx(h[0]).toFixed(1) + ' ' + sy(h[j]).toFixed(1); on = true; } else on = false; });
      return d;
    }
    // séries que o filtro deixa ver; a primeira visível (mundo > país > liga) ganha os rótulos
    var vis = HIST_SERIES.filter(function (sr) { return ui.hist[sr.k] !== false; });
    if (!vis.length) vis = HIST_SERIES.slice(0, 1);
    var main = vis[0];
    vis.slice().reverse().forEach(function (sr) { s += '<path class="' + sr.cls + '" d="' + path(sr.j) + '"/>'; });
    vis.slice().reverse().forEach(function (sr) {
      hist.forEach(function (h) {
        if (!fin(h[sr.j])) return;
        var x = sx(h[0]).toFixed(1), yv = sy(h[sr.j]).toFixed(1), big = sr === main;
        var thin = h[3] < D.settings.minMinutes;  // score de amostra pequena: ponto vazado
        s += '<circle class="vx' + (thin ? ' thin' : '') + '" cx="' + x + '" cy="' + yv + '" r="' + (big ? 5 : 3.5) + '" ' + (thin ? 'style="stroke:' + sr.color + '"' : 'fill="' + sr.color + '"') + '/>';
        if (big) s += '<text class="pt-lbl" x="' + x + '" y="' + (sy(h[sr.j]) - 10).toFixed(1) + '" text-anchor="middle">' + NF[0].format(h[sr.j]) + '</text>';
      });
    });
    hist.forEach(function (h, i) {
      var x = sx(h[0]), v = h[main.j];
      if (!fin(v)) s += '<circle class="gap" cx="' + x.toFixed(1) + '" cy="' + sy(0).toFixed(1) + '" r="4.5"/>';
      s += '<circle class="hit" data-h="' + i + '" cx="' + x.toFixed(1) + '" cy="' + (fin(v) ? sy(v) : sy(0)).toFixed(1) + '" r="13"/>';
    });
    if (pv && pv._view && pv._view !== 'all' && fin(pv.scoreAdj) && p.season >= y0 && p.season <= y1) {
      var rx = sx(p.season), ry = sy(pv.scoreAdj);   // o rótulo vai na legenda, para não brigar com os do gráfico
      s += '<rect class="vrole" x="' + (rx - 6).toFixed(1) + '" y="' + (ry - 6).toFixed(1) + '" width="12" height="12" transform="rotate(45 ' + rx.toFixed(1) + ' ' + ry.toFixed(1) + ')"/>';
    }
    el.innerHTML = s + '</svg>';
    el._hist = hist;
    $('pHistLegend').innerHTML = HIST_SERIES.map(function (sr) {
      var on = vis.indexOf(sr) >= 0;
      return '<button type="button" class="toggle" data-series="' + sr.k + '" aria-pressed="' + on + '" title="' + (on ? 'Esconder ' : 'Mostrar ') + sr.label + '">' +
        (sr.k === 'own' ? '<i class="line"></i>' : '<i style="background:' + sr.color + '"></i>') + sr.label + '</button>';
    }).join('') + (D.settings.scoreMinMinutes < D.settings.minMinutes ? '<span><i style="background:var(--panel);border:1.5px solid var(--s1)"></i>Amostra pequena (' + D.settings.scoreMinMinutes + '–' + (D.settings.minMinutes - 1) + ' min)</span>' : '') +
      '<span><i style="background:var(--panel);border:1.5px dashed var(--neutral)"></i>Sem score (&lt; ' + D.settings.scoreMinMinutes + ' min)</span>' +
      (pv && pv._view && pv._view !== 'all' && fin(pv.scoreAdj) ? '<span><i style="background:var(--panel);border:2px solid var(--accent);transform:rotate(45deg) scale(.8)"></i>' + p.season + ' só como ' + esc((ROLE[pv.group] || pv.group).toLowerCase()) + ': <b>' + NF[0].format(pv.scoreAdj) + '</b></span>' : '');
  }

  function renderCareer(p) {
    var car = (D.career[p.id] || []).slice().sort(function (a, b) { return b[0] - a[0] || a[1] - b[1] || b[4] - a[4]; });
    var rowsBy = {};
    D.players.forEach(function (r) { if (r.id === p.id) rowsBy[r.comp + '|' + r.season] = r; });
    var span = {};
    car.forEach(function (r) { var k = r[1] + '|' + r[0]; span[k] = (span[k] || 0) + 1; });
    var h = '<thead><tr><th class="l">Temporada</th><th class="l">Competição</th><th class="l">Equipe</th><th class="l">Função</th>' +
      '<th>Jogos</th><th>Min</th><th>Gols</th><th>Assist.</th><th>Nota</th>' +
      '<th title="Só contra a própria competição">Liga</th><th title="Contra todas as competições do país, com o nível de cada uma">País</th><th title="Contra todas as ligas carregadas, com o nível de cada uma">Mundo</th></tr></thead><tbody>';
    var seen = {}, lastSeason = null;
    car.forEach(function (r) {
      var gk = r[1] + '|' + r[0], pr = rowsBy[gk], c = D.competitions.filter(function (x) { return x.id === r[1] && x.season === r[0]; })[0];
      var rk = pr ? key(pr) : '', first = !seen[gk];
      h += '<tr' + (pr ? ' data-row="' + esc(rk) + '"' : '') + (rk === P.key ? ' class="on"' : '') + '>' +
        '<td class="l season">' + (r[0] !== lastSeason ? r[0] : '') + '</td>' +
        '<td class="l" title="' + esc(levelNote(c)) + '">' + (c ? esc(c.name) + (SPLIT[c.ext] ? ' <small>' + seasonLabel(c, r[0]) + '</small>' : '') + (c.strength !== 1 ? ' <small>nível ' + NF[2].format(c.strength) + '</small>' : '') : '—') + '</td>' +
        '<td class="l">' + esc(r[2]) + '</td>';
      if (first) {
        var n = span[gk];
        h += '<td class="l" rowspan="' + n + '">' + (pr ? esc(ROLE[pr.group] || pr.group) + (pr.groupSrc === 'stats' ? ' <span class="tag" title="Função estimada pelas estatísticas">est.</span>' : '') : '—') + '</td>';
      }
      h += '<td>' + (r[3] == null ? '—' : r[3]) + '</td><td>' + NF[0].format(r[4]) + '</td><td>' + (r[5] == null ? '—' : r[5]) + '</td><td>' + (r[6] == null ? '—' : r[6]) + '</td>' +
        '<td>' + (fin(r[7]) ? NF[2].format(r[7]) : '—') + '</td>';
      if (first) {
        var n2 = span[gk];
        var cell = function (v) {
          if (!pr || !fin(v)) return '<td class="sc" rowspan="' + n2 + '"><span class="dim">—</span></td>';
          return '<td class="sc' + (small(pr) ? ' thin' : '') + '" rowspan="' + n2 + '"' + (small(pr) ? ' title="Amostra pequena: ' + esc(relText(pr.rel)) + '"' : '') + '>' + NF[0].format(v) + (small(pr) ? '*' : '') + '</td>';
        };
        h += cell(pr && pr.score) + cell(pr && pr.scoreCountry) + cell(pr && pr.scoreAdj);
      }
      h += '</tr>';
      seen[gk] = 1; lastSeason = r[0];
    });
    $('pCareer').innerHTML = h + '</tbody>';
    $('pCareerNote').textContent = car.some(function (r) { var pr = rowsBy[r[1] + '|' + r[0]]; return pr && small(pr); })
      ? '* Amostra pequena (menos de ' + D.settings.minMinutes + ' min): o score sai, mas fica fora do ranking e pesa mais a média da função.' : '';
  }

  function renderProfile() {
    if (!pIndex) buildPlayerIndex();
    var rows = P.id != null ? profileRows(P.id) : [];
    $('pEmpty').hidden = !!rows.length;
    $('pBody').hidden = !rows.length;
    if (!rows.length) return;
    var p = rows.filter(function (r) { return key(r) === P.key; })[0] || rows[0];
    P.key = key(p);
    var c = compOf(p), skills = skillList(p);
    // a função escolhida no seletor do topo (ou o combinado) vale para a página toda
    var pv = roleViewPlayer(p), roleOn = pv._view && pv._view !== 'all';
    renderPlayerHead(p, rows, pv);
    renderHistory(p, pv);
    renderCareer(p);
    $('pSelTitle').innerHTML = 'Temporada selecionada: <b>' + esc(c.name + ' ' + seasonLabel(c, c.season)) + '</b> · ' + esc(p.team) + ' · ' +
      (roleOn ? 'só os jogos como <b>' + esc((ROLE[pv.group] || pv.group).toLowerCase()) + '</b> · ' + pv._matches + ' jogos · ' + fmt('mins', pv.mins) + ' min'
              : esc(ROLE[p.group] || p.group) + ' · ' + fmt('mins', p.mins) + ' min' + (pv._view === 'all' ? ' · combinado' : '')) + smallTag(p);

    renderRoleView(p);
    var gkeys = (D.weights[pv.group] || []).map(function (w) { return w[0]; });

    var eligible = p.mins >= D.settings.minMinutes;
    var keys = gkeys.filter(function (k) { return fin(pctAdj(pv, k)); });
    var cands = D.players.filter(function (q) { return q.id !== p.id && q.season === p.season && q.group === pv.group && q.mins >= D.settings.minMinutes; });
    var res = cands.map(function (q) {
      var n = 0, sum = 0;
      keys.forEach(function (k) { if (fin(pctAdj(q, k))) { n++; sum += Math.pow(pctAdj(q, k) - pctAdj(pv, k), 2); } });
      return { q: q, sim: n >= Math.max(3, keys.length * 0.6) ? 100 - Math.sqrt(sum / n) : null };
    }).filter(function (r) { return r.sim != null; }).sort(function (a, b) { return b.sim - a.sim; }).slice(0, 8);
    $('pSimilar').innerHTML = !eligible || !res.length ? '<p class="hint">Sem comparáveis (é preciso ter o mínimo de minutos).</p>' : '<div class="sim">' + res.map(function (r) {
      var q = r.q, qc = compOf(q);
      return '<a class="simlink" href="#perfil-' + q.id + '"><span class="head">' + avatar(q, 'sm') + '<b>' + esc(q.name) + '</b></span><small>' + esc(q.team) + ' · ' + esc(qc.name) + (fin(q.age) ? ' · ' + q.age + ' anos' : '') + ' · ' + fmt('mins', q.mins) + ' min</small>' +
        '<small>Semelhança <b style="color:var(--text)">' + NF[0].format(r.sim) + '</b> · score ' + fmt('score', q.score) + '</small><span class="bar"><i style="width:' + Math.max(0, r.sim).toFixed(0) + '%"></i></span></a>';
    }).join('') + '</div>';
    renderValue(valueView(pv));
    renderGames(pv);
    renderTransfers(p);
    renderPcmp(p);
    document.title = p.name + ' · Moneyball';
  }

  // ---------- perfil: comparar estatísticas entre temporadas do jogador ou com outros jogadores ----------
  // Valores por 90 (ou taxa) da competição e, no fundo da célula, o percentil no mundo (com o nível de cada
  // liga), que é a escala comparável entre ligas e temporadas diferentes.
  function pcmpColumns(p) {
    if ((ui.pcmp || 'seasons') === 'seasons') {
      var all = pcmpSeasons(p), hide = ui.pcmpHide || [];
      var on = all.filter(function (r) { return hide.indexOf(key(r)) < 0; });
      return on.length ? on : all;
    }
    var others = (ui.pcmpOthers || []).map(function (k) { return D.players.filter(function (r) { return key(r) === k; })[0]; }).filter(Boolean);
    return [p].concat(others.filter(function (q) { return q.id !== p.id; }));
  }
  function pcmpSeasons(p) {
    return profileRows(p.id).filter(function (r) { return r.mins > 0; }).sort(function (a, b) { return a.season - b.season || b.mins - a.mins; });
  }
  function narrow() { return window.matchMedia && window.matchMedia('(max-width: 640px)').matches; }
  function bestRow(p, id) {   // a temporada do outro jogador: a mesma do perfil, senão a com mais minutos da mais recente
    var rows = D.players.filter(function (r) { return r.id === id && r.mins > 0; });
    var same = rows.filter(function (r) { return r.season === p.season; }).sort(function (a, b) { return b.mins - a.mins; })[0];
    return same || rows.sort(function (a, b) { return b.season - a.season || b.mins - a.mins; })[0];
  }
  function renderPcmp(p) {
    var mode = ui.pcmp || 'seasons';
    Array.prototype.forEach.call(document.querySelectorAll('#pCmpMode button'), function (b) { b.setAttribute('aria-pressed', String(b.getAttribute('data-mode') === mode)); });
    $('pCmpPick').hidden = mode !== 'players';
    var cols = pcmpColumns(p);
    // temporadas: cada uma entra ou sai com um toque
    var seasons = pcmpSeasons(p);
    $('pCmpChips').hidden = mode !== 'seasons' || seasons.length < 2;
    $('pCmpChips').innerHTML = seasons.map(function (r) {
      var rc = compOf(r), on = cols.indexOf(r) >= 0;
      return '<button type="button" class="toggle chip" data-season="' + esc(key(r)) + '" aria-pressed="' + on + '">' + esc(seasonLabel(rc, r.season)) +
        ' <small>' + esc(rc.name.replace('Brasileirão ', '')) + (seasons.filter(function (o) { return o.season === r.season; }).length > 1 ? ' · ' + esc(r.team) : '') + '</small></button>';
    }).join('');
    var sm = narrow();
    var gkeys = (D.weights[p.group] || []).map(function (w) { return w[0]; });
    var keys = gkeys.concat(D.metrics.map(function (m) { return m.key; }).filter(function (k) { return gkeys.indexOf(k) < 0; }))
      .filter(function (k) { return cols.some(function (c) { return fin(val(c, k)); }); });
    var head = function (c, i) {
      var cc = compOf(c), me = c === p;
      var title = mode === 'seasons' ? seasonLabel(cc, c.season) : c.name;
      var sub = mode === 'seasons' ? cc.name + ' · ' + c.team : c.team + ' · ' + cc.name + ' ' + seasonLabel(cc, c.season);
      var ctrl = '';
      if (mode === 'players' && me) {   // a temporada do próprio jogador também pode ser trocada aqui
        var mine = pcmpSeasons(p).slice().reverse();
        if (mine.length > 1) ctrl = '<select data-base="1" aria-label="Temporada de ' + esc(c.name) + '">' + mine.map(function (r) {
          var rc = compOf(r); return '<option value="' + esc(key(r)) + '"' + (r === c ? ' selected' : '') + '>' + esc(seasonLabel(rc, r.season) + ' · ' + rc.name) + '</option>';
        }).join('') + '</select>';
      }
      if (mode === 'players' && !me) {
        var rows = D.players.filter(function (r) { return r.id === c.id && r.mins > 0; }).sort(function (a, b) { return b.season - a.season || b.mins - a.mins; });
        ctrl = '<select data-swap="' + i + '" aria-label="Temporada de ' + esc(c.name) + '">' + rows.map(function (r) {
          var rc = compOf(r); return '<option value="' + esc(key(r)) + '"' + (r === c ? ' selected' : '') + '>' + esc(seasonLabel(rc, r.season) + ' · ' + rc.name) + '</option>';
        }).join('') + '</select><button type="button" class="x" data-drop="' + i + '" aria-label="Tirar ' + esc(c.name) + '">✕</button>';
      }
      if (sm) sub = mode === 'seasons' ? cc.name.replace('Brasileirão ', '') : c.team;   // no celular, o cabeçalho fica curto
      return '<th class="' + (me ? 'me' : '') + '" title="' + esc(c.name + ' · ' + c.team + ' · ' + cc.name + ' ' + seasonLabel(cc, c.season)) + '"><div class="ch">' + (mode === 'players' && !sm ? avatar(c, 'xs') : '') + '<b>' + esc(title) + '</b></div><small>' + esc(sub) + '</small><small>' + fmt('mins', c.mins) + ' min' + (sm ? '' : ' · ' + esc(ROLE[c.group] || c.group)) + '</small>' + ctrl + '</th>';
    };
    var best = function (k) {
      var vs = cols.map(function (c) { return val(c, k); }).filter(fin); if (vs.length < 2) return null;
      return (MET[k] && MET[k].dir < 0) ? Math.min.apply(null, vs) : Math.max.apply(null, vs);
    };
    var scoreRow = function (k, l) {
      return '<tr class="sc-row"><td class="l"><b>' + l + '</b></td>' + cols.map(function (c) { return '<td><b>' + (fin(c[k]) ? NF[0].format(c[k]) + (small(c) ? '*' : '') : '—') + '</b></td>'; }).join('') + '</tr>';
    };
    var h = '<thead><tr><th class="l">' + (sm ? '' : 'Métrica') + '</th>' + cols.map(head).join('') + '</tr></thead><tbody>' +
      scoreRow('scoreAdj', 'Score mundo') + scoreRow('scoreCountry', 'Score país') + scoreRow('score', 'Score liga') +
      keys.map(function (k) {
        var b = best(k);
        var down = MET[k] && MET[k].dir < 0, prof = gkeys.indexOf(k) >= 0;
        return '<tr><td class="l" title="' + esc(label(k) + (down ? ' (menos é melhor)' : '') + (prof ? ' · métrica do perfil' : '')) + '">' +
          (sm ? esc(short(k)) + (prof ? ' <i class="pf" aria-label="perfil">●</i>' : '') + (down ? ' <small>↓</small>' : '')
              : esc(label(k)) + (prof ? ' <span class="tag">perfil</span>' : '') + (down ? ' <small>(menos é melhor)</small>' : '')) + '</td>' +
          cols.map(function (c) {
            var v = val(c, k), pa = pctAdj(c, k);
            return '<td style="' + pctBg(pa) + '" title="' + esc(c.name + ' · ' + label(k)) + (fin(pa) ? ': percentil ' + NF[0].format(pa) + ' no mundo' : '') + '">' +
              (fin(v) ? (v === b ? '<b>' + fmt(k, v) + '</b>' : fmt(k, v)) : '<span class="dim">—</span>') + (fin(pa) ? ' <small>p' + NF[0].format(pa) + '</small>' : '') + '</td>';
          }).join('') + '</tr>';
      }).join('') + '</tbody>';
    $('pCmp').innerHTML = cols.length < 2 && mode === 'seasons' ? '<tbody><tr><td class="hint">O jogador só tem uma temporada carregada.</td></tr></tbody>' : h;
    $('pCmpNote').innerHTML = (mode === 'players' && cols.length < 2 ? 'Busque até 3 jogadores para comparar com ' + esc(p.name) + '. ' : '') +
      'Valor por 90 minutos (ou a taxa) na competição; em negrito, o melhor da linha. O fundo e o "p" são o percentil no mundo, entre os da mesma função de cada um na temporada, com o nível de cada liga: é a escala que dá para comparar entre ligas e anos.' +
      (cols.some(function (c) { return c.group !== p.group; }) ? ' Há colunas de funções diferentes: cada percentil é dentro da função do próprio jogador.' : '') +
      (cols.some(small) ? ' * = amostra pequena.' : '');
  }

  // ---------- times: o elenco de um time na competição ----------
  // Quem entrou em campo pelo time vem da carreira (uma linha por temporada × competição × time), então quem
  // trocou de time no meio do ano aparece nos dois, cada um com os minutos que jogou ali. O score é o da
  // competição inteira, porque é calculado por jogador e competição, não por time.

  var VIEW = 'rank', TEAMIDX = null;
  function teamIndex() {
    if (TEAMIDX) return TEAMIDX;
    TEAMIDX = {};
    Object.keys(D.career || {}).forEach(function (pid) {
      D.career[pid].forEach(function (r) {   // [temporada, competição, time, jogos, minutos, gols, assist., nota]
        var k = r[1] + '|' + r[0];
        (TEAMIDX[k] = TEAMIDX[k] || []).push({ id: +pid, team: r[2], apps: r[3], mins: r[4], gls: r[5], ast: r[6], rating: r[7] });
      });
    });
    return TEAMIDX;
  }
  function teamsOf(comp) {
    var mins = {};
    (teamIndex()[comp] || []).forEach(function (r) { mins[r.team] = (mins[r.team] || 0) + (r.mins || 0); });
    return Object.keys(mins).sort(function (a, b) { return a.localeCompare(b, 'pt-BR'); });
  }
  // score médio do elenco, ponderado pelos minutos que cada um jogou pelo time
  function teamAvg(rows, k) {
    var s = 0, w = 0;
    rows.forEach(function (r) { var v = r.p && r.p[k]; if (fin(v) && r.p.mins >= D.settings.minMinutes) { s += v * r.mins; w += r.mins; } });
    return w ? s / w : null;
  }

  function teamSlice() {
    var all = teamIndex()[ui.comp] || [], teams = teamsOf(ui.comp);
    if (teams.indexOf(ui.team) < 0) ui.team = teams[0] || '';
    var rows = all.filter(function (r) { return r.team === ui.team && r.mins > 0; }).map(function (r) {
      var p = C.byKey[ui.comp + '|' + r.id];
      var others = all.filter(function (o) { return o.id === r.id && o.team !== r.team && o.mins > 0; }).map(function (o) { return o.team; });
      return Object.assign({}, r, { p: p, others: others });
    }).filter(function (r) { return r.p; });
    // posição do elenco na competição pelo score médio de cada escala
    var byTeam = {};
    all.forEach(function (r) { var p = C.byKey[ui.comp + '|' + r.id]; if (p && r.mins > 0) (byTeam[r.team] = byTeam[r.team] || []).push(Object.assign({}, r, { p: p })); });
    var place = {};
    ['score', 'scoreCountry', 'scoreAdj'].forEach(function (k) {
      var avgs = Object.keys(byTeam).map(function (t) { return [t, teamAvg(byTeam[t], k)]; }).filter(function (x) { return fin(x[1]); })
        .sort(function (a, b) { return b[1] - a[1]; });
      place[k] = { pos: avgs.map(function (x) { return x[0]; }).indexOf(ui.team) + 1, of: avgs.length, avg: teamAvg(rows, k) };
    });
    var q = ui.search.trim().toLowerCase(), ageMax = +ui.ageMax || 0, g = ui.teamGroup || '';
    var shown = rows.filter(function (r) {
      if (g && r.p.group !== g) return false;
      if (r.mins < (ui.teamMin || 0)) return false;
      if (ageMax && fin(r.p.age) && r.p.age > ageMax) return false;
      if (q && (r.p.name + ' ' + (r.p.nat || '')).toLowerCase().indexOf(q) < 0) return false;
      return true;
    });
    return { teams: teams, rows: rows, shown: shown, place: place };
  }

  // xG do time (API-Football) e estilo (PitchAPI): posse, field tilt (fatia das ações no último terço), PPDA
  function teamStyleKpis(comp) {
    var ts = D.teamStyle && D.teamStyle[comp.id + '|' + comp.season + '|' + ui.team];
    if (!ts) return '';
    var f1 = function (v) { return fin(v) ? NF[1].format(v) : '—'; }, f2 = function (v) { return fin(v) ? NF[2].format(v) : '—'; };
    var h = '';
    if (ts[0]) h += kpi('xG por jogo', f2(ts[1]) + ' <small>×</small> ' + f2(ts[2]), 'pró × contra · saldo ' + (ts[1] - ts[2] >= 0 ? '+' : '') + f2(ts[1] - ts[2]) + ' · ' + ts[0] + ' jogos');
    if (ts[3]) h += kpi('Estilo', 'Posse ' + f1(ts[4]) + '%', 'field tilt ' + f1(ts[5]) + '% · PPDA ' + f1(ts[6]) + ' · recuperações altas ' + f1(ts[7]) + '/jogo · ' + ts[3] + ' jogos (PitchAPI)');
    return h;
  }

  function renderTeam() {
    if (VIEW !== 'team') return;
    var T = teamSlice(), comp = curComp();
    if (!T.teams.length) { $('tKpis').innerHTML = ''; $('tBody').innerHTML = '<p class="hint">Sem escalações carregadas para esta competição.</p>'; return; }
    var mins = T.rows.reduce(function (s, r) { return s + r.mins; }, 0);
    var ageW = 0, ageS = 0; T.rows.forEach(function (r) { if (fin(r.p.age)) { ageS += r.p.age * r.mins; ageW += r.mins; } });
    var pl = function (k, l) {
      var x = T.place[k];
      return kpi('Score ' + l, fin(x.avg) ? NF[0].format(x.avg) : '—', x.pos ? x.pos + 'º de ' + x.of + ' elencos' : 'sem score');
    };
    $('tKpis').innerHTML = kpi('Elenco', T.rows.length, 'jogadores usados · ' + fmt('mins', mins) + ' min') +
      pl('score', 'liga') + pl('scoreCountry', 'país') + pl('scoreAdj', 'mundo') +
      kpi('Idade média', ageW ? NF[1].format(ageS / ageW) : '—', 'ponderada pelos minutos') + teamStyleKpis(comp);
    $('tTitle').textContent = ui.team + ' · ' + comp.name + ' ' + seasonLabel(comp, comp.season);
    Array.prototype.forEach.call(document.querySelectorAll('#tMode button'), function (b) { b.setAttribute('aria-pressed', String(b.getAttribute('data-mode') === (ui.teamMode || 'skills'))); });

    var groups = {};
    T.shown.forEach(function (r) { (groups[r.p.group] = groups[r.p.group] || []).push(r); });
    var sortK = ui.teamSort || 'mins', dir = ui.teamDir || -1;
    var get = function (r, k) {
      if (k === 'name') return r.p.name.toLowerCase();
      if (k === 'age') return r.p.age;
      if (k === 'apps' || k === 'mins' || k === 'gls' || k === 'ast') return r[k];
      if (k.indexOf('sk:') === 0) { var x = r.p.sk[k.slice(3)]; return x && fin(x[1]) ? x[1] : null; }
      if (k.indexOf('m:') === 0) { var mv = val(r.p, k.slice(2)); return fin(mv) ? mv * ((MET[k.slice(2)] && MET[k.slice(2)].dir < 0) ? -1 : 1) : null; }
      return r.p[k];
    };
    var th = function (k, l, title, cls) {
      return '<th data-tsort="' + k + '"' + (cls ? ' class="' + cls + '"' : '') + (title ? ' title="' + esc(title) + '"' : '') + '>' + esc(l) + (sortK === k ? (dir > 0 ? ' ▴' : ' ▾') : '') + '</th>';
    };
    var html = Object.keys(groups).sort(byOrder).map(function (g) {
      var rows = groups[g].slice().sort(function (a, b) {
        var va = get(a, sortK), vb = get(b, sortK);
        if (va == null && vb == null) return b.mins - a.mins;
        if (va == null) return 1; if (vb == null) return -1;
        return (va < vb ? -1 : va > vb ? 1 : 0) * dir || b.mins - a.mins;
      });
      var sks = skillList({ group: g });
      var p90 = (ui.teamMode || 'skills') === 'p90';
      var mks = isGK(g) ? ['saves90', 'conceded90', 'save_pct', 'passes90', 'cards90']
        : ['goals90', 'assists90', 'shots90', 'key_passes90', 'passes90', 'dribbles90', 'tackles90', 'interceptions90', 'duels_won90', 'fouls_drawn90', 'fouls_committed90'];
      var h = '<h3 class="t-group">' + esc(GROUPS[g] || g) + ' <small>' + rows.length + '</small></h3><div class="table-wrap"><table class="rank team">' +
        '<thead><tr>' + th('name', 'Jogador', '', 'l') + th('age', 'Idade') + th('apps', 'Jogos', 'Jogos por este time na competição') +
        th('mins', 'Min', 'Minutos por este time na competição') + th('gls', 'G', 'Gols por este time') + th('ast', 'A', 'Assistências por este time') +
        th('score', 'Liga', 'Score liga: contra os da mesma função nesta competição') + th('scoreCountry', 'País', 'Score país') + th('scoreAdj', 'Mundo', 'Score mundo') +
        (p90 ? mks.map(function (k) { return th('m:' + k, short(k), label(k) + ' na competição' + (MET[k] && MET[k].dir < 0 ? ' (menos é melhor)' : '') + '. Cor: percentil na liga, entre os da mesma função', 'sk'); }).join('')
             : sks.map(function (s) { return th('sk:' + s.key, s.label, s.label + ': percentil no mundo, com o nível de cada liga (' + s.metrics.map(label).join(', ') + ')', 'sk'); }).join('')) +
        '</tr></thead><tbody>';
      rows.forEach(function (r) {
        var p = r.p, sc = function (k) {
          return '<td class="sc' + (small(p) ? ' thin' : '') + '"' + (small(p) ? ' title="Amostra pequena: ' + esc(relText(p.rel)) + '"' : '') + '>' +
            (fin(p[k]) ? NF[0].format(p[k]) + (small(p) ? '*' : '') : '<span class="dim">—</span>') + '</td>';
        };
        h += '<tr><td class="l"><div class="who">' + avatar(p) + '<div><a class="pn" href="#perfil-' + p.id + '">' + esc(p.name) + '</a>' + smallTag(p) +
          (r.others.length ? ' <span class="tag" title="Também jogou por ' + esc(r.others.join(', ')) + ' nesta competição. O score é o da competição inteira.">+' + esc(r.others.join(', ')) + '</span>' : '') +
          '<span class="pc">' + esc(p.nat || '') + (p.mins !== r.mins ? ' · ' + fmt('mins', p.mins) + ' min na competição' : '') + '</span></div></div></td>' +
          '<td>' + (fin(p.age) ? p.age : '—') + '</td><td>' + (r.apps || 0) + '</td><td>' + fmt('mins', r.mins) + '</td><td>' + (r.gls || 0) + '</td><td>' + (r.ast || 0) + '</td>' +
          sc('score') + sc('scoreCountry') + sc('scoreAdj') +
          (p90 ? mks.map(function (k) {
            var v = val(p, k), pc = pct(p, k);
            return '<td style="' + pctBg(pc) + '" title="' + esc(label(k)) + (fin(pc) ? ': percentil ' + NF[0].format(pc) + ' na liga' : '') + (p.mins !== r.mins ? ' (na competição inteira, todos os times)' : '') + '">' +
              (fin(v) ? fmt(k, v) : '<span class="dim">—</span>') + '</td>';
          }).join('') : sks.map(function (s) {
            var x = p.sk[s.key], v = x && fin(x[1]) ? x[1] : null;
            return '<td style="' + pctBg(v) + '" title="' + esc(s.label) + (fin(v) ? ': ' + NF[0].format(v) + ' no mundo' + (fin(x[0]) ? ', ' + NF[0].format(x[0]) + ' na liga' : '') : ': sem cálculo (menos de ' + D.settings.scoreMinMinutes + ' min)') + '">' +
              (fin(v) ? NF[0].format(v) : '<span class="dim">—</span>') + '</td>';
          }).join('')) + '</tr>';
      });
      return h + '</tbody></table></div>';
    }).join('');
    $('tBody').innerHTML = html || '<p class="hint">Nenhum jogador com esses filtros.</p>';
  }

  // ---------- rotas: #ranking, #times, #perfil, #perfil-<id> ----------

  function route() {
    var h = location.hash.replace('#', ''), m = h.match(/^perfil(?:-(\d+))?$/);
    var prof = !!m, team = !prof && /^times/.test(h);
    VIEW = prof ? 'profile' : team ? 'team' : 'rank';
    $('viewProfile').hidden = !prof;
    $('viewRank').hidden = VIEW !== 'rank';
    $('viewTeam').hidden = !team;
    $('filters').hidden = prof;
    $('navProfile').setAttribute('aria-current', prof ? 'page' : 'false');
    $('navTeam').setAttribute('aria-current', team ? 'page' : 'false');
    $('navRank').setAttribute('aria-current', VIEW === 'rank' ? 'page' : 'false');
    untip();
    if (!prof) renderControls();
    if (prof) {
      if (m[1]) { var id = +m[1]; if (P.id !== id) { P.id = id; P.key = null; } }
      else if (P.id == null && ui.sel[0] && C.byKey[ui.sel[0]]) { P.id = C.byKey[ui.sel[0]].id; }
      renderProfile();
      var cur = pIndex.filter(function (x) { return x.id === P.id; })[0];
      $('pSearch').value = cur ? cur.label : '';
      window.scrollTo(0, 0);
    } else if (team) {
      renderTeam();
      document.title = ui.team + ' · Times · Moneyball';
    } else {
      document.title = 'Moneyball · análise de jogadores';
      renderScatter();
    }
  }

  function bindProfile() {
    window.addEventListener('hashchange', route);
    var ps = $('pSearch'), box = $('pResults');
    function go(id) { showResults([]); location.hash = 'perfil-' + id; ps.blur(); }
    ps.addEventListener('input', function () { showResults(searchPlayers(ps.value)); });
    ps.addEventListener('focus', function () { if (ps.value) { ps.select(); } });
    ps.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { var r = searchPlayers(ps.value); if (r.length) { e.preventDefault(); go(r[0].id); } }
      if (e.key === 'Escape') showResults([]);
    });
    ps.addEventListener('blur', function () { setTimeout(function () { showResults([]); }, 150); });
    box.addEventListener('mousedown', function (e) { e.preventDefault(); });  // não perde o foco antes do clique
    box.addEventListener('click', function (e) { var b = e.target.closest('[data-pid]'); if (b) go(+b.getAttribute('data-pid')); });
    $('pCareer').addEventListener('click', function (e) { var b = e.target.closest('[data-row]'); if (b) { P.key = b.getAttribute('data-row'); renderProfile(); } });
    var curP = function () { return D.players.filter(function (r) { return key(r) === P.key; })[0]; };
    $('pCmpMode').addEventListener('click', function (e) {
      var b = e.target.closest('[data-mode]'); if (!b) return;
      ui.pcmp = b.getAttribute('data-mode'); save(); var p = curP(); if (p) renderPcmp(p);
    });
    $('pCmpChips').addEventListener('click', function (e) {
      var b = e.target.closest('[data-season]'), p = curP(); if (!b || !p) return;
      var k = b.getAttribute('data-season'), hide = (ui.pcmpHide || []).slice(), i = hide.indexOf(k);
      if (i >= 0) hide.splice(i, 1);
      else if (pcmpColumns(p).length > 1) hide.push(k);   // sempre fica pelo menos uma
      ui.pcmpHide = hide; save(); renderPcmp(p);
    });
    var cs = $('pCmpSearch'), cr = $('pCmpResults');
    var cmpList = function (list) {
      cr.hidden = !list.length;
      cr.innerHTML = list.map(function (x) {
        return '<button type="button" role="option" data-pid="' + x.id + '">' + (x.photo ? '<img src="' + esc(x.photo) + '" alt="" loading="lazy" onerror="this.remove()">' : '<span class="ph"></span>') +
          '<span><b>' + esc(x.label) + '</b><small>' + esc(x.sub) + '</small></span></button>';
      }).join('');
    };
    cs.addEventListener('input', function () { cmpList(searchPlayers(cs.value).filter(function (x) { return x.id !== P.id; })); });
    cs.addEventListener('blur', function () { setTimeout(function () { cmpList([]); }, 150); });
    cr.addEventListener('mousedown', function (e) { e.preventDefault(); });
    cr.addEventListener('click', function (e) {
      var b = e.target.closest('[data-pid]'), p = curP(); if (!b || !p) return;
      var r = bestRow(p, +b.getAttribute('data-pid')); if (!r) return;
      var list = (ui.pcmpOthers || []).filter(function (k) { return k.split('|')[2] !== String(r.id); });
      ui.pcmpOthers = list.concat([key(r)]).slice(-3);
      cs.value = ''; cmpList([]); save(); renderPcmp(p);
    });
    $('pCmp').addEventListener('change', function (e) {
      var bs = e.target.closest('select[data-base]');
      if (bs) { P.key = bs.value; renderProfile(); return; }
      var s = e.target.closest('select[data-swap]'), p = curP(); if (!s || !p) return;
      var id = s.value.split('|')[2];
      ui.pcmpOthers = (ui.pcmpOthers || []).map(function (k) { return k.split('|')[2] === id ? s.value : k; });
      save(); renderPcmp(p);
    });
    $('pCmp').addEventListener('click', function (e) {
      var b = e.target.closest('[data-drop]'), p = curP(); if (!b || !p) return;
      var c = pcmpColumns(p)[+b.getAttribute('data-drop')];
      ui.pcmpOthers = (ui.pcmpOthers || []).filter(function (k) { return k !== key(c); });
      save(); renderPcmp(p);
    });
    $('pHistLegend').addEventListener('click', function (e) {
      var b = e.target.closest('[data-series]'); if (!b) return;
      var k = b.getAttribute('data-series'), next = Object.assign({}, ui.hist);
      next[k] = !(next[k] !== false);
      if (!HIST_SERIES.some(function (sr) { return next[sr.k] !== false; })) return;
      ui.hist = next; save();
      var p = D.players.filter(function (r) { return key(r) === P.key; })[0];
      if (p) renderHistory(p);
    });
    var hs = $('pHist');
    hs.addEventListener('mousemove', function (e) {
      var t = e.target.closest('.hit'); if (!t || !hs._hist) return untip();
      var h = hs._hist[+t.getAttribute('data-h')], c = D.competitions.filter(function (x) { return x.id === h[5] && x.season === h[0]; })[0];
      tip('<b>' + h[0] + '</b> · ' + esc(h[6] || '') + (c ? ' <span class="m">' + esc(c.name) + '</span>' : '') + '<br>' + esc(ROLE[h[4]] || h[4]) + ' · ' + NF[0].format(h[3]) + ' min' +
        '<br>Mundo <b>' + (fin(h[1]) ? NF[0].format(h[1]) : '—') + '</b> · País <b>' + (fin(h[7]) ? NF[0].format(h[7]) : '—') + '</b> · Liga ' + (fin(h[2]) ? NF[0].format(h[2]) : '—') +
        (!fin(h[1]) ? '<br><span class="m">Menos de ' + D.settings.scoreMinMinutes + ' min: sem score</span>' :
         h[3] < D.settings.minMinutes ? '<br><span class="m">Amostra pequena: ' + esc(relText(h[8])) + '</span>' : ''), e);
    });
    hs.addEventListener('mouseleave', untip);
    var vc = $('pValue');
    vc.addEventListener('mousemove', function (e) {
      var t = e.target.closest('.hit'), ch = $('pValueChart');
      if (!t || !ch || !ch._pts || t.getAttribute('data-v') == null) return untip();
      tip(valueTip(ch._pts[+t.getAttribute('data-v')]), e);
    });
    vc.addEventListener('mouseleave', untip);
    var gm = $('pGames');
    gm.addEventListener('mousemove', function (e) {
      var t = e.target.closest('.hit'), ch = $('pGamesChart');
      if (!t || !ch || !ch._rows) return untip();
      tip(gameTip(ch._rows[+t.getAttribute('data-g')]), e);
    });
    gm.addEventListener('mouseleave', untip);
    $('pRoleView').addEventListener('click', function (e) {
      var b = e.target.closest('[data-rv]'), el = $('pRoleView'); if (!b || !el._p) return;
      ui.roleView = b.getAttribute('data-rv');
      renderProfile();
    });
    $('pLegend').addEventListener('click', function (e) {
      var b = e.target.closest('[data-ref]'); if (!b) return;
      var k = b.getAttribute('data-ref'), next = Object.assign({}, ui.skRef);
      next[k] = !(next[k] !== false);
      ui.skRef = next; save(); renderProfile();
    });
    var rd = $('pRadar');
    rd.addEventListener('mousemove', function (e) {
      var h = e.target.closest('.hit'); if (!h || !rd._p) return untip();
      var sk = D.skills.filter(function (x) { return x.key === h.getAttribute('data-sk'); })[0];
      tip(skillTip(rd._p, sk, rd._refs), e);
    });
    var bars = $('pBars');
    bars.addEventListener('mousemove', function (e) {
      var h = e.target.closest('[data-sk]'); if (!h || !bars._p) return untip();
      var sk = D.skills.filter(function (x) { return x.key === h.getAttribute('data-sk'); })[0];
      tip(skillTip(bars._p, sk, bars._refs), e);
    });
    bars.addEventListener('mouseleave', untip);
    rd.addEventListener('mouseleave', untip);
  }

  // o export manda métricas e skills como listas na ordem de D.metrics/D.skills, sem campos vazios
  // (moneyball.export.pack); aqui voltam ao formato por nome que o resto da página usa
  function unpack(data) {
    if (!data.packed) return data;
    var mk = data.metrics.map(function (m) { return m.key; }), sk = data.skills.map(function (k) { return k.key; });
    data.players.forEach(function (p) {
      var m = {}, s = {};
      (p.m || []).forEach(function (v, i) { if (v) m[mk[i]] = v; });
      (p.sk || []).forEach(function (v, i) { if (v) s[sk[i]] = v; });
      p.m = m; p.sk = s;
      (p.rs || []).forEach(function (b) {
        if (!Array.isArray(b[6])) return;
        var bm = {}; b[6].forEach(function (v, i) { if (v) bm[mk[i]] = v; }); b[6] = bm;
      });
      if (p.ph != null) { p.photo = data.photoBase ? data.photoBase + p.ph + '.webp' : 'https://media.api-sports.io/football/players/' + p.ph + '.png'; delete p.ph; }
    });
    // valor de mercado em euro, como a Transfermarkt publica
    data.players.forEach(function (p) {
      if (!p.val) return;
      // temporada em andamento com valor oficial antigo: usa a estimativa de hoje (val[5])
      var cur = fin(p.val[5]) ? p.val[5] : p.val[0];
      p.valEst = fin(p.val[5]);
      p.value = fin(cur) ? cur : null;
      p.valueCur = 'EUR';
      p.vfm = p.vp ? p.vp[0] : null;
    });
    return data;
  }



  // ---------- perfil: leitura da temporada (o que formou o score, pontos fortes e fracos) ----------
  // Tudo calculado aqui com os números da temporada: contribuição de cada métrica do perfil = peso da métrica ×
  // (percentil no mundo − 50); a soma, mais 50, é o score mundo (salvo métricas sem dado).
  function ordinal(n) { return n + 'º'; }

  // ---------- score pela função de cada jogo: a mesma seção (leitura, skills, métricas) por função ou combinada ----------
  // blocos vindos do arquivo m/<id>.json: [função, minutos, jogos, mundo, liga, país, {métrica: [v, liga, mundo, país]}, {skill: [liga, mundo, país]}]
  function roleBlocks(p) {
    if (!D.settings.roleBlend) return null;
    var g = GAMES[p.id];
    if (!g || g === 'loading' || !g.r) return null;
    var e = g.r.filter(function (x) { return x.c === p.comp && x.s === p.season; })[0];
    return e && e.b.length > 1 ? e.b : null;
  }
  // função mostrada: a escolhida no seletor; sem escolha (ou uma que ele não fez), a principal
  function curRoleView(p, bl) {
    var v = ui.roleView;
    if (v === 'all' || bl.some(function (x) { return x[0] === v; })) return v;
    return bl.some(function (x) { return x[0] === p.group; }) ? p.group : bl[0][0];
  }
  function roleViewPlayer(p) {
    var bl = roleBlocks(p);
    if (!bl) return p;
    var v = curRoleView(p, bl), b = bl.filter(function (x) { return x[0] === v; })[0];
    var q = Object.assign({}, p, { _orig: p, _blocks: bl, _view: b ? v : 'all' });
    if (b) {
      var rl = roleLevel(p, b);
      q.group = b[0]; q.mins = b[1]; q._matches = b[2]; q.scoreAdj = rl.scoreAdj; q.score = rl.score; q.scoreCountry = rl.scoreCountry;
      q.ss = [b[4], b[5], b[3]];
      q.m = b[6]; q.sk = b[7]; q._refs = skillRefs(q);
      return q;
    }
    var avg = function (get) {
      var sum = 0, w = 0;
      bl.forEach(function (x) { var y = get(x); if (fin(y)) { sum += y * x[1]; w += x[1]; } });
      return w ? sum / w : null;
    };
    if (p.rl) {   // nível combinado: média dos níveis de cada função (em σ), pesada pelos minutos nela
      ['scoreAdj', 'score', 'scoreCountry'].forEach(function (k, i) {
        var sum = 0, w = 0;
        bl.forEach(function (x) { var r = p.rl[x[0]]; var z = r && sig(r[i]); if (fin(z)) { sum += z * x[1]; w += x[1]; } });
        if (w) q[k] = fromSig(sum / w);
      });
    }
    q.m = {};
    Object.keys(p.m).concat(Object.keys(bl[0][6])).forEach(function (k) {
      if (q.m[k]) return;
      var own = p.m[k] || [];
      var pick = function (i) { var y = avg(function (x) { return x[6][k] && x[6][k][i]; }); return fin(y) ? y : own[i]; };
      q.m[k] = [fin(own[0]) ? own[0] : (bl[0][6][k] || [])[0], pick(1), pick(2), pick(3)];
    });
    q.sk = {};
    Object.keys(p.sk).concat(Object.keys(bl[0][7])).forEach(function (k) {
      if (q.sk[k]) return;
      var own = p.sk[k] || [];
      q.sk[k] = [0, 1, 2].map(function (i) { var y = avg(function (x) { return x[7][k] && x[7][k][i]; }); return fin(y) ? y : own[i]; });
    });
    // médias de referência: as de cada função, pesadas pelos minutos dele em cada uma
    var refs = {}, parts = bl.map(function (x) { return { w: x[1], r: skillRefs(Object.assign({}, p, { group: x[0] })) }; });
    ['l', 'c', 'w'].forEach(function (rk) {
      var have = parts.filter(function (x) { return x.r[rk]; });
      if (!have.length) return;
      var vals = D.skills.map(function (sk, i) {
        var sum = 0, w = 0;
        have.forEach(function (x) { var y = x.r[rk].v[i]; if (fin(y)) { sum += y * x.w; w += x.w; } });
        return w ? sum / w : null;
      });
      refs[rk] = { v: vals, n: have.reduce(function (a, x) { return a + x.r[rk].n; }, 0), same: have.every(function (x) { return x.r[rk].same; }) };
    });
    q._refs = refs;
    return q;
  }
  function renderRoleSelector(p) {
    var bl = roleBlocks(p), el = $('pRoleView');
    el.hidden = !bl;
    if (!bl) return;
    var cur = curRoleView(p, bl);
    el._p = p;
    var pc = compOf(p);
    var order = bl.slice().sort(function (a, b) { return (b[0] === p.group) - (a[0] === p.group) || b[1] - a[1]; });
    el.innerHTML = '<span class="lbl">Ver <b>' + esc(seasonLabel(pc, p.season)) + '</b> como</span>' + order.map(function (x) { return [x[0], ROLE[x[0]] || x[0], x[1], x[2]]; })
      .concat([['all', 'Combinado', bl.reduce(function (a, x) { return a + x[1]; }, 0)]])
      .map(function (o) {
        return '<button type="button" data-rv="' + o[0] + '" aria-pressed="' + (cur === o[0]) + '" title="' + (o[0] === 'all' ? 'Cada função contra os jogadores dela, pesada pelos minutos' : (o[3] + ' jogo' + (o[3] > 1 ? 's' : '') + ' nessa função')) + '">' +
          esc(o[1]) + ' <small>' + fmt('mins', o[2]) + ' min</small></button>';
      }).join('');
  }
  function renderRoleView(p0) {
    renderRoleSelector(p0);
    var p = roleViewPlayer(p0), c = compOf(p0), skills = skillList(p0);
    var refs = p._refs || skillRefs(p), hasSk = skills.some(function (k) { return fin(playerSk(p, k)); });
    var gname = p._view === 'all' ? 'jogadores de cada função que ele fez' : (GROUPS[p.group] || p.group).toLowerCase();
    $('pRadar').innerHTML = hasSk ? profileRadar(p, skills, refs) : '<p class="hint">Com ' + fmt('mins', p.mins) + ' min o jogador fica abaixo de ' + D.settings.scoreMinMinutes + ' min, e as skills não são calculadas.</p>';
    $('pRadar')._p = p; $('pRadar')._refs = refs;
    $('pLegend').innerHTML = !hasSk ? '' : '<span><i style="background:var(--s1)"></i>' + esc(p.name) + '</span>' +
      SK_REFS.map(function (r) {
        var ref = refs[r.k]; if (!ref) return '';
        var on = refOn(r), same = r.k === 'c' && ref.same;
        return '<button type="button" class="toggle" data-ref="' + r.k + '" aria-pressed="' + on + '" title="' + (on ? 'Esconder' : 'Mostrar') + ' a média ' + (r.k === 'w' ? 'do mundo' : r.k === 'c' ? 'do país' : 'da liga') + ' (' + ref.n + ' jogadores)">' +
          '<i class="ln" style="border-top-color:' + r.color + (r.dash ? ';border-top-style:dashed' : '') + '"></i>Média ' + r.label.toLowerCase() + (same ? ' = liga' : '') + '</button>';
      }).join('');
    var others = D.competitions.filter(function (x) { return x.season === p.season; });
    var rc = refs.l ? refs.l.n : 0, rn = refs.c ? refs.c.n : 0, rw = refs.w ? refs.w.n : 0;
    $('pScaleNote').innerHTML = !hasSk ? '' :
      'Tudo na mesma escala: percentil entre os ' + esc(gname) + ' de todas as ligas carregadas em ' + p.season + ', com a produção ajustada ao nível de cada liga (' +
      esc(others.map(function (x) { return x.name + ' ' + NF[2].format(x.strength); }).join(', ')) + '). As linhas são a média dos ' + esc(gname) + ' com ' + D.settings.minMinutes +
      '+ min nessa temporada: da liga (' + rc + '), do país (' + rn + ') e do mundo (' + rw + '). A do mundo fica perto de 50 por construção; a da liga mostra o patamar dela.' +
      (small(p) ? ' <b>Amostra pequena:</b> ' + esc(relText(p.rel)) + '.' : '');

    $('pBars').innerHTML = !hasSk ? '<p class="hint">Sem skills: minutos abaixo do mínimo.</p>' : skills.map(function (sk) {
      var v = playerSk(p, sk), vis = refsShown(refs).filter(function (r) { return fin(refVal(refs[r.k], sk)); });
      return '<div class="bar-row sk" data-sk="' + sk.key + '"><span>' + esc(sk.label) + '</span>' +
        '<span class="track">' + (fin(v) ? '<i class="fill" style="width:' + v.toFixed(0) + '%"></i>' : '') +
        vis.map(function (r) { return '<i class="ref" style="left:calc(' + refVal(refs[r.k], sk).toFixed(1) + '% - 1.5px);background:' + r.color + '"></i>'; }).join('') + '</span>' +
        '<span class="num"><b>' + (fin(v) ? NF[0].format(v) : '—') + '</b><small>' +
        vis.map(function (r) { return '<i class="sw" style="background:' + r.color + '"></i>' + NF[0].format(refVal(refs[r.k], sk)); }).join(' ') + '</small></span></div>';
    }).join('') + (hasSk ? '<p class="hint">Barra: o jogador. Traços: ' + refsShown(refs).map(function (r) { return 'média ' + (r.k === 'w' ? 'do mundo' : r.k === 'c' ? 'do país' : 'da liga'); }).join(', ') + '. Passe o mouse para ver a diferença.</p>' : '');
    $('pBars')._p = p; $('pBars')._refs = refs;

    var gkeys = (D.weights[p.group] || []).map(function (w) { return w[0]; });
    // métricas na ordem das fases do jogo, agrupadas pela skill de que fazem parte (nota da skill no cabeçalho)
    var phases = metricPhases(p), seen = {};
    var mrow = function (k) {
      seen[k] = 1;
      return '<tr><td class="l">' + esc(label(k)) + (gkeys.indexOf(k) >= 0 ? ' <span class="tag">perfil</span>' : '') +
        (PITCH.indexOf(k) >= 0 ? ' <span class="tag pitch" title="PitchAPI: só nos jogos com análise' + (p.adv ? ' (' + p.adv[1] + ' jogos, ' + fmt('mins', p.adv[0]) + ' min)' : '') + '. Fora do score até passar no teste.">PitchAPI</span>' : '') +
        (MET[k] && MET[k].dir < 0 ? ' <small>(menos é melhor)</small>' : '') + '</td>' +
        '<td>' + fmt(k, val(p, k)) + '</td><td style="' + pctBg(pct(p, k)) + '">' + (fin(pct(p, k)) ? NF[0].format(pct(p, k)) : '—') + '</td>' +
        '<td style="' + pctBg(pctCountry(p, k)) + '">' + (fin(pctCountry(p, k)) ? NF[0].format(pctCountry(p, k)) : '—') + '</td>' +
        '<td style="' + pctBg(pctAdj(p, k)) + '">' + (fin(pctAdj(p, k)) ? NF[0].format(pctAdj(p, k)) : '—') + '</td></tr>';
    };
    var has = function (k) { return k in p.m || gkeys.indexOf(k) >= 0; };
    var lastPhase = null, body = '';
    phases.forEach(function (g) {
      var ks = g.keys.filter(has);
      if (!ks.length) return;
      if (g.phase !== lastPhase) { body += '<tr class="mphase"><td class="l" colspan="5">' + esc(g.phase) + '</td></tr>'; lastPhase = g.phase; }
      var sk = g.sk && D.skills.filter(function (x) { return x.key === g.sk; })[0], sv = sk ? playerSk(p, sk) : null;
      body += '<tr class="mgrp"><td class="l" colspan="5"><b>' + esc(sk ? sk.label : g.title) + '</b>' + (sk && g.title !== sk.label ? ' <small>' + esc(g.title.toLowerCase()) + '</small>' : '') +
        (fin(sv) ? '<span class="mskill" title="Nota da skill ' + esc(sk.label) + ' (0 a 100, contra os da mesma função em todas as ligas)">skill <b>' + NF[0].format(sv) + '</b></span>' : '') + '</td></tr>';
      body += ks.map(mrow).join('');
    });
    var rest = Object.keys(p.m).concat(gkeys).filter(function (k, i, a) { return a.indexOf(k) === i && !seen[k]; });
    if (rest.length) body += '<tr class="mphase"><td class="l" colspan="5">Outras</td></tr>' + rest.map(mrow).join('');
    $('pMetrics').innerHTML = '<thead><tr><th class="l">Métrica</th><th>Valor</th><th title="Percentil entre os da mesma função na própria competição">Liga</th><th title="Percentil entre os da mesma função em todas as competições do país, com o nível de cada uma">País</th><th title="Percentil entre os da mesma função em todas as ligas carregadas, com o nível de cada uma">Mundo</th></tr></thead><tbody>' +
      body + '</tbody>';
    var pitchNote = p.adv && PITCH.some(function (k) { return k in p.m; })
      ? 'Métricas PitchAPI: ' + p.adv[1] + ' jogo' + (p.adv[1] > 1 ? 's' : '') + ' com análise (' + fmt('mins', p.adv[0]) + ' de ' + fmt('mins', p.mins) + ' min); ainda sem peso no score. ' : '';
    $('pMetricsView').textContent = pitchNote + (p._view === 'all'
      ? 'Combinado: valor = número real da temporada inteira; percentis = os de cada função que ele fez (contra os jogadores dela), pesados pelos minutos. '
      : p._view ? 'Só os ' + p._matches + ' jogos como ' + (ROLE[p.group] || p.group).toLowerCase() + ': valor = número real desses jogos; percentis contra os ' + (GROUPS[p.group] || p.group).toLowerCase() + '. ' : '');
    renderRead(p);
  }

  function renderRead(p) {
    var el = $('pRead'), role = (GROUPS[p.group] || p.group).toLowerCase(), c = compOf(p);
    if (!fin(p.scoreAdj)) {
      el.innerHTML = '<p class="read-lead">Sem score nesta temporada: com ' + fmt('mins', p.mins) + ' min a amostra é pequena demais para o score ser confiável. ' +
        'O score só aparece a partir de <b>' + D.settings.scoreMinMinutes + ' min</b>, a minutagem em que ele se mostrou estável de um ano para o outro ' +
        '(o card "O score prevê o ano seguinte?" no fim do ranking mostra o teste). Os números da temporada continuam na tabela de métricas.</p>';
      return;
    }
    var ws = D.weights[p.group] || [], tot = ws.reduce(function (a, w) { return a + w[1]; }, 0);
    var parts = ws.map(function (w) {
      var v = pctAdj(p, w[0]);
      return { k: w[0], w: w[1] / tot, pc: v, c: fin(v) ? w[1] / tot * (v - 50) : null };
    }).filter(function (x) { return fin(x.c); }).sort(function (a, b) { return b.c - a.c; });
    if (p._view === 'all') {
      // combinado: em cada função, peso dela × (percentil contra os dela − 50), pesado pelos minutos
      var totMin = p._blocks.reduce(function (a, x) { return a + x[1]; }, 0), acc = {};
      p._blocks.forEach(function (x) {
        var wr = D.weights[x[0]] || [], tr = wr.reduce(function (a, w) { return a + w[1]; }, 0);
        wr.forEach(function (w) {
          var m = x[6][w[0]], v = m && m[2];
          if (!fin(v)) return;
          var a = acc[w[0]] = acc[w[0]] || { k: w[0], w: 0, c: 0, ps: 0, pw: 0 };
          var share = x[1] / totMin;
          a.w += share * w[1] / tr; a.c += share * w[1] / tr * (v - 50); a.ps += v * share * w[1] / tr; a.pw += share * w[1] / tr;
        });
      });
      parts = Object.keys(acc).map(function (k) { var a = acc[k]; return { k: k, w: a.w, pc: a.ps / a.pw, c: a.c }; })
        .sort(function (a, b) { return b.c - a.c; });
    }
    // posição entre os da mesma função na competição (quem tem o mínimo de minutos)
    var peers = D.players.filter(function (q) { return q.comp === p.comp && q.season === p.season && q.group === p.group && q.mins >= D.settings.minMinutes && fin(q.score); })
      .sort(function (a, b) { return b.score - a.score; });
    var pos = p._view && p._view !== 'all' ? -1 : peers.indexOf(p._orig || p);
    var lead = 'Score mundo <b>' + NF[0].format(p.scoreAdj) + '</b> (a média dos ' + esc(role) + ' de todas as ligas é 50)' +
      (fin(p.score) ? ' e <b>' + NF[0].format(p.score) + '</b> na liga' : '') +
      (pos >= 0 ? ', ' + ordinal(pos + 1) + ' de ' + peers.length + ' ' + esc(role) + ' com ' + D.settings.minMinutes + '+ min em ' + esc(c ? c.name : '') : '') + '. ';
    // score pela função de cada jogo: blocos [função, minutos, jogos, mundo, liga, país]
    var rs = (p.rs || []).filter(function (b) { return fin(b[3]); }), byRole = '';
    if (rs.length > 1) {
      var list = rs.map(function (b) { return (ROLE[b[0]] || b[0]).toLowerCase() + ' <b>' + NF[0].format(b[3]) + '</b> (' + b[2] + ' jogo' + (b[2] > 1 ? 's' : '') + ', ' + fmt('mins', b[1]) + ' min)'; }).join(', ');
      byRole = D.settings.roleBlend
        ? '<p class="read-lead">Ele jogou em mais de uma função, então o score junta a nota de cada uma, pesada pelos minutos: ' + list + '. ' +
          (p.base && fin(p.base[0]) ? 'Julgado só como ' + esc(ROLE[(p._orig || p).group] || (p._orig || p).group).toLowerCase() + ' na temporada inteira, ficaria em ' + NF[0].format(p.base[0]) + '. ' : '') +
          'Cada função é comparada com os jogadores dela e usa os pesos dela. Nos jogos em que entrou do banco a escalação não diz a casa, então eles contam na função principal.</p>'
        : '<p class="hint">Por função de cada jogo: ' + list + '. É só informativo: o score combinado ainda não entra na conta porque não previu o ano seguinte tão bem quanto o de uma função só (card "O score prevê o ano seguinte?").</p>';
    }
    var up = parts.filter(function (x) { return x.c > 0.5; }), down = parts.filter(function (x) { return x.c < -0.5; }).reverse();
    if (up.length) lead += 'O que mais puxou para cima: ' + up.slice(0, 3).map(function (x) { return esc(label(x.k).toLowerCase()) + ' (' + sgn(x.c, 1) + ')'; }).join(', ') + '. ';
    if (down.length) lead += 'O que mais puxou para baixo: ' + down.slice(0, 3).map(function (x) { return esc(label(x.k).toLowerCase()) + ' (' + sgn(x.c, 1) + ')'; }).join(', ') + '.';
    var max = Math.max.apply(null, parts.map(function (x) { return Math.abs(x.c); }).concat([1]));
    var h = '<p class="read-lead">' + lead + '</p>' + byRole;
    h += '<h3 class="sub">' + (p._view === 'all' ? 'O que formou o score combinado' : p._view ? 'O que formou o score como ' + esc(ROLE[p.group] || p.group).toLowerCase() + ' (' + p._matches + ' jogo' + (p._matches > 1 ? 's' : '') + ', ' + fmt('mins', p.mins) + ' min)'
      : byRole && D.settings.roleBlend ? 'O que formou o score de ' + esc(ROLE[p.group] || p.group).toLowerCase() + ' (temporada inteira, sem separar as funções)' : 'O que formou o score') + '</h3><div class="contrib">' + parts.map(function (x) {
      var w = 50 * Math.abs(x.c) / max;
      return '<div class="crow" title="Percentil ' + NF[0].format(x.pc) + ' no mundo · peso ' + NF[0].format(100 * x.w) + '% do perfil · ' + sgn(x.c, 1) + ' ponto(s) no score">' +
        '<span class="cl">' + esc(label(x.k)) + ' <small>p' + NF[0].format(x.pc) + ' · ' + NF[0].format(100 * x.w) + '%</small></span>' +
        '<span class="ctrack"><i class="cmid"></i><i class="cbar ' + (x.c >= 0 ? 'pos' : 'neg') + '" style="' + (x.c >= 0 ? 'left:50%' : 'right:50%') + ';width:' + w.toFixed(1) + '%"></i></span>' +
        '<span class="num">' + sgn(x.c, 1) + '</span></div>';
    }).join('') + '</div>';
    // pontos fortes e fracos: métricas (todas, percentil no mundo) e skills contra a média da função no mundo
    var gk = ws.map(function (w) { return w[0]; });
    var mets = Object.keys(p.m).filter(function (k) { return k !== 'rating' && fin(pctAdj(p, k)); }).map(function (k) { return { k: k, v: pctAdj(p, k), prof: gk.indexOf(k) >= 0 }; });
    var strong = mets.filter(function (x) { return x.v >= 70; }).sort(function (a, b) { return (b.prof - a.prof) || (b.v - a.v); }).slice(0, 5);
    var weak = mets.filter(function (x) { return x.v <= 30; }).sort(function (a, b) { return (b.prof - a.prof) || (a.v - b.v); }).slice(0, 5);
    var refs = skillRefs(p), sks = skillList(p).map(function (sk) { return { s: sk, v: playerSk(p, sk), r: refVal(refs.w, sk) }; })
      .filter(function (x) { return fin(x.v); });
    var skUp = sks.filter(function (x) { return x.v >= 65; }).sort(function (a, b) { return b.v - a.v; });
    var skDn = sks.filter(function (x) { return x.v <= 35; }).sort(function (a, b) { return a.v - b.v; });
    function item(x) { return '<li><b>' + esc(label(x.k)) + '</b> <span class="m">' + fmt(x.k, val(p, x.k)) + ' · percentil ' + NF[0].format(x.v) + ' no mundo' + (x.prof ? ' · métrica do perfil' : '') + '</span></li>'; }
    function skItem(x) { return '<li><b>' + esc(x.s.label) + '</b> <span class="m">' + NF[0].format(x.v) + (fin(x.r) ? ' (média dos ' + esc(role) + ': ' + NF[0].format(x.r) + ')' : '') + '</span></li>'; }
    h += '<div class="sw-grid"><div><h3 class="sub">Pontos fortes</h3>' +
      (skUp.length || strong.length ? '<ul class="swl">' + skUp.map(skItem).join('') + strong.map(item).join('') + '</ul>' : '<p class="hint">Nenhuma skill ou métrica entre os 30% melhores da função.</p>') +
      '</div><div><h3 class="sub">Pontos fracos</h3>' +
      (skDn.length || weak.length ? '<ul class="swl">' + skDn.map(skItem).join('') + weak.map(item).join('') + '</ul>' : '<p class="hint">Nenhuma skill ou métrica entre os 30% piores da função.</p>') +
      '</div></div>';
    if (small(p)) h += '<p class="hint"><b>Amostra pequena:</b> ' + esc(relText(p.rel)) + '. Leia os percentis com cautela.</p>';
    h += '<p class="hint">Contribuição = peso da métrica no perfil da função × (percentil no mundo − 50). Somadas, mais 50, dão o score mundo (métricas sem dado ficam de fora). ' +
      'Pontos fortes: skills a partir de 65 e métricas a partir do percentil 70 no mundo; fracos: skills até 35 e métricas até o percentil 30. As métricas do perfil vêm primeiro.</p>';
    el.innerHTML = h;
  }


  // ---------- perfil: produção × custo ----------
  // val = [valor de mercado em €, data do valor, valor pela produção (mercado da liga), (mercado mundial), razão]
  function fairAt(model, score, age, comp) {
    if (!model || !fin(score) || !fin(age)) return null;
    var a = age - (model.center || 25), lg = model.league ? (comp in model.league ? model.league[comp] : (Object.keys(model.league).length ? null : 0)) : 0;
    if (lg == null) lg = 0;
    return Math.exp(model.a + model.score * score + model.age * a + model.age2 * a * a + lg);
  }
  // contratação: buy = [valor pago em €, data, clube de origem, tipo, fonte]
  var BUY_SRC = { transfermarkt: 'Transfermarkt (base aberta)', api_football: 'API-Football' };
  function buyBlock(p) {
    var b = p.buy, v = p.val || [];
    if (!b) return '<h3 class="sub">Contratação</h3><p class="hint">Sem registro da chegada dele ao ' + esc(p.team) + ' nas fontes (transferências desde 2010; a base aberta da Transfermarkt vai até 07/2026 e a API-Football cobre as janelas seguintes, com menos valores).</p>';
    var d = fdate(b[1]), cur = fin(v[5]) ? v[5] : v[0], fair = v[2];
    function kpi(k, val, sub, title) { return '<div class="kpi"' + (title ? ' title="' + esc(title) + '"' : '') + '><div class="k">' + k + '</div><div class="v">' + val + '</div><div class="s">' + sub + '</div></div>'; }
    var origin = (b[2] ? 'do ' + esc(b[2]) + ' · ' : '') + d + ' · ' + esc(BUY_SRC[b[4]] || b[4]);
    var h = '<h3 class="sub">Contratação pelo ' + esc(p.team) + '</h3>';
    if (b[3] !== 'compra' || !fin(b[0])) {
      var what = b[3] === 'emprestimo' ? 'Chegou emprestado' : b[3] === 'sem custo' ? 'Chegou sem custo de transferência (livre, empréstimo ou volta de empréstimo)' : 'Chegou com valor não divulgado';
      return h + '<p class="read-lead">' + what + ' (' + origin + ').' + (b[3] === 'sem custo' && fin(fair) ? ' Toda a produção, que vale ' + eur2(fair) + ' no mercado da liga, veio sem custo de compra.' : '') + '</p>';
    }
    // mesma régua da tabela de transferências: produção média da passagem (até esta temporada) ÷ valor pago,
    // e valor de mercado de hoje contra o valor pago e contra o valor de mercado na chegada
    var rows = D.players.filter(function (q) { return q.id === p.id && q.season <= p.season; });
    var st = stintOf(p, [b[1], b[2]], rows), many = st.seasons.length > 1;
    var span = st.seasons.length ? (many ? st.seasons[0] + '–' + st.seasons[st.seasons.length - 1] : String(st.seasons[0])) : '';
    var roleOn = p._view && p._view !== 'all';
    if (roleOn && !many) st = Object.assign({}, st, { paidPct: p.vp ? p.vp[3] : null, paidExp: p.vp ? p.vp[4] : null });
    var rp = st.paidPct, rs = p.vp ? p.vp[3] : null, rv = fin(cur) && cur > 0 ? cur / b[0] : null;
    var tr = (GAMES[p.id] && GAMES[p.id].t || []).filter(function (t) { return dayDiff(t[0], b[1]) <= 90; })[0];
    var arr = tr && fin(tr[6]) && tr[6] > 0 ? tr[6] : null, ra = fin(arr) && fin(cur) ? cur / arr : null;
    h += '<div class="kpis games-kpis">' +
      kpi('Valor pago', eur2(b[0]), origin, 'Valor da transferência que trouxe o jogador ao clube') +
      kpi('Produção pelo valor pago', fin(rp) ? ppCell(rp) : '—', fin(rp) ? (many ? 'média da passagem, ' + span + ' · ' + fmt('mins', st.mins) + ' min' : 'temporada ' + span + (roleOn ? ', como ' + esc((ROLE[p.group] || p.group).toLowerCase()) : '')) : 'sem score na passagem',
          'Percentil do score mundo entre jogadores da mesma liga e função com valor de mercado parecido com o que foi pago (e idade parecida), na média das temporadas da passagem até esta (peso = minutos). 50 = produziu o esperado de quem vale o que foi pago') +
      kpi('Valor hoje ÷ valor pago', fin(rv) ? xCell(rv) : '—', fin(rv) ? (rv >= 1.05 ? 'vale mais hoje do que o clube pagou' : rv > 0.95 ? 'vale hoje o que o clube pagou' : 'vale menos hoje do que o clube pagou') : 'sem valor de mercado',
          'Valor de mercado' + (fin(v[5]) ? ' estimado' : '') + ' na temporada ÷ valor pago na contratação') +
      (fin(ra) ? kpi('Valor hoje ÷ valor na chegada', xCell(ra), eur2(arr) + ' na chegada → ' + eur2(cur) + ' hoje',
          'Valor de mercado' + (fin(v[5]) ? ' estimado' : '') + ' na temporada ÷ valor de mercado da Transfermarkt na data da contratação (a coluna "Valor saída ÷ chegada" da tabela de transferências)') : '') +
      '</div>';
    if (fin(rp)) h += '<p class="read-lead">O ' + esc(p.team) + ' pagou <b>' + eur2(b[0]) + '</b>. Jogadores que valem isso, da mesma função e com idade parecida, costumam ter score mundo <b>' + NF[0].format(st.paidExp) + '</b>; ' +
      (many ? 'na passagem (' + span + ') ele teve em média <b>' + NF[0].format(st.score) + '</b>' : 'nesta temporada ele teve <b>' + NF[0].format(p.scoreAdj) + '</b>') + ': percentil <b>' + NF[0].format(rp) + '</b>, ' +
      (rp >= 60 ? 'a compra entregou mais produção do que o preço costuma comprar.' : rp > 40 ? 'a produção ficou no que o preço costuma comprar.' : 'a produção ficou abaixo do que o preço costuma comprar (a compra pode ter apostado em potencial, liderança ou revenda, que a temporada não mede).') +
      (many && fin(rs) ? ' Só nesta temporada' + (roleOn ? ', nos jogos como ' + esc((ROLE[p.group] || p.group).toLowerCase()) : '') + ', percentil ' + NF[0].format(rs) + '.' : '') + '</p>';
    return h;
  }
  // Produção pelo preço no navegador, igual a value.price_peers: os 60 jogadores da mesma liga e função (todas as
  // temporadas, com o mínimo de minutos) mais perto no ln(valor) e na idade, regressão local ponderada (tricúbica)
  // do score contra ln(valor) e idade, e o percentil do resíduo dele entre os dos vizinhos. Usado na visão por função.
  var PEER_POOL = {};
  // idade no fim da temporada (como no servidor); p.age é a idade de hoje
  function ageAt(r) {
    if (!r.birth) return r.age;
    var c = D.competitions.filter(function (x) { return x.id === r.comp; })[0];
    var end = c && SPLIT[c.ext] ? Date.UTC(r.season + 1, 4, 25) : Date.UTC(r.season, 11, 7);
    return (end - Date.parse(r.birth + 'T12:00:00Z')) / 864e5 / 365.25;
  }
  function pricePeerPool(comp, group) {
    var k = comp + '|' + group;
    if (!PEER_POOL[k]) PEER_POOL[k] = D.players.filter(function (r) {
      var v = r.val && (fin(r.val[5]) ? r.val[5] : r.val[0]);
      return r.comp === comp && r.group === group && r.mins >= (D.settings.valueMinMinutes || 900) && fin(seasonAdj(r)) && fin(ageAt(r)) && fin(v) && v > 0;
    }).map(function (r) { return [Math.log(fin(r.val[5]) ? r.val[5] : r.val[0]), ageAt(r), seasonAdj(r), r.id]; });
    return PEER_POOL[k];
  }
  function peerLocal(pool, lnv0, age0, score0, id0) {
    var K = 60, cand = pool.filter(function (x) { return x[3] !== id0; });
    if (cand.length < 40) return null;
    cand = cand.map(function (x) { return [Math.sqrt(Math.pow((x[0] - lnv0) / 0.5, 2) + Math.pow((x[1] - age0) / 3, 2)), x]; })
      .sort(function (a, b) { return a[0] - b[0]; }).slice(0, K);
    var dmax = cand[cand.length - 1][0] * 1.0001 + 1e-9, A = [[0, 0, 0], [0, 0, 0], [0, 0, 0]], bv = [0, 0, 0];
    cand.forEach(function (c) {
      var w = Math.pow(1 - Math.pow(c[0] / dmax, 3), 3), x = [1, c[1][0] - lnv0, c[1][1] - age0];
      for (var i = 0; i < 3; i++) { bv[i] += w * x[i] * c[1][2]; for (var j = 0; j < 3; j++) A[i][j] += w * x[i] * x[j]; }
    });
    var beta = solve3(A, bv); if (!beta) return null;
    var mine = score0 - beta[0], below = 0;
    cand.forEach(function (c) { var r = c[1][2] - (beta[0] + beta[1] * (c[1][0] - lnv0) + beta[2] * (c[1][1] - age0)); below += r < mine ? 1 : r === mine ? 0.5 : 0; });
    return [100 * below / cand.length, beta[0], cand.length];
  }
  function solve3(A, b) {   // eliminação de Gauss com pivô, 3×3
    var M = A.map(function (r, i) { return r.concat([b[i]]); });
    for (var c = 0; c < 3; c++) {
      var piv = c; for (var r = c + 1; r < 3; r++) if (Math.abs(M[r][c]) > Math.abs(M[piv][c])) piv = r;
      if (Math.abs(M[piv][c]) < 1e-12) return null;
      var t = M[c]; M[c] = M[piv]; M[piv] = t;
      for (r = 0; r < 3; r++) if (r !== c) { var f = M[r][c] / M[c][c]; for (var k = c; k < 4; k++) M[r][k] -= f * M[c][k]; }
    }
    return [M[0][3] / M[0][0], M[1][3] / M[1][1], M[2][3] / M[2][2]];
  }
  function valueView(pv) {
    if (!pv._view || pv._view === 'all' || !fin(seasonAdj(pv))) return pv;
    var q = Object.assign({}, pv), v = pv.val && pv.val.slice(), mods = D.market && D.market.models && D.market.models[pv.group];
    var age = ageAt(pv);
    if (v && mods) { v[2] = fairAt(mods.liga, seasonAdj(pv), age, String(pv.comp)); v[3] = fairAt(mods.mundo, seasonAdj(pv), age, String(pv.comp)); }
    q.val = v;
    var price = v && (fin(v[5]) ? v[5] : v[0]), fee = pv.buy && pv.buy[3] === 'compra' ? pv.buy[0] : null, pool = pricePeerPool(pv.comp, pv.group);
    var a = fin(price) && price > 0 && fin(age) ? peerLocal(pool, Math.log(price), age, seasonAdj(pv), pv.id) : null;
    var b = fin(fee) && fee > 0 && fin(age) ? peerLocal(pool, Math.log(fee), age, seasonAdj(pv), pv.id) : null;
    q.vp = a || b ? [a ? a[0] : null, a ? a[1] : null, a ? a[2] : null, b ? b[0] : null, b ? b[1] : null] : null;
    return q;
  }
  function renderValue(p) {
    var el = $('pValue'), mk = D.market || {}, v = p.val;
    $('pValueCard').hidden = !mk.linked;
    if (!mk.linked) return;
    if (!v || !fin(v[0])) {
      el.innerHTML = '<p class="read-lead">Sem valor de mercado nesta temporada: o jogador não foi encontrado na base aberta da Transfermarkt ' +
        '(ela cobre o Brasileirão Série A e as ligas europeias, não a Série B) ou não tem valor perto do fim da temporada.</p>' + buyBlock(p);
      $('pValueLegend').innerHTML = ''; $('pValueNote').textContent = '';
      return;
    }
    var role = (GROUPS[p.group] || p.group).toLowerCase(), role1 = (ROLE[p.group] || GROUPS[p.group] || p.group).toLowerCase(), c = compOf(p);
    var d = v[1] ? v[1].slice(8, 10) + '/' + v[1].slice(5, 7) + '/' + v[1].slice(0, 4) : '';
    function kpi(k, val, sub, title) { return '<div class="kpi"' + (title ? ' title="' + esc(title) + '"' : '') + '><div class="k">' + k + '</div><div class="v">' + val + '</div><div class="s">' + sub + '</div></div>'; }
    var est = fin(v[5]), cur = est ? v[5] : v[0], vp = p.vp;
    var h = '<div class="kpis games-kpis">' +
      (est ? kpi('Valor estimado hoje', eur2(v[5]), (fin(v[9]) && fin(v[10]) ? 'faixa ' + eurRange(v[9], v[10]) + ' · ' : '') + 'oficial ' + eur2(v[7]) + ' em ' + fdate(v[8]),
                 'O último valor oficial da Transfermarkt é de ' + fdate(v[8]) + ' (a base aberta parou de atualizar). A estimativa parte dele e aplica o que o mercado costuma fazer depois com jogadores parecidos (produção, valor pela produção, idade, minutos, evolução sobre a temporada anterior). A faixa provável cobre 8 em cada 10 casos no teste com temporadas passadas: saltos grandes, como uma valorização de 5× em seis meses, ficam no topo dela ou acima') :
       kpi('Valor de mercado', eur2(v[0]), d ? 'em ' + d : '', 'Último valor da Transfermarkt até 30 dias depois do fim da temporada')) +
      kpi('Valor pela produção', fin(v[2]) ? eur2(v[2]) : '—', (c ? esc(c.name) : 'mercado da liga'),
          'Quanto o mercado desta liga paga, em média, por um jogador da mesma função, com a mesma idade e o mesmo score mundo') +
      kpi('No mercado de todas as ligas', fin(v[3]) ? eur2(v[3]) : '—', 'mesma produção e idade',
          'Quanto valeria a mesma produção no mercado de todas as ligas carregadas; a diferença para o anterior é o desconto ou prêmio da liga') +
      kpi('Produção pelo preço', vp && fin(vp[0]) ? ppCell(vp[0]) : '—', vp && fin(vp[0]) ? ppVerdict(vp[0]) : (fin(p.scoreAdj) ? 'poucos jogadores desta liga têm valor na base: sem comparação justa' : 'sem score nesta temporada'),
          'Percentil do score mundo dele entre os ' + (vp && vp[2] || 60) + ' jogadores da mesma liga e função com valor de mercado e idade mais parecidos (todas as temporadas carregadas), descontado o que o preço e a idade já explicam. 50 = produz o esperado pelo que custa') +
      '</div>';
    var lead = '';
    if (vp && fin(vp[0])) {
      lead = 'Quem custa o mesmo que ele (' + eur2(cur) + (est ? ', estimado' + (fin(v[9]) && fin(v[10]) ? ', provavelmente entre ' + eur2(v[9]) + ' e ' + eur2(v[10]) : '') + '; o oficial de ' + fdate(v[8]) + ' é ' + eur2(v[7]) : '') + ')' +
        ', jogando de ' + esc(role1) + (fin(p.age) ? ' com idade parecida' : '') + (c ? ' no ' + esc(c.name) : '') + ', costuma ter score mundo <b>' + NF[0].format(vp[1]) + '</b>; ele teve <b>' + NF[0].format(p.scoreAdj) + '</b>. ' +
        'Produção pelo preço: percentil <b>' + NF[0].format(vp[0]) + '</b>, ' + ppVerdict(vp[0]) + '.' +
        (fin(v[2]) ? ' Pelo outro lado da conta: um ' + esc(role1) + ' com esse score e essa idade vale em média ' + eur2(v[2]) + ' nesta liga' +
          (v[2] < cur * 0.67 ? '; o preço dele está acima do típico para a produção, o que é comum em clube grande e em quem tem histórico ou potencial que a temporada não mostra.' : v[2] > cur * 1.5 ? '; o preço dele está abaixo do típico para a produção.' : '.') : '');
      if (fin(v[3]) && fin(v[2]) && v[3] / v[2] >= 1.3) lead += ' No mercado de todas as ligas a mesma produção valeria ' + eur2(v[3]) + ': a liga dele paga menos pelo mesmo rendimento.';
    }
    h += lead ? '<p class="read-lead">' + lead + '</p>' : '';
    h += '<div class="chart value-chart" id="pValueChart"></div>';
    h += buyBlock(p);
    el.innerHTML = h;
    valueChart(p);
  }
  function valueChart(p) {
    var el = $('pValueChart'); if (!el) return;
    function cv(q) { return fin(q.val[5]) ? q.val[5] : q.val[0]; }
    var peers = D.players.filter(function (q) { return q.comp === p.comp && q.season === p.season && q.group === p.group && q.val && fin(cv(q)) && cv(q) > 0 && fin(q.scoreAdj); });
    if (peers.length < 3) { el.innerHTML = '<p class="hint">Poucos ' + esc((GROUPS[p.group] || '').toLowerCase()) + ' com valor de mercado nesta competição para comparar.</p>'; return; }
    var W = Math.max(320, el.clientWidth || 700), H = 300, m = { l: 40, r: 14, t: 12, b: 34 }, iw = W - m.l - m.r, ih = H - m.t - m.b;
    var vs = peers.map(cv), lo = Math.log10(Math.min.apply(null, vs)), hi = Math.log10(Math.max.apply(null, vs));
    if (hi - lo < 0.5) { lo -= 0.25; hi += 0.25; }
    var pad = (hi - lo) * 0.05; lo -= pad; hi += pad;
    var sx = function (v) { return m.l + (Math.log10(v) - lo) / (hi - lo) * iw; }, sy = function (s) { return m.t + (1 - s / 100) * ih; };
    var s = '<svg viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="Score mundo × valor de mercado dos ' + esc((GROUPS[p.group] || '').toLowerCase()) + '">';
    [0, 25, 50, 75, 100].forEach(function (y) { s += '<line class="gl" x1="' + m.l + '" x2="' + (W - m.r) + '" y1="' + sy(y) + '" y2="' + sy(y) + '"/><text x="' + (m.l - 6) + '" y="' + (sy(y) + 4) + '" text-anchor="end">' + y + '</text>'; });
    for (var e = Math.ceil(lo * 2) / 2; e <= hi; e += 0.5) {
      var vv = Math.pow(10, e);
      s += '<line class="gl" x1="' + sx(vv) + '" x2="' + sx(vv) + '" y1="' + m.t + '" y2="' + (H - m.b) + '"/><text x="' + sx(vv) + '" y="' + (H - m.b + 16) + '" text-anchor="middle">' + money(vv, 'EUR').replace(/^\S+ /, '') + '</text>';
    }
    s += '<text x="' + (m.l + iw / 2) + '" y="' + (H - 2) + '" text-anchor="middle">Valor de mercado (€, escala log) →</text>';
    // curva: valor pela produção do mercado da liga, na idade do jogador
    var model = D.market.models && D.market.models[p.group] && D.market.models[p.group].liga, age = p.val && p.age;
    if (model && fin(p.age)) {
      var path = '';
      for (var sc = 0; sc <= 100; sc += 2) {
        var f = fairAt(model, sc, p.age, String(p.comp));
        if (f && Math.log10(f) >= lo && Math.log10(f) <= hi) path += (path ? 'L' : 'M') + sx(f).toFixed(1) + ' ' + sy(sc).toFixed(1);
      }
      if (path) s += '<path class="vfair" d="' + path + '"/>';
    }
    el._pts = [];
    peers.forEach(function (q) {
      if (q === p) return;
      el._pts.push(q);
      s += '<circle class="vpt" cx="' + sx(cv(q)).toFixed(1) + '" cy="' + sy(q.scoreAdj).toFixed(1) + '" r="4"/><circle class="hit" data-v="' + (el._pts.length - 1) + '" cx="' + sx(cv(q)).toFixed(1) + '" cy="' + sy(q.scoreAdj).toFixed(1) + '" r="9"/>';
    });
    if (fin(p.scoreAdj)) {
      el._pts.push(p);
      s += '<circle class="vme" cx="' + sx(cv(p)).toFixed(1) + '" cy="' + sy(p.scoreAdj).toFixed(1) + '" r="7"/><circle class="hit" data-v="' + (el._pts.length - 1) + '" cx="' + sx(cv(p)).toFixed(1) + '" cy="' + sy(p.scoreAdj).toFixed(1) + '" r="11"/>';
    }
    el.innerHTML = s + '</svg>';
    $('pValueLegend').innerHTML = '<span><i style="background:var(--s1)"></i>' + esc(p.name) + '</span><span><i style="background:var(--muted)"></i>' + esc((GROUPS[p.group] || '').toLowerCase()) + ' da competição</span>' +
      (model ? '<span><i class="ln" style="border-top-color:var(--s2)"></i>Valor pela produção (' + (fin(p.age) ? p.age + ' anos' : '') + ')</span>' : '');
    var pc = (D.predictive || []).filter(function (x) { return x.key === 'custo_beneficio'; })[0], pe = pc && pc.extra;
    $('pValueNote').textContent = 'Cada ponto é um jogador da mesma função na mesma competição e temporada; a linha é o valor pela produção na idade dele. ' +
      'Produção pelo preço: os ' + (p.vp && p.vp[2] || 60) + ' jogadores da mesma liga e função (temporadas desde 2022, ' + 900 + '+ min) mais perto dele no valor de mercado e na idade; uma regressão local do score contra preço e idade dá o score esperado no preço dele, e o percentil é o da diferença dele entre as diferenças dos vizinhos. ' +
      'Não é mais a razão entre valor pela produção e valor de mercado: dentro de uma liga o score explica pouco do preço, então a razão saía baixa para quase todo jogador caro e alta para quase todo barato' +
      (pe && pe.razao_antiga_por_quinto ? ' (de ' + NF[1].format(pe.razao_antiga_por_quinto[0]) + '× nos 20% mais baratos a ' + NF[1].format(pe.razao_antiga_por_quinto[4]) + '× nos 20% mais caros)' : '') +
      (pe && pe.mediana_por_quinto_de_preco ? '; o percentil novo fica perto de 50 em todas as faixas de preço (medianas de ' + NF[0].format(Math.min.apply(null, pe.mediana_por_quinto_de_preco)) + ' a ' + NF[0].format(Math.max.apply(null, pe.mediana_por_quinto_de_preco)) + ')' : '') + '. ' +
      'Valor pela produção: regressão por função, com todos os jogadores com valor de mercado e ' + 900 + '+ min, de ln(valor) contra score mundo, idade e liga' +
      (model ? ' (explica ' + NF[0].format(100 * model.r2) + '% da variação do valor entre ' + model.n + ' temporadas de ' + esc((GROUPS[p.group] || '').toLowerCase()) + ', quase tudo pela diferença entre as ligas)' : '') +
      '. Valor de mercado: Transfermarkt, pela base aberta dcaribou/transfermarkt-datasets (CC0), com valores até ' + (D.market.lastValue ? D.market.lastValue.slice(8, 10) + '/' + D.market.lastValue.slice(5, 7) + '/' + D.market.lastValue.slice(0, 4) : '—') +
      (D.market.estimate && D.market.estimate.publicado ? '; na temporada em andamento, valor estimado a partir do último oficial (no teste com as temporadas ' + D.market.estimate.temporadas_teste.join(' e ') + ', erro típico de ' + NF[0].format(100 * D.market.estimate.err) + '% contra ' + NF[0].format(100 * D.market.estimate.errRepeat) + '% repetindo o valor antigo; a faixa provável é calibrada para cobrir 8 em cada 10 casos)' : '') +
      '.';
  }
  function valueTip(q) {
    return '<b>' + esc(q.name) + '</b> · ' + esc(q.team) + (fin(q.age) ? ' · ' + q.age + ' anos' : '') +
      '<br>Valor ' + eur2(fin(q.val[5]) ? q.val[5] : q.val[0]) + (fin(q.val[5]) ? ' (estimado)' : '') + ' · score mundo ' + NF[0].format(q.scoreAdj) +
      (q.vp && fin(q.vp[0]) ? '<br>Produção pelo preço ' + ppCell(q.vp[0]) + ' · esperado no preço ' + NF[0].format(q.vp[1]) : '');
  }


  // ---------- perfil: todas as transferências (arquivo m/<id>.json, campo t) ----------
  // t = [data, de, para, valor pago em €, tipo, fonte, valor de mercado na chegada]
  var KIND_TXT = { compra: '', 'sem custo': 'sem custo', emprestimo: 'empréstimo', 'nao divulgado': 'não divulgado' };
  function dayDiff(a, b) { return Math.abs(new Date(a) - new Date(b)) / 864e5; }
  // palavras do nome do clube sem acento nem siglas genéricas: "EC Bahia" e "Bahia" casam, "Botafogo" e "Bahia" não
  var CLUB_STOP = { ec: 1, fc: 1, sc: 1, cf: 1, ac: 1, sd: 1, sl: 1, cd: 1, ca: 1, se: 1, rc: 1, as: 1, us: 1, ss: 1, afc: 1, club: 1, clube: 1, de: 1, do: 1, da: 1, the: 1, sport: 1, esporte: 1 };
  function clubWords(n) {
    return String(n || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().split(/[^a-z0-9]+/).filter(function (w) { return w && !CLUB_STOP[w]; });
  }
  function sameClub(a, b) { var wb = clubWords(b); return clubWords(a).some(function (w) { return wb.indexOf(w) >= 0; }); }
  function stintOf(p, t, rows) {
    // temporadas carregadas em que a chegada ao time é esta transferência: a data bate com a chegada que o servidor
    // achou para a temporada e o clube de origem também (os dois vêm das mesmas fontes de transferências). Assim uma
    // volta de empréstimo na véspera da compra não leva a passagem do clube que comprou.
    var rs = rows.filter(function (q) { return q.buy && dayDiff(q.buy[1], t[0]) <= 90 && (!t[1] || !q.buy[2] || sameClub(t[1], q.buy[2])); });
    var mins = 0, sw = 0, ss = 0, fw = 0, fs = 0, bw = 0, bs = 0, be = 0, seasons = {};
    rs.forEach(function (q) {
      mins += q.mins; seasons[q.season] = 1;
      if (fin(q.scoreAdj)) { sw += q.mins; ss += q.scoreAdj * q.mins; }
      if (q.val && fin(q.val[2])) { fw += q.mins; fs += q.val[2] * q.mins; }
      // produção pelo valor pago (value.py): percentil do score entre quem vale o que foi pago
      if (q.vp && fin(q.vp[3])) { bw += q.mins; bs += q.vp[3] * q.mins; be += q.vp[4] * q.mins; }
    });
    var last = rs.slice().sort(function (a, b) { return b.season - a.season; })[0];
    var lastVal = last && last.val ? (fin(last.val[5]) ? last.val[5] : last.val[0]) : null;
    return { rows: rs, mins: mins, score: sw ? ss / sw : null, fair: fw ? fs / fw : null,
             paidPct: bw ? bs / bw : null, paidExp: bw ? be / bw : null,
             seasons: Object.keys(seasons).map(Number).sort(), lastVal: lastVal, lastEst: last && last.val && fin(last.val[5]) };
  }
  function renderTransfers(p) {
    var card = $('pTransfersCard'), el = $('pTransfers'), d = GAMES[p.id];
    if (!D.matchBase) { card.hidden = true; return; }
    card.hidden = false;
    if (d === 'loading' || d === undefined) { el.innerHTML = '<p class="hint">Carregando…</p>'; $('pTransfersNote').textContent = ''; return; }
    var ts = (d && d.t) || [];
    if (!ts.length) { el.innerHTML = '<p class="hint">Sem transferências registradas para ele nas fontes (desde 2010).</p>'; $('pTransfersNote').textContent = ''; return; }
    var rows = D.players.filter(function (q) { return q.id === p.id; });
    var paid = 0, nPaid = 0, sold = 0, nSold = 0;
    var body = ts.map(function (t, i) {
      var st = stintOf(p, t, rows), next = ts[i + 1], fee = t[4] === 'compra' && fin(t[3]) ? t[3] : null;
      if (fee) { paid += fee; nPaid++; }
      var exitVal = next ? next[6] : st.lastVal, exitTxt;
      if (next) {
        var nf = next[4] === 'compra' && fin(next[3]) ? next[3] : null;
        exitTxt = 'para ' + esc(next[2]) + (nf ? ' por <b>' + eur2(nf) + '</b>' + (fee ? ' (' + xCell(nf / fee) + ' o pago)' : '') : KIND_TXT[next[4]] ? ' (' + KIND_TXT[next[4]] + ')' : '');
        if (nf && fee) { sold += nf; nSold++; }
      } else exitTxt = '<span class="dim">atual</span>';
      var stTxt = st.rows.length ? st.seasons.join('–').replace(/(\d{4})–.*–(\d{4})/, '$1–$2') + ' · ' + fmt('mins', st.mins) + ' min' + (fin(st.score) ? ' · score ' + NF[0].format(st.score) : '')
        : '<span class="dim">sem temporadas carregadas</span>';
      var prodTxt = fee && fin(st.paidPct) ? ppCell(st.paidPct) : '<span class="dim">—</span>';
      var gain = fin(exitVal) && fin(t[6]) && t[6] > 0 ? exitVal / t[6] : null;
      return '<tr><td>' + fdate(t[0]) + '</td><td class="l">' + (t[1] ? esc(t[1]) + ' → ' : '') + '<b>' + esc(t[2]) + '</b></td>' +
        '<td>' + (fee ? '<b>' + eur2(fee) + '</b>' : '<span class="dim">' + (KIND_TXT[t[4]] || '—') + '</span>') + '</td>' +
        '<td>' + (fin(t[6]) ? eur2(t[6]) : '<span class="dim">—</span>') + '</td>' +
        '<td class="l">' + stTxt + '</td><td title="Percentil da produção na passagem entre quem vale o que foi pago (média das temporadas, peso = minutos)">' + prodTxt + '</td>' +
        '<td title="Valor de mercado na saída' + (next ? '' : ' (hoje' + (st.lastEst ? ', estimado' : '') + ')') + ' ÷ valor de mercado na chegada">' + (fin(gain) ? xCell(gain) : '<span class="dim">—</span>') + '</td>' +
        '<td class="l">' + exitTxt + '</td></tr>';
    }).reverse().join('');
    var lead = nPaid ? '<p class="read-lead">' + nPaid + ' transferência' + (nPaid > 1 ? 's' : '') + ' com valor pago, somando <b>' + eur2(paid) + '</b>' +
      (nSold ? (nSold > 1 ? '; nas ' + nSold + ' em que ele também saiu vendido, as revendas somaram <b>' : '; na que terminou em venda, a revenda foi de <b>') + eur2(sold) + '</b>' : '') + '.</p>' : '';
    el.innerHTML = lead + '<div class="table-wrap"><table class="rank splits transfers"><thead><tr><th>Data</th><th class="l">Transferência</th><th>Pago</th><th title="Valor de mercado (Transfermarkt) na data da transferência">Valor na chegada</th>' +
      '<th class="l">Passagem</th><th title="Percentil da produção na passagem entre jogadores da mesma liga, função e idade que valem o que foi pago">Produção pelo pago</th><th title="Valor de mercado na saída (ou hoje, na passagem atual) ÷ valor de mercado na chegada">Valor saída ÷ chegada</th><th class="l">Saída</th></tr></thead><tbody>' + body + '</tbody></table></div>';
    $('pTransfersNote').textContent = 'Mais recente primeiro. Passagem: temporadas carregadas (Brasileirão, Série B e as ligas europeias, desde 2022) em que ele chegou ao clube por essa transferência; mudanças entre categorias de base ficam de fora. ' +
      'Produção pelo pago: percentil do score dele na passagem entre jogadores da mesma liga, função e idade que valem o que foi pago (50 = o que esse preço costuma comprar; acima, a compra entregou mais). Valor saída ÷ chegada: valor de mercado na saída, ou hoje na passagem atual, sobre o valor de mercado na chegada (não sobre o valor pago). ' +
      'Saída: a transferência seguinte, com o valor da revenda quando divulgado. Fontes: Transfermarkt (base aberta, até 07/2026) e API-Football (janelas seguintes); empréstimos e voltas de empréstimo aparecem como chegadas sem custo.';
  }

  // ---------- perfil: jogo a jogo (arquivo m/<id>.json, baixado só quando o perfil abre) ----------
  // linha: [data, adversário, mandante, terço do adversário, min, titular, nota, gols, assist., gols do time em campo,
  //         gols sofridos em campo, xG a favor, xG contra, placar do time, placar do adversário]
  var GAMES = {};
  var TIER = { 1: 'Terço de cima', 2: 'Terço do meio', 3: 'Terço de baixo' };
  function sgn(v, d) { return (v > 0 ? '+' : v < 0 ? '−' : '') + NF[d == null ? 2 : d].format(Math.abs(v)); }
  function gamesOf(p) {
    var d = GAMES[p.id];
    if (!d || !d.s) return null;
    var ss = d.s.filter(function (x) { return x.comp === p.comp && x.season === p.season; });
    if (!ss.length) return null;
    var rows = [];
    ss.forEach(function (x, i) { x.rows.forEach(function (r) { rows.push({ r: r, t: i }); }); });
    rows.sort(function (a, b) { return (a.r[0] || '') < (b.r[0] || '') ? -1 : 1; });
    return { teams: ss, rows: rows };
  }
  function gameSplit(rows) {
    var n = rows.length, mins = 0, ga = 0, rs = [], onM = 0, onD = 0;
    rows.forEach(function (x) {
      var r = x.r; mins += r[4]; ga += r[7] + r[8];
      if (fin(r[6])) rs.push(r[6]);
      if (fin(r[9])) { onM += r[4]; onD += r[9] - r[10]; }
    });
    return { n: n, mins: mins, rating: rs.length ? rs.reduce(function (a, b) { return a + b; }, 0) / rs.length : null,
             ga90: mins >= 90 ? ga / mins * 90 : null, on90: onM >= 90 ? onD / onM * 90 : null };
  }
  function renderGames(p) {
    var card = $('pGamesCard'), el = $('pGames');
    card.hidden = !D.matchBase;
    if (!D.matchBase) return;
    if (!(p.id in GAMES)) {
      GAMES[p.id] = 'loading';
      el.innerHTML = '<p class="hint">Carregando os jogos…</p>'; $('pGamesLegend').innerHTML = ''; $('pGamesNote').textContent = '';
      fetch(D.matchBase + p.id + '.json').then(function (r) { return r.ok ? r.json() : null; })
        .catch(function () { return null; })
        .then(function (d) { GAMES[p.id] = d; if (P.key === key(p)) renderProfile(); });
      return;
    }
    if (GAMES[p.id] === 'loading') return;
    var g = gamesOf(p);
    if (!g) {
      el.innerHTML = '<p class="hint">Ainda sem o jogo a jogo desta temporada. A carga baixa as partidas antigas aos poucos (20 por chamada à API).</p>';
      $('pGamesLegend').innerHTML = ''; $('pGamesNote').textContent = '';
      return;
    }
    var roleOnly = p._view && p._view !== 'all';
    if (roleOnly) {   // cada jogo na casa da escalação; reserva e função com pouco jogo contam na principal (como o score)
      var roles = p._blocks.map(function (x) { return x[0]; }), main = p._orig.group;
      g = { teams: g.teams, rows: g.rows.filter(function (x) { var r = x.r[15]; return (r && roles.indexOf(r) >= 0 ? r : main) === p._view; }) };
      if (!g.rows.length) { el.innerHTML = '<p class="hint">Sem jogos como ' + esc((ROLE[p.group] || p.group).toLowerCase()) + ' nesta temporada.</p>'; $('pGamesLegend').innerHTML = ''; $('pGamesNote').textContent = ''; return; }
    }
    var rows = g.rows, all = gameSplit(rows), starts = rows.filter(function (x) { return x.r[5]; }).length;
    var rated = rows.filter(function (x) { return fin(x.r[6]); });
    var last = rated.slice(-5), lastAvg = last.length ? last.reduce(function (a, x) { return a + x.r[6]; }, 0) / last.length : null;
    var sd = null, hi = null;
    if (rated.length >= 3) {
      var m = all.rating;
      sd = Math.sqrt(rated.reduce(function (a, x) { return a + Math.pow(x.r[6] - m, 2); }, 0) / (rated.length - 1));
      hi = rated.filter(function (x) { return x.r[6] >= 7; }).length / rated.length;
    }
    // com e sem ele em campo: só partidas cujo minuto dos gols fecha com o placar
    var onM = 0, onF = 0, onA = 0, offM = 0, offF = 0, offA = 0;
    if (!roleOnly) g.teams.forEach(function (t, i) {
      var tm = 0, tf = 0, ta = 0;
      rows.forEach(function (x) { if (x.t === i && fin(x.r[9])) { tm += x.r[4]; tf += x.r[9]; ta += x.r[10]; } });
      onM += tm; onF += tf; onA += ta;
      offM += Math.max(0, t.games * 90 - tm); offF += Math.max(0, t.gf - tf); offA += Math.max(0, t.ga - ta);
    });
    if (roleOnly) rows.forEach(function (x) { if (fin(x.r[9])) { onM += x.r[4]; onF += x.r[9]; onA += x.r[10]; } });
    var on90 = onM >= 90 ? (onF - onA) / onM * 90 : null, off90 = offM >= 270 ? (offF - offA) / offM * 90 : null;
    var xw = 0, xs = 0, xt = 0, xn = 0;
    rows.forEach(function (x) { if (fin(x.r[11]) && fin(x.r[12])) { xw += x.r[4]; xs += (x.r[11] - x.r[12]) * x.r[4]; } });
    g.teams.forEach(function (t, i) {
      var w = rows.filter(function (x) { return x.t === i; }).reduce(function (a, x) { return a + x.r[4]; }, 0);
      if (fin(t.xgd) && w) { xt += t.xgd * w; xn += w; }
    });
    var xOn = xw ? xs / xw : null, xTeam = xn ? xt / xn : null;
    function kpi(k, v, sub, title) { return '<div class="kpi"' + (title ? ' title="' + esc(title) + '"' : '') + '><div class="k">' + k + '</div><div class="v">' + v + '</div><div class="s">' + sub + '</div></div>'; }
    var h = '<div class="kpis games-kpis">' +
      kpi('Jogos', rows.length, starts + ' como titular · ' + NF[0].format(all.mins) + ' min') +
      kpi('Forma (últimos 5)', fin(lastAvg) ? NF[2].format(lastAvg) : '—', 'nota média · temporada ' + (fin(all.rating) ? NF[2].format(all.rating) : '—'),
          'Nota média da API nos 5 jogos mais recentes com nota, contra a média da temporada') +
      kpi('Regularidade', fin(sd) ? '± ' + NF[2].format(sd) : '—', fin(hi) ? NF[0].format(hi * 100) + '% dos jogos com nota 7+' : 'poucos jogos com nota',
          'Desvio padrão da nota jogo a jogo: quanto menor, mais constante') +
      kpi('Saldo com ele em campo', fin(on90) ? sgn(on90) + ' /90' : '—', roleOnly ? 'nos jogos como ' + esc((ROLE[p.group] || p.group).toLowerCase()) : 'sem ele: ' + (fin(off90) ? sgn(off90) + ' /90' : 'poucos minutos'),
          'Gols do time menos gols sofridos, por 90 minutos, com ele em campo e com ele fora (no banco, sem ser relacionado ou de fora do jogo)') +
      kpi('xG do time nos jogos dele', fin(xOn) ? sgn(xOn) + ' /jogo' : '—', 'média do time: ' + (fin(xTeam) ? sgn(xTeam) + ' /jogo' : '—'),
          'Saldo de xG do time por partida nos jogos em que ele entrou (peso = minutos dele), contra a média do time na temporada') +
      '</div>';
    h += '<div class="chart games" id="pGamesChart"></div>';
    var splits = [['Casa', rows.filter(function (x) { return x.r[2] === 1; })], ['Fora', rows.filter(function (x) { return x.r[2] === 0; })]]
      .concat([1, 2, 3].map(function (t) { return [(narrow() ? 'vs ' + ['', 'cima', 'meio', 'baixo'][t] : 'Contra o ' + TIER[t].toLowerCase()), rows.filter(function (x) { return x.r[3] === t; })]; }));
    var sm = narrow();
    h += '<div class="table-wrap"><table class="rank splits"><thead><tr><th class="l">Recorte</th><th>Jogos</th><th>Min</th><th>Nota</th><th title="Gols + assistências por 90 min">G+A' + (sm ? '' : ' /90') + '</th><th title="Saldo de gols do time por 90 min com ele em campo">' + (sm ? 'Saldo' : 'Saldo em campo /90') + '</th></tr></thead><tbody>' +
      splits.filter(function (sp) { return sp[1].length; }).map(function (sp) {
        var x = gameSplit(sp[1]);
        return '<tr><td class="l">' + sp[0] + '</td><td>' + x.n + '</td><td>' + NF[0].format(x.mins) + '</td><td>' + (fin(x.rating) ? NF[2].format(x.rating) : '—') +
          '</td><td>' + (fin(x.ga90) ? NF[2].format(x.ga90) : '—') + '</td><td>' + (fin(x.on90) ? sgn(x.on90) : '—') + '</td></tr>';
      }).join('') + '</tbody></table></div>';
    el.innerHTML = h;
    gamesChart(p, rows, all.rating);
    $('pGamesLegend').innerHTML = '<span><i style="background:var(--s1)"></i>Nota no jogo (titular)</span><span><i style="background:var(--s1);opacity:.4"></i>Entrou do banco</span>' +
      '<span><i class="ln" style="border-top-color:var(--s2)"></i>Média dos últimos 5</span>';
    $('pGamesNote').textContent = 'Terços: posição do adversário na tabela final da competição (pontos por jogo). Saldo em campo: a API dá os minutos jogados, não a hora da troca, ' +
      'então o titular conta do início até os minutos jogados e o reserva dos (90 − minutos) até o fim; expulsões e lesões no meio do jogo bagunçam um pouco a conta. ' +
      'O xG só existe por partida inteira, então não dá para separar o xG com ele em campo: o card mostra o xG do time nos jogos em que ele entrou.';
  }
  function gamesChart(p, rows, avg) {
    var el = $('pGamesChart'); if (!el) return;
    var W = Math.max(320, el.clientWidth || 700), H = 190, m = { l: 30, r: 10, t: 14, b: 22 }, iw = W - m.l - m.r, ih = H - m.t - m.b;
    var lo = 4, hi = 10, n = rows.length, step = iw / Math.max(n, 1), bw = Math.max(2, Math.min(18, step - 2));
    var sy = function (v) { return m.t + (1 - (Math.max(lo, Math.min(hi, v)) - lo) / (hi - lo)) * ih; };
    var s = '<svg viewBox="0 0 ' + W + ' ' + H + '" role="img" aria-label="Nota jogo a jogo de ' + esc(p.name) + '">';
    [4, 6, 8, 10].forEach(function (v) { s += '<line class="gl" x1="' + m.l + '" x2="' + (W - m.r) + '" y1="' + sy(v) + '" y2="' + sy(v) + '"/><text x="' + (m.l - 6) + '" y="' + (sy(v) + 4) + '" text-anchor="end">' + v + '</text>'; });
    if (fin(avg)) s += '<line class="gl" stroke-dasharray="3 3" x1="' + m.l + '" x2="' + (W - m.r) + '" y1="' + sy(avg).toFixed(1) + '" y2="' + sy(avg).toFixed(1) + '"/>';
    var path = '', win = [];
    rows.forEach(function (x, i) {
      var r = x.r, cx = m.l + step * (i + 0.5);
      if (fin(r[6])) {
        var y = sy(r[6]);
        s += '<rect class="gbar" x="' + (cx - bw / 2).toFixed(1) + '" y="' + y.toFixed(1) + '" width="' + bw.toFixed(1) + '" height="' + Math.max(1, sy(lo) - y).toFixed(1) + '" rx="' + Math.min(4, bw / 2).toFixed(1) + '"' + (r[5] ? '' : ' opacity=".4"') + '/>';
        win.push(r[6]); if (win.length > 5) win.shift();
        var mv = win.reduce(function (a, b) { return a + b; }, 0) / win.length;
        path += (path ? 'L' : 'M') + cx.toFixed(1) + ' ' + sy(mv).toFixed(1);
      }
      s += '<rect class="hit" data-g="' + i + '" x="' + (cx - step / 2).toFixed(1) + '" y="' + m.t + '" width="' + step.toFixed(1) + '" height="' + ih + '"/>';
    });
    if (path) s += '<path class="gform" d="' + path + '"/>';
    var first = rows[0] && rows[0].r[0], lastD = rows[n - 1] && rows[n - 1].r[0];
    if (first) s += '<text x="' + m.l + '" y="' + (H - 6) + '">' + first.slice(8, 10) + '/' + first.slice(5, 7) + '</text>';
    if (lastD && n > 1) s += '<text x="' + (W - m.r) + '" y="' + (H - 6) + '" text-anchor="end">' + lastD.slice(8, 10) + '/' + lastD.slice(5, 7) + '</text>';
    el.innerHTML = s + '</svg>';
    el._rows = rows;
  }
  function gameTip(x) {
    var r = x.r, res = r[13] > r[14] ? 'V' : r[13] < r[14] ? 'D' : 'E';
    var d = r[0] ? r[0].slice(8, 10) + '/' + r[0].slice(5, 7) + '/' + r[0].slice(0, 4) : '';
    return '<b>' + esc(d) + '</b> · ' + (r[2] ? 'em casa' : 'fora') + ' contra ' + esc(r[1] || '?') + (r[3] ? ' <span class="m">(' + TIER[r[3]].toLowerCase() + ')</span>' : '') +
      '<br>' + res + ' ' + r[13] + '×' + r[14] + ' · ' + r[4] + ' min ' + (r[5] ? 'como titular' : 'saindo do banco') +
      '<br>Nota <b>' + (fin(r[6]) ? NF[1].format(r[6]) : '—') + '</b>' + (r[7] ? ' · ' + r[7] + ' gol' + (r[7] > 1 ? 's' : '') : '') + (r[8] ? ' · ' + r[8] + ' assist.' : '') +
      (fin(r[9]) ? '<br>Com ele em campo: ' + r[9] + '×' + r[10] : '') +
      (fin(r[11]) && fin(r[12]) ? '<br><span class="m">xG do jogo ' + NF[2].format(r[11]) + ' × ' + NF[2].format(r[12]) + '</span>' : '');
  }

  // ---------- validação preditiva: o score de um ano prevê o seguinte? ----------
  function renderPredictive() {
    var v = (D.predictive || []).filter(function (x) { return fin(x.value); });
    $('predCard').hidden = !v.length;
    if (!v.length) return;
    function bar(label, val, main, n) {
      return '<div class="bar-row"><span>' + esc(label) + (n ? ' <small>(' + NF[0].format(n) + ')</small>' : '') + '</span><span class="track">' + (fin(val) ? '<i class="fill" style="width:' + (100 * Math.max(0, val)).toFixed(0) +
        '%;background:' + (main ? 'var(--s1)' : 'var(--neutral)') + '"></i>' : '') + '</span><span class="num"><b>' + (fin(val) ? NF[2].format(val) : '—') + '</b></span></div>';
    }
    var by = {}; v.forEach(function (x) { by[x.key] = x; });
    var h = '';
    var a = by.ano_a_ano;
    if (a) h += '<h3 class="sub">Mesmo jogador, ano t × ano t+1</h3>' + bar('Score mundo', a.value, true, a.n) +
      (a.extra && fin(a.extra.score_liga) ? bar('Score liga', a.extra.score_liga, false) : '') + bar(a.baselineLabel.replace(', t × t+1', ''), a.baseline, false, a.extra && a.extra.n_rating);
    var nv = by.nivel;
    if (nv) {
      var nx = nv.extra || {};
      h += '<h3 class="sub">Nível: as três últimas temporadas prevendo a seguinte</h3>' + bar('Nível (o score de agora)', nv.value, true, nv.n) + bar(nv.baselineLabel, nv.baseline, false) +
        '<p class="hint">Correlação com o desempenho da temporada seguinte (desvios-padrão no mundo), de quem jogou 900+ minutos nela. ' +
        'O nível junta até três temporadas, com peso minutos/900 × ' + NF[2].format(nx.decay) + ' por ano para trás, puxadas para a média da liga e função com peso ' + NF[2].format(nx.k) +
        ' (os dois escolhidos por essa previsão). Desconta a força dos adversários enfrentados (' + (nx.beta < 0 ? NF[2].format(nx.beta) + ' σ por desvio de força acima da média da liga' : 'sem efeito medido') + ') e a variação típica da idade.</p>';
    }
    var t = by.trocou_liga;
    if (t) {
      h += '<h3 class="sub">Quem trocou de liga</h3>' + bar('Score mundo', t.value, true, t.n) + bar('Score liga', t.baseline, false);
      var G = [['subiu', 'Foi para liga mais forte'], ['mesmo_nivel', 'Liga de nível parecido'], ['desceu', 'Foi para liga mais fraca'], ['ficou', 'Ficou na mesma liga']]
        .filter(function (g) { return t.extra && t.extra[g[0]]; });
      if (G.length) h += '<div class="table-wrap"><table class="rank splits"><thead><tr><th class="l">De um ano para o outro</th><th>Jogadores</th><th title="Variação média do score dentro da liga">Δ score liga</th><th title="Variação média do score mundo, ajustado ao nível de cada liga">Δ score mundo</th></tr></thead><tbody>' +
        G.map(function (g) { var x = t.extra[g[0]]; return '<tr><td class="l">' + g[1] + '</td><td>' + x.n + '</td><td>' + sgn(x.delta_liga, 1) + '</td><td>' + sgn(x.delta_mundo, 1) + '</td></tr>'; }).join('') + '</tbody></table></div>';
    }
    var tm = by.times;
    if (tm) h += '<h3 class="sub">Times: elenco do ano seguinte avaliado pelo score do ano anterior</h3>' + bar('Score do elenco (todos os times)', tm.value, true, tm.n) +
      (tm.extra && fin(tm.extra.score_no_mesmo_grupo) ? bar('Score do elenco (times com saldo do ano anterior)', tm.extra.score_no_mesmo_grupo, true, tm.extra.n_comparavel) : '') +
      bar(tm.baselineLabel, tm.baseline, false, tm.extra && tm.extra.n_comparavel);
    var pm = by.poucos_minutos;
    if (pm && pm.extra) {
      var F = [['180-449', D.settings.scoreMinMinutes + ' a 449 min (amostra pequena)'], ['450-899', '450 a 899 min'], ['900+', '900 min ou mais']]
        .filter(function (f) { return pm.extra[f[0]]; });
      h += '<h3 class="sub">Score de quem jogou pouco está inflado?</h3><div class="table-wrap"><table class="rank splits"><thead><tr><th class="l">Minutos no ano t</th><th>Jogadores</th><th>Score médio em t</th><th title="Média de (score em t+1 − score em t), na mesma competição, para quem jogou 900+ min em t+1">Variação em t+1</th></tr></thead><tbody>' +
        F.map(function (f) { var x = pm.extra[f[0]]; return '<tr><td class="l">' + f[1] + '</td><td>' + x.n + '</td><td>' + NF[1].format(x.media) + '</td><td>' + sgn(x.queda, 1) + '</td></tr>'; }).join('') + '</tbody></table></div>';
    }
    var fm = by.funcao_mista;
    if (fm && fm.extra) {
      var e = fm.extra;
      h += '<h3 class="sub">Quem jogou em mais de uma função: score combinado × score de uma função só</h3>' +
        '<div class="table-wrap"><table class="rank splits"><thead><tr><th class="l">Score no ano t</th><th title="Correlação com o score de uma função só no ano t+1">Prevê o de uma função</th><th title="Correlação com o score combinado no ano t+1">Prevê o combinado</th></tr></thead><tbody>' +
        '<tr><td class="l">Combinado pela função de cada jogo</td><td>' + (fin(e.combinado_alvo_uma) ? NF[2].format(e.combinado_alvo_uma) : '—') + '</td><td>' + (fin(e.combinado_alvo_combinado) ? NF[2].format(e.combinado_alvo_combinado) : '—') + '</td></tr>' +
        '<tr><td class="l">Uma função só (a principal)</td><td>' + (fin(e.uma_funcao_alvo_uma) ? NF[2].format(e.uma_funcao_alvo_uma) : '—') + '</td><td>' + (fin(e.uma_funcao_alvo_combinado) ? NF[2].format(e.uma_funcao_alvo_combinado) : '—') + '</td></tr>' +
        '</tbody></table></div><p class="hint">' + NF[0].format(e.n_mista) + ' pares de temporadas de jogadores que fizeram ' + D.settings.minMinutes + '+ min nos dois anos e jogaram em mais de uma função no ano t. ' +
        (e.ligado ? 'O combinado previu o ano seguinte pelo menos tão bem nos dois alvos, então é o score que vale.' : 'O combinado não previu o ano seguinte tão bem, então o score que vale continua o de uma função só.') + '</p>';
    }
    var cb = by.custo_beneficio;
    if (cb && cb.extra && cb.extra.mediana_por_quinto_de_preco) {
      var Q = ['20% mais baratos', '2º quinto', '3º quinto', '4º quinto', '20% mais caros'];
      h += '<h3 class="sub">Custo-benefício: a régua pende para o caro ou para o barato?</h3><div class="table-wrap"><table class="rank splits"><thead><tr><th class="l">Faixa de preço (dentro de cada liga)</th>' +
        '<th title="Mediana do percentil de produção pelo preço">Produção pelo preço (mediana)</th><th title="Mediana da razão antiga, valor pela produção ÷ valor de mercado">Razão antiga (mediana)</th></tr></thead><tbody>' +
        Q.map(function (q, i) { var o = cb.extra.razao_antiga_por_quinto && cb.extra.razao_antiga_por_quinto[i]; return '<tr><td class="l">' + q + '</td><td>' + NF[0].format(cb.extra.mediana_por_quinto_de_preco[i]) + '</td><td>' + (fin(o) ? NF[1].format(o) + '×' : '—') + '</td></tr>'; }).join('') +
        '</tbody></table></div><p class="hint">' + NF[0].format(cb.n) + ' temporadas com ' + D.settings.minMinutes + '+ min e valor de mercado. Uma régua justa fica perto de 50 em todas as faixas; a razão antiga caía junto com o preço. ' +
        'Correlação com o ln(valor): ' + NF[2].format(cb.value) + ' na régua nova, ' + (fin(cb.baseline) ? NF[2].format(cb.baseline) : '—') + ' na antiga.</p>';
    }
    var es = by.estilo;
    if (es && es.extra && es.extra.roles) {
      var R = es.extra.roles, rows = [];
      Object.keys(R).forEach(function (role) {
        var x = R[role];
        rows.push('<tr><td class="l"><b>' + esc(GROUPS[role] || role) + '</b>: com todas</td><td>' + NF[2].format(x.com_todas.time) + '</td><td>' + NF[2].format(x.com_todas.estabilidade) + '</td><td></td></tr>');
        Object.keys(x.sem_cada).forEach(function (m) {
          var y = x.sem_cada[m], out = x.fora.indexOf(m) >= 0;
          rows.push('<tr><td class="l">sem ' + esc(MET[m] ? MET[m].label : m) + '</td><td>' + (fin(y.time) ? NF[2].format(y.time) : '—') + '</td><td>' + (fin(y.estabilidade) ? NF[2].format(y.estabilidade) : '—') + '</td><td>' + (out ? 'saiu do score' : 'ficou') + '</td></tr>');
        });
      });
      h += '<h3 class="sub">Métricas de estilo no score de volante e meia central</h3><div class="table-wrap"><table class="rank splits"><thead><tr><th class="l">Pesos</th>' +
        '<th title="Correlação entre o score médio dos jogadores da função no time e o saldo de gols do time, na temporada de teste (fora do ajuste)">Acompanha o saldo do time</th>' +
        '<th title="Correlação do score do mesmo jogador, na mesma função, de um ano para o outro">Estável de um ano para o outro</th><th>Decisão</th></tr></thead><tbody>' + rows.join('') + '</tbody></table></div>' +
        '<p class="hint">Duelos, dribles e faltas sofridas podem medir estilo, não rendimento: quem organiza e solta a bola rápido quase não entra em duelo. Cada uma sai do score se, sem ela, o score da função continua acompanhando o saldo de gols do time em ' + es.extra.test_season +
        ' (temporada fora do ajuste) e continua estável de um ano para o outro, com folga de 0,005. As que saem seguem visíveis nas métricas e nas skills; só deixam de pesar no score. O teste roda de novo a cada carga.</p>';
    }
    var av = by.avancadas;
    if (av && av.extra && av.extra.roles) {
      var A = av.extra.roles, alvo = ((A.cb || A[Object.keys(A)[0]]) || {}).alvo || 'saldo de gols', arows = [], f2 = function (v) { return fin(v) ? NF[2].format(v) : '—'; }, hasNext = false;
      Object.keys(A).forEach(function (role) { if (A[role].times_seguinte) hasNext = true; });
      Object.keys(A).forEach(function (role) {
        var x = A[role];
        arows.push('<tr><td class="l"><b>' + esc(GROUPS[role] || role) + '</b>: sem as novas</td><td>' + f2(x.sem.time) + '</td>' + (hasNext ? '<td>' + f2(x.sem.seguinte) + '</td>' : '') + '<td></td><td></td><td></td></tr>');
        Object.keys(x.com_cada).sort(function (a, b) { return (x.com_cada[b].time || -9) - (x.com_cada[a].time || -9); }).forEach(function (m) {
          var y = x.com_cada[m], inn = x.entram.indexOf(m) >= 0;
          arows.push('<tr><td class="l">+ ' + esc(MET[m] ? MET[m].label : m) + '</td><td>' + f2(y.time) + '</td>' + (hasNext ? '<td>' + f2(y.seguinte) + '</td>' : '') +
            '<td>' + f2(y.estab) + ' <small class="dim">sem: ' + f2(y.estab_sem) + '</small></td>' +
            '<td>' + (y.pares_mudou >= 20 ? f2(y.estab_mudou) + ' <small class="dim">sem: ' + f2(y.estab_mudou_sem) + ' · ' + y.pares_mudou + '</small>' : '<span class="dim">poucos</span>') + '</td>' +
            '<td>' + (inn ? '<b>entrou</b>' : 'ficou fora') + '</td></tr>');
        });
        Object.keys(x.quase_iguais || {}).forEach(function (m) {
          var o = x.quase_iguais[m];
          arows.push('<tr><td class="l">+ ' + esc(MET[m] ? MET[m].label : m) + '</td><td colspan="' + (hasNext ? 4 : 3) + '" class="dim">quase igual a ' + esc(MET[o] ? MET[o].label : o) + ', que já pesa</td><td>ficou fora</td></tr>');
        });
        if (x.entram.length > 1) arows.push('<tr><td class="l">com as ' + x.entram.length + ' que entraram</td><td>' + f2(x.com_as_que_entraram.time) + '</td>' + (hasNext ? '<td>' + f2(x.com_as_que_entraram.seguinte) + '</td>' : '') + '<td></td><td></td><td></td></tr>');
      });
      h += '<h3 class="sub">Métricas da PitchAPI no score</h3><div class="table-wrap"><table class="rank splits"><thead><tr><th class="l">Pesos</th>' +
        '<th title="Correlação entre o score médio dos jogadores da função no time e o ' + alvo + ' do time, na temporada de teste">Acompanha o ' + alvo + ' (' + av.extra.test_season + ')</th>' +
        (hasNext ? '<th title="O mesmo, na temporada seguinte (confirmação)">Confirmação (' + (av.extra.test_season + 1) + ')</th>' : '') +
        '<th title="Correlação do score do mesmo jogador, na mesma função, de um ano para o outro, com a métrica e sem ela (mesmos pares)">Estável de um ano para o outro</th>' +
        '<th title="O mesmo, só entre quem trocou de time: o que se repete aí é do jogador, não do time (depois do · quantos pares)">Estável trocando de time</th><th>Decisão</th></tr></thead><tbody>' + arows.join('') + '</tbody></table></div>' +
        '<p class="hint">Cada métrica da PitchAPI entra no score de uma função com o peso médio das métricas dela, sem ajuste nenhum nos dados de teste. Fica se o score da função passa a acompanhar melhor o ' + alvo + ' do time (por jogo, padronizado na liga' + (alvo === 'saldo de xG' ? '; o xG tem menos sorte que o placar. Goleiro fica com o saldo de gols, porque o xG não enxerga as defesas' : '') + ') em ' + av.extra.test_season +
        ' (+0,01 ou mais), também na temporada seguinte (+0,005 ou mais), não fica menos estável e não fica menos estável entre quem trocou de time (se forem 20+ pares). ' +
        'Métrica quase igual (correlação de 0,85 ou mais) a uma que já pesa na função também não entra, para não contar a mesma coisa duas vezes. ' +
        'O xG na construção não concorre: ele soma o xG das jogadas do time em que o jogador tocou, então mede o ataque do time tanto quanto o jogador e acompanharia o saldo de gols por construção. A melhor entra primeiro e as outras são testadas de novo em cima dela. O plano grátis da PitchAPI cobre só duas temporadas, então o teste tem pouca história; ele roda de novo a cada carga.</p>';
    }
    $('pred').innerHTML = h;
    $('predHint').textContent = 'Correlação (0 = nenhuma, 1 = perfeita) entre uma temporada e a seguinte; entre parênteses, quantos pares entraram. Jogadores: só quem tem ' +
      D.settings.minMinutes + '+ min nos dois anos, sem goleiros. Se o score mede habilidade, ele se repete de um ano para o outro mais que a nota da API, que carrega sorte e resultado. ' +
      'Quem sobe de liga deve cair no score da liga (a concorrência ficou mais forte) bem mais que no score mundo, que já desconta o nível. ' +
      'Times: o elenco do ano seguinte, pesado pelos minutos que cada um jogou nele, avaliado pelo score que cada jogador teve no ano anterior (precisa cobrir metade dos minutos), contra o saldo de gols por jogo padronizado dentro da liga. ' +
      'A comparação é o saldo do próprio time no ano anterior. Os pesos do score foram ajustados com saldos de anos passados, então há um pouco de vazamento: leia como indício, não como prova. ' +
      'Amostra pequena: mesmo jogador e competição; se o score de quem jogou pouco estivesse inflado, ele cairia bem mais no ano seguinte que o de quem jogou muito. ' +
      'O nível das ligas entra no score com ' + NF[0].format(100 * (D.settings.levelScale == null ? 1 : D.settings.levelScale)) + '% da diferença de produção medida, a parte que faz o score mundo de quem troca de liga não mudar só por causa da troca.';
  }

  // validação dos pesos: correlação entre o score médio do elenco e o saldo de gols por jogo, numa temporada fora do ajuste
  function renderValidation() {
    var v = (D.validation || []).filter(function (x) { return fin(x.corr); });
    $('validCard').hidden = !v.length;
    if (!v.length) return;
    var max = Math.max.apply(null, v.map(function (x) { return Math.abs(x.corr); }).concat([0.5]));
    $('valid').innerHTML = v.map(function (x) {
      var main = x.variant === 'ajustado';
      return '<div class="bar-row"><span>' + esc(x.label) + '</span><span class="track"><i class="fill" style="width:' + (100 * Math.max(0, x.corr) / max).toFixed(0) +
        '%;background:' + (main ? 'var(--s1)' : 'var(--neutral)') + '"></i></span><span class="num"><b>' + NF[2].format(x.corr) + '</b></span></div>';
    }).join('');
    var t = v[0];
    $('validHint').textContent = 'Correlação (0 = nenhuma, 1 = perfeita) entre o score médio do elenco, ponderado por minutos, e o saldo de gols por jogo do time ' +
      '(padronizado dentro da liga), em ' + t.test + ', com ' + t.teams + ' times. Os pesos ajustados foram calculados só com ' + t.train +
      ', então ' + t.test + ' é um teste fora da amostra. Os pesos em uso hoje são os ajustados, recalculados com todas as temporadas completas.';
  }

  function render() {
    slice();
    renderControls();
    renderValidation();
    renderPredictive();
    renderKpis();
    renderScatter();
    renderCompare();
    renderSimilar();
    renderTable();
    renderTeam();
    save();
  }

  function fail(text) { var m = $('msg'); m.hidden = false; m.textContent = text; $('subtitle').textContent = 'Sem dados'; }

  fetch('data.json', { cache: 'no-cache' }).then(function (r) {
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return r.json();
  }).then(function (data) {
    D = unpack(data);
    D.players.forEach(function (p) { if (p.photo && !PHOTOS[p.id]) PHOTOS[p.id] = p.photo; });
    D.metrics.forEach(function (m) { MET[m.key] = m; });
    // nomes sem ambiguidade (a API chama de "Serie A" tanto o Brasileirão quanto o italiano)
    var NAMES = { '71': 'Brasileirão Série A', '72': 'Brasileirão Série B', '135': 'Serie A (Itália)' };
    D.competitions.forEach(function (c) { if (NAMES[c.ext]) c.name = NAMES[c.ext]; });
    if (D.sample) { var m = $('msg'); m.hidden = false; m.textContent = 'Dados de exemplo inventados, só para mostrar a página. Os números reais aparecem depois da primeira carga da API.'; }
    if (!D.competitions.length) return fail('O banco ainda não tem jogadores. Rode `python -m moneyball ingest` e depois `python -m moneyball export`.');
    if (!D.competitions.some(function (c) { return c.id + '|' + c.season === ui.comp; })) { var d0 = D.competitions.filter(function (c) { return c.ext === '71'; })[0] || D.competitions[0]; ui.comp = d0.id + '|' + d0.season; }
    bind();
    bindProfile();
    render();
    route();
  }).catch(function (e) {
    fail('Não consegui ler data.json (' + e.message + '). Gere com `python -m moneyball export` e abra a página por um servidor (`python -m moneyball serve`), não direto do disco.');
  });
})();
