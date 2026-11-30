'use strict';
/* arrhub insights: languages, trending (Discover), shows, traffic charts, self-healing panel, home layout, bottom nav. */

/* ------------------------------------------------------------ languages */

const LG = { lang: remember('lg-lang') || null, what: remember('lg-what') || 'audio', kind: remember('lg-kind') || 'movies', data: null };

function mountLanguages(root) {
  fill(root, h('div', { id: 'lg-ctrl', class: 'toolbar' }), h('div', { id: 'lg', class: 'view' }, empty('Reading every file’s audio and subtitle tracks…', 'hourglass_empty')));
}

function lgLanguages(d) {
  const count = new Map();
  for (const m of d.movies) for (const l of [...m.audio, ...m.subs]) count.set(l, (count.get(l) || 0) + 1);
  for (const s of d.series) for (const f of s.files) for (const l of [...f.audio, ...f.subs]) count.set(l, (count.get(l) || 0) + 1);
  return [...count.entries()].sort((a, b) => b[1] - a[1]).map(([l]) => l);
}

function renderLanguages(d) {
  LG.data = d;
  const langs = lgLanguages(d);
  if (!LG.lang || !langs.includes(LG.lang)) LG.lang = langs.includes('German') ? 'German' : langs[0] || 'English';
  const pick = h('select', { 'aria-label': 'Language', onchange: (e) => { LG.lang = e.target.value; remember('lg-lang', LG.lang); drawLanguages(); } },
    langs.map((l) => h('option', { value: l, selected: l === LG.lang }, l)));
  fill($('#lg-ctrl'),
    h('label', { class: 'field inline' }, ic('language'), pick),
    chipGroup([['audio', 'Audio'], ['subs', 'Subtitles']], LG.what, (v) => { LG.what = v; remember('lg-what', v); drawLanguages(); }),
    chipGroup([['movies', 'Movies'], ['series', 'Shows']], LG.kind, (v) => { LG.kind = v; remember('lg-kind', v); drawLanguages(); }));
  drawLanguages();
}

function drawLanguages() {
  const d = LG.data;
  if (!d || !$('#lg')) return;
  const L = LG.lang;
  const has = (x) => (LG.what === 'audio' ? x.audio : x.subs).includes(L);
  const what = LG.what === 'audio' ? 'audio' : 'subtitles';
  const eps = d.series.flatMap((s) => s.files);
  const out = Object.entries(d.errors || {}).map(([k, e]) => errBox(k, { error: e }));
  const pct = (a, b) => (b ? `${Math.round((a / b) * 100)}%` : '–');
  const mAudio = d.movies.filter((m) => m.audio.includes(L)).length;
  const mSubs = d.movies.filter((m) => m.subs.includes(L)).length;
  const eAudio = eps.filter((f) => f.audio.includes(L)).length;
  const eSubs = eps.filter((f) => f.subs.includes(L)).length;
  const guessed = d.movies.filter((m) => m.guessed).length + eps.filter((f) => f.guessed).length;
  out.push(h('div', { class: 'grid stats' },
    stat('movie', `${fmt.num(mAudio)} · ${pct(mAudio, d.movies.length)}`, `Movies with ${L} audio`),
    stat('subtitles', `${fmt.num(mSubs)} · ${pct(mSubs, d.movies.length)}`, `Movies with ${L} subtitles`),
    stat('tv', `${fmt.num(eAudio)} · ${pct(eAudio, eps.length)}`, `Episodes with ${L} audio`),
    stat('subtitles', `${fmt.num(eSubs)} · ${pct(eSubs, eps.length)}`, `Episodes with ${L} subtitles`)));
  if (guessed) {
    out.push(h('div', { class: 'muted' }, `${fmt.num(guessed)} files don’t name their audio language; for those the language comes from the release name.`));
  }
  const langs = (arr) => (arr.length ? arr.join(', ') : '–');
  if (LG.kind === 'movies') {
    const miss = d.movies.filter((m) => !has(m));
    out.push(section(`Movies without ${L} ${what}`, miss.length ? table(['Movie', 'Audio', 'Subtitles'], miss.map((m) => h('tr', {
      class: 'clickable', tabindex: '0', onclick: () => openItem('radarr', m.id),
    }, nameCell(m.title, m.year ? String(m.year) : null), h('td', null, langs(m.audio) + (m.guessed ? ' (from name)' : '')), h('td', null, langs(m.subs)))))
      : empty(`Every movie has ${L} ${what}.`, 'check_circle'), { count: miss.length }));
  } else {
    const rows = d.series.map((s) => ({ s, miss: s.files.filter((f) => !has(f)) })).filter((r) => r.miss.length)
      .sort((a, b) => b.miss.length - a.miss.length);
    out.push(section(`Shows with episodes without ${L} ${what}`, rows.length ? table(['Show', 'Episodes without', 'Audio found', 'Subtitles found'], rows.map(({ s, miss }) => {
      const all = (key) => [...new Set(s.files.flatMap((f) => f[key]))];
      return h('tr', { class: 'clickable', tabindex: '0', onclick: () => showLangEpisodes(s, miss, what) },
        nameCell(s.title, s.year ? String(s.year) : null),
        h('td', { class: 'num' }, `${miss.length} of ${s.files.length}`),
        h('td', null, langs(all('audio'))), h('td', null, langs(all('subs'))));
    })) : empty(`Every episode has ${L} ${what}.`, 'check_circle'), { count: rows.length }));
  }
  fill($('#lg'), out);
}

function showLangEpisodes(s, miss, what) {
  openDialog({
    title: `${s.title}: without ${LG.lang} ${what}`,
    body: [table(['Episode', 'Audio', 'Subtitles'], miss.map((f) => h('tr', null, h('td', { class: 'num' }, f.code),
      h('td', null, f.audio.join(', ') || '–'), h('td', null, f.subs.join(', ') || '–')))),
    h('div', null, button('Open show', () => openItem('sonarr', s.id), 'text small', 'open_in_new'))],
    buttons: [{ label: 'Close' }],
  });
}

/* ------------------------------------------------------------ trending (Discover, empty search) */

async function requestTrending(x, btn) {
  const ok = await openDialog({
    title: x.title,
    body: [h('div', { class: 'meta' }, [x.year, x.kind === 'movie' ? 'Movie' : 'Show', x.vote ? `★ ${x.vote}` : null].filter(Boolean).map((m) => h('span', null, String(m)))),
      h('p', { class: 'overview' }, x.overview || 'No description available.'),
      h('div', { class: 'muted' }, x.kind === 'tv' ? 'Requests all seasons through Seerr; Sonarr then searches for them.' : 'Requests it through Seerr; Radarr then searches for it.')],
    buttons: [{ label: 'Cancel' }, { label: 'Request', cls: 'primary', value: () => true }],
  });
  if (!ok) return;
  const r = await act('/api/trending/request', { kind: x.kind, tmdb: x.tmdb }, `Requested ${x.title}`, btn);
  if (r) { x.requested = true; renderTrending(DT.data); }
}

const DT = { data: null };

function renderTrending(d) {
  DT.data = d;
  const host = $('#results');
  if (!host || !d) return;
  fill(host, d.lists.map((l) => {
    if (l.error) return errBox(l.title, l);
    const items = l.items.filter((x) => !x.requested);
    return section(l.title, items.length ? scroller(items.map((x) => card({
      title: x.title, poster: x.poster, icon: x.kind === 'movie' ? 'movie' : 'tv',
      sub: [x.year, x.kind === 'movie' ? 'Movie' : 'Show', x.vote ? `★ ${x.vote}` : null].filter(Boolean).join(' · '),
      center: { icon: 'add', label: `Request ${x.title}`, onclick: (b) => requestTrending(x, b) },
      onclick: () => requestTrending(x),
    }))) : empty('You already have everything here.', 'done_all'), { count: items.length });
  }), h('div', { class: 'muted' }, 'Only titles you don’t have and haven’t requested yet. From Seerr (TMDB).'));
}

/* ------------------------------------------------------------ shows */

function renderShows(d) {
  if (isErr(d)) return [errBox('Shows', d)];
  const when = (iso) => (iso ? fmt.day(iso) : null);
  const row = (title, list, sub, icon, emptyText) => section(title, list.length ? scroller(list.map((s) => card({
    title: s.title, poster: s.poster, icon: 'tv', sub: sub(s), onclick: () => openItem('sonarr', s.id),
    indicator: s.new ? { icon: 'new_releases', cls: 'info', title: 'New show' } : null,
  }))) : empty(emptyText, icon), { count: list.length });
  return [
    row('Season premieres coming', d.premieres, (s) => `${s.new ? 'Series premiere' : `Season ${s.season}`} · ${when(s.date)}`, 'event', 'No premieres announced in the next year.'),
    row('Just started', d.started, (s) => `${s.new ? 'Series premiere' : `Season ${s.season}`} · ${when(s.date)}`, 'new_releases', 'No season started in the last 30 days.'),
    row('Airing in the next 30 days', d.airing, (s) => `Next episode ${when(s.date)}`, 'calendar_month', 'Nothing else airing soon.'),
    row('Waiting for a new season', d.returning, (s) => [s.network, s.date ? `last aired ${fmt.date(s.date)}` : null].filter(Boolean).join(' · '), 'schedule', 'No shows waiting.'),
    row('Ended in the last year', d.ended, (s) => `Ended ${fmt.date(s.date)}`, 'event_busy', 'No show ended in the last year.'),
    h('div', { class: 'muted' }, 'From Sonarr. Ended means the network finished or cancelled it; Sonarr does not tell which.'),
  ];
}

/* ------------------------------------------------------------ charts (SVG, hover tooltip, table view) */

const SVG_NS = 'http://www.w3.org/2000/svg';
function svg(tag, attrs, ...kids) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v != null) el.setAttribute(k, v);
  for (const k of kids.flat()) if (k != null) el.append(k);
  return el;
}

/** Bar with rounded top corners (4px), flat on the baseline. */
function barPath(x, y, w, hgt, r) {
  r = Math.min(r, w / 2, hgt);
  return `M${x},${y + hgt}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + hgt}Z`;
}

function niceMax(v) {
  if (v <= 0) return 1;
  const p = 10 ** Math.floor(Math.log10(v));
  return [1, 2, 2.5, 5, 10].map((m) => m * p).find((m) => m >= v);
}

function chartTip(host) {
  const tip = h('div', { class: 'chart-tip', role: 'status', hidden: true });
  host.append(tip);
  return {
    show(x, lines) {
      fill(tip, lines.map((l) => h('div', { class: l.head ? 'tip-head' : 'tip-row' }, l.sw ? h('i', { class: 'sw ' + l.sw }) : null, h('span', null, l.text))));
      tip.hidden = false;
      const max = host.clientWidth - tip.offsetWidth - 4;
      tip.style.left = `${Math.max(4, Math.min(max, x - tip.offsetWidth / 2))}px`;
    },
    hide() { tip.hidden = true; },
  };
}

/**
 * Stacked columns. rows: [{label, short, values: [..]}], series: [{name, cls}], format(v) -> text.
 * Values may be null (no data): that column is drawn empty.
 */
function stackedColumns(rows, series, format) {
  const W = 640, H = 220, padL = 52, padB = 24, padT = 12;
  const totals = rows.map((r) => r.values.reduce((a, v) => a + (v || 0), 0));
  const top = niceMax(Math.max(0, ...totals));
  const plotW = W - padL - 4, plotH = H - padT - padB;
  const step = plotW / rows.length, bw = Math.min(28, step * 0.6);
  const y = (v) => padT + plotH - (v / top) * plotH;
  const grid = [0, 0.5, 1].map((f) => svg('g', { class: 'grid' },
    svg('line', { x1: padL, x2: W - 4, y1: y(top * f), y2: y(top * f) }),
    svg('text', { x: padL - 6, y: y(top * f) + 4, 'text-anchor': 'end' }, format(top * f))));
  const host = h('div', { class: 'chart' });
  const tip = chartTip(host);
  const peak = totals.indexOf(Math.max(...totals));
  const cols = rows.map((r, i) => {
    const cx = padL + step * i + step / 2;
    let acc = 0;
    const segs = [];
    const drawn = r.values.map((v, j) => [v || 0, j]).filter(([v]) => v > 0);
    drawn.forEach(([v, j], k) => {
      const y0 = y(acc), y1 = y(acc + v);
      const gap = k > 0 ? 2 : 0;  // 2px surface gap between stacked segments
      const hgt = Math.max(0, y0 - y1 - gap);
      const isTop = k === drawn.length - 1;
      segs.push(isTop ? svg('path', { class: 'seg ' + series[j].cls, d: barPath(cx - bw / 2, y1, bw, hgt, 4) })
        : svg('rect', { class: 'seg ' + series[j].cls, x: cx - bw / 2, y: y1, width: bw, height: hgt }));
      acc += v;
    });
    const label = (i === peak || i === rows.length - 1) && totals[i] > 0
      ? svg('text', { class: 'val', x: cx, y: y(totals[i]) - 5, 'text-anchor': 'middle' }, format(totals[i])) : null;
    const hit = svg('rect', { class: 'hit', x: cx - step / 2, y: padT, width: step, height: plotH + padB, tabindex: '0',
      'aria-label': `${r.label}: ${series.map((s, j) => `${s.name} ${r.values[j] == null ? 'no data' : format(r.values[j])}`).join(', ')}` });
    const g = svg('g', { class: 'col-g' }, segs, label, svg('text', { class: 'axis', x: cx, y: H - 6, 'text-anchor': 'middle' }, r.short), hit);
    const enter = () => {
      g.classList.add('on');
      tip.show((cx / W) * host.clientWidth, [{ head: true, text: r.label + (r.note ? ` · ${r.note}` : '') },
        ...series.map((s, j) => ({ sw: s.cls, text: `${s.name}: ${r.values[j] == null ? 'no data' : format(r.values[j])}` })),
        series.length > 1 ? { text: `Total: ${format(totals[i])}` } : null].filter(Boolean));
    };
    const leave = () => { g.classList.remove('on'); tip.hide(); };
    hit.addEventListener('mouseenter', enter); hit.addEventListener('focus', enter);
    hit.addEventListener('mouseleave', leave); hit.addEventListener('blur', leave);
    return g;
  });
  host.prepend(svg('svg', { viewBox: `0 0 ${W} ${H}`, class: 'chart-svg', role: 'img', 'aria-label': series.map((s) => s.name).join(' and ') + ' per month' }, grid, cols));
  return host;
}

/** One line over time with a crosshair. points: [{date, value}] */
function lineChart(points, cls, name, format) {
  const W = 640, H = 200, padL = 44, padB = 24, padT = 12;
  const host = h('div', { class: 'chart' });
  if (points.length < 2) { host.append(empty('Not enough history yet. arrhub records one value per day.', 'insights')); return host; }
  const top = niceMax(Math.max(...points.map((p) => p.value)) * 1.1);
  const plotW = W - padL - 8, plotH = H - padT - padB;
  const x = (i) => padL + (i / (points.length - 1)) * plotW;
  const y = (v) => padT + plotH - (v / top) * plotH;
  const grid = [0, 0.5, 1].map((f) => svg('g', { class: 'grid' },
    svg('line', { x1: padL, x2: W - 8, y1: y(top * f), y2: y(top * f) }),
    svg('text', { x: padL - 6, y: y(top * f) + 4, 'text-anchor': 'end' }, format(top * f))));
  const d = points.map((p, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(p.value).toFixed(1)}`).join('');
  const ticks = [0, Math.floor((points.length - 1) / 2), points.length - 1].map((i) => svg('text', { class: 'axis', x: x(i), y: H - 6, 'text-anchor': i === 0 ? 'start' : i === points.length - 1 ? 'end' : 'middle' }, fmt.date(points[i].date)));
  const last = points.length - 1;
  const endLabel = svg('text', { class: 'val', x: x(last) - 4, y: y(points[last].value) - 8, 'text-anchor': 'end' }, format(points[last].value));
  const cross = svg('line', { class: 'cross', y1: padT, y2: padT + plotH, hidden: '' });
  const dot = svg('circle', { class: 'dot-mark ' + cls, r: 5, hidden: '' });
  const overlay = svg('rect', { class: 'hit', x: padL, y: padT, width: plotW, height: plotH, tabindex: '0', 'aria-label': `${name}, latest ${format(points[last].value)}` });
  const tip = chartTip(host);
  const at = (i) => {
    const p = points[i];
    cross.setAttribute('x1', x(i)); cross.setAttribute('x2', x(i)); cross.removeAttribute('hidden');
    dot.setAttribute('cx', x(i)); dot.setAttribute('cy', y(p.value)); dot.removeAttribute('hidden');
    tip.show((x(i) / W) * host.clientWidth, [{ head: true, text: fmt.date(p.date) }, { sw: cls, text: `${name}: ${format(p.value)}` }]);
  };
  overlay.addEventListener('mousemove', (e) => {
    const r = overlay.getBoundingClientRect();
    at(Math.round(((e.clientX - r.left) / r.width) * last));
  });
  overlay.addEventListener('focus', () => at(last));
  const hide = () => { cross.setAttribute('hidden', ''); dot.setAttribute('hidden', ''); tip.hide(); };
  overlay.addEventListener('mouseleave', hide); overlay.addEventListener('blur', hide);
  host.prepend(svg('svg', { viewBox: `0 0 ${W} ${H}`, class: 'chart-svg', role: 'img', 'aria-label': name },
    grid, svg('path', { class: 'line ' + cls, d }), ticks, endLabel, cross, dot, overlay));
  return host;
}

const legend = (series) => h('div', { class: 'legend' }, series.map((s) => h('span', { class: 'legend-item' }, h('i', { class: 'sw ' + s.cls }), s.name)));

/** A chart panel with a "Table" toggle (the table view is the accessible and exact version). */
function chartPanel(icon, title, chart, tableEl, extra) {
  const key = 'tbl-' + title;
  const body = h('div', null, remember(key) ? tableEl : chart);
  const toggle = iconBtn('table_chart', 'Show as table', () => {
    const asTable = !remember(key);
    remember(key, asTable || '');
    fill(body, asTable ? tableEl : chart);
  });
  return h('div', { class: 'paper' }, h('h3', null, ic(icon), title, h('span', { class: 'push' }, toggle)), extra || null, body);
}

/* ------------------------------------------------------------ traffic */

function renderTraffic(d) {
  const mo = (m) => new Date(m + '-01T12:00');
  const rows = d.months.map((r) => ({
    label: mo(r.month).toLocaleDateString(undefined, { month: 'long', year: 'numeric' }),
    short: mo(r.month).toLocaleDateString(undefined, { month: 'short' }),
    note: r.partial ? 'torrents counted from ' + fmt.date(d.since) : null, r,
  }));
  const dlSeries = [{ name: 'Usenet (SABnzbd)', cls: 's1' }, { name: 'Torrents (qBittorrent)', cls: 's2' }];
  const upSeries = [{ name: 'Torrents (qBittorrent)', cls: 's2' }];
  const cur = d.months[d.months.length - 1] || {};
  const B = (v) => (v == null ? '–' : fmt.bytes(v));
  const out = [];
  if (d.sab_error) out.push(errBox('SABnzbd', { error: d.sab_error }));
  out.push(h('div', { class: 'grid stats' },
    stat('arrow_downward', B((cur.sab_dl || 0) + (cur.qb_dl || 0)), 'Downloaded this month'),
    stat('arrow_upward', B(cur.qb_ul), 'Uploaded this month (torrents)'),
    stat('data_usage', d.alltime.qb_dl ? (d.alltime.qb_ul / d.alltime.qb_dl).toFixed(2) : '–', `All-time torrent ratio · ↑ ${B(d.alltime.qb_ul)}`),
    stat('shield', d.ratio.length ? d.ratio[d.ratio.length - 1].ratio.toFixed(2) : '–', 'Private-tracker ratio', '#tracker')));
  const dlTable = table(['Month', ...dlSeries.map((s) => s.name), 'Total'], rows.map((x) => h('tr', null, h('td', null, x.label),
    h('td', { class: 'num' }, B(x.r.sab_dl)), h('td', { class: 'num' }, B(x.r.qb_dl)), h('td', { class: 'num' }, B((x.r.sab_dl || 0) + (x.r.qb_dl || 0))))));
  const upTable = table(['Month', 'Uploaded'], rows.map((x) => h('tr', null, h('td', null, x.label), h('td', { class: 'num' }, B(x.r.qb_ul)))));
  const ratioTable = table(['Day', 'Ratio'], d.ratio.slice().reverse().map((p) => h('tr', null, h('td', null, fmt.date(p.date)), h('td', { class: 'num' }, p.ratio.toFixed(3)))));
  out.push(h('div', { class: 'grid cols-2' },
    chartPanel('arrow_downward', 'Downloaded per month', stackedColumns(rows.map((x) => ({ ...x, values: [x.r.sab_dl, x.r.qb_dl] })), dlSeries, fmt.bytes), dlTable, legend(dlSeries)),
    chartPanel('arrow_upward', 'Uploaded per month', stackedColumns(rows.map((x) => ({ ...x, values: [x.r.qb_ul] })), upSeries, fmt.bytes), upTable)));
  out.push(chartPanel('shield', 'Private-tracker ratio', lineChart(d.ratio.map((p) => ({ date: p.date, value: p.ratio })), 's2', 'Ratio', (v) => v.toFixed(2)), ratioTable));
  out.push(h('div', { class: 'muted' }, `SABnzbd keeps its own history. qBittorrent only reports all-time totals, so arrhub stores one value per day${d.since ? ` (since ${fmt.date(d.since)})` : ''}; months before that show no torrent data.`));
  return out;
}

/* ------------------------------------------------------------ self-healing (Notifications page) */

function healSection(hl) {
  if (!hl) return null;
  const r = hl.rules;
  const rule = (on, text) => listItem({ lead: h('span', { class: 'dot ' + (on ? 'ok' : '') }), title: text, aside: h('span', { class: 'faint' }, on ? 'On' : 'Off') });
  return section('Self-healing', h('div', { class: 'stack' },
    h('div', { class: 'paper flush' },
      rule(r.vpn, `Torrent port not connectable for ${r.after_min} min → restart ${r.vpn_container || 'the VPN container'} and qBittorrent`),
      rule(r.unhealthy, `Container unhealthy for ${r.after_min} min → restart it`)),
    h('div', { class: 'muted' }, `At most one restart per container every ${r.cooldown_min} min and ${r.max_per_day} per day. Turn rules on under "heal" in config.json.`),
    hl.log.length ? h('div', { class: 'list' }, hl.log.map((l) => listItem({
      lead: h('span', { class: 'dot ' + (l.ok ? 'ok' : 'bad') }), title: `${l.ok ? 'Restarted' : 'Could not restart'} ${l.target}`,
      secondary: `${l.reason}. ${l.detail}`, aside: h('span', { class: 'faint num' }, fmt.rel(new Date(l.time * 1000).toISOString())),
    }))) : empty('Nothing had to be fixed yet.', 'healing')));
}

/* ------------------------------------------------------------ home layout */

const HOME_BLOCKS = [['stats', 'Numbers'], ['coming', 'Coming up'], ['imported', 'Recently imported'], ['jellyfin', 'Recently added to Jellyfin'],
  ['panels', 'Services, now playing, VPN, storage'], ['quick', 'Quick actions']];
const HOME_TILES = [['down', 'Downloading'], ['up', 'Seeding'], ['queue', 'In import queue'], ['streams', 'Now streaming'], ['missing', 'Missing'],
  ['requests', 'Requests to approve'], ['subs', 'Subtitles wanted'], ['tracker', 'Tracker torrents at risk'], ['library', 'Library']];

function homePrefs() {
  const p = remember('home') || {};
  const known = HOME_BLOCKS.map(([k]) => k);
  const order = (p.order || []).filter((k) => known.includes(k));
  for (const k of known) if (!order.includes(k)) order.push(k);
  return { order, hidden: p.hidden || [], tiles: p.tiles || [] };
}

async function customiseHome() {
  const p = homePrefs();
  const order = [...p.order];
  const hidden = new Set(p.hidden), tiles = new Set(p.tiles);
  const list = h('div', { class: 'list' });
  const draw = () => fill(list, order.map((k, i) => {
    const label = HOME_BLOCKS.find(([b]) => b === k)[1];
    const box = h('input', { type: 'checkbox', checked: !hidden.has(k), onchange: (e) => { if (e.target.checked) hidden.delete(k); else hidden.add(k); } });
    const move = (dir) => { const j = i + dir; if (j < 0 || j >= order.length) return; [order[i], order[j]] = [order[j], order[i]]; draw(); };
    return h('div', { class: 'list-item' }, h('label', { class: 'check grow' }, box, label),
      iconBtn('keyboard_arrow_up', `Move ${label} up`, () => move(-1)), iconBtn('keyboard_arrow_down', `Move ${label} down`, () => move(1)));
  }));
  draw();
  const tileBoxes = h('div', { class: 'tile-picks' }, HOME_TILES.map(([k, label]) => h('label', { class: 'check' },
    h('input', { type: 'checkbox', checked: !tiles.has(k), onchange: (e) => { if (e.target.checked) tiles.delete(k); else tiles.add(k); } }), label)));
  const ok = await openDialog({
    title: 'Customise Home',
    body: [h('div', { class: 'muted' }, 'Show, hide and reorder the rows. Saved in this browser.'), list, h('h3', null, 'Numbers'), tileBoxes],
    buttons: [{ label: 'Reset', value: () => 'reset' }, { label: 'Cancel' }, { label: 'Save', cls: 'primary', value: () => 'save' }],
  });
  if (!ok) return;
  remember('home', ok === 'reset' ? '' : { order, hidden: [...hidden], tiles: [...tiles] });
  memo.clear();
  refresh();
}

/* ------------------------------------------------------------ bottom navigation (Android app, installed app) */

const BOTTOM = [['overview', 'Home', 'dashboard'], ['library', 'Library', 'video_library'], ['calendar', 'Calendar', 'calendar_month'], ['downloads', 'Downloads', 'file_download']];

function bottomNavWanted() {
  return /arrhubApp\//.test(navigator.userAgent || '') || (window.matchMedia && matchMedia('(display-mode: standalone)').matches);
}

function drawBottomNav(current) {
  let bar = $('#bottom-nav');
  if (!bottomNavWanted()) return;
  if (!bar) {
    bar = h('nav', { id: 'bottom-nav', class: 'bottom-nav', 'aria-label': 'Main' });
    document.body.append(bar);
    document.body.classList.add('has-bottom-nav');
    if (/arrhubApp\//.test(navigator.userAgent || '')) document.body.classList.add('in-app');
  }
  fill(bar, BOTTOM.filter(([k]) => viewWanted(k)).map(([key, label, icon]) => h('a', { href: '#' + key, class: key === current ? 'active' : null, 'aria-current': key === current ? 'page' : null },
    ic(icon), h('span', null, label))),
  h('button', { type: 'button', onclick: openDrawer, 'aria-label': 'More sections' }, ic('menu'), h('span', null, 'More')));
}
