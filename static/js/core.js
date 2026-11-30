'use strict';
/* arrhub core: helpers, components, shared state. Loaded first; the other scripts share its globals. */

// Private-tracker rule: torrents must seed at least this long. Removing one earlier triggers a warning.
let MIN_SEED_HOURS = 120;  // updated from the server's tracker rule when the Tracker page loads

/* ------------------------------------------------------------ helpers */

const $ = (sel) => document.querySelector(sel);

function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'style') Object.assign(el.style, v);
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k in el) el[k] = v;
    else el.setAttribute(k, v);
  }
  for (const kid of kids.flat(Infinity)) if (kid != null && kid !== false && kid !== '') el.append(kid);
  return el;
}

/** replaceChildren that skips null/false entries (the DOM would print them as text). */
const fill = (el, ...kids) => el.replaceChildren(...kids.flat(Infinity).filter((k) => k != null && k !== false));

// Material Icons codepoints, taken from the Jellyfin web client's icon table (same font file).
const ICONS = {
  dashboard: '', file_download: '', library_add: '', search: '', dns: '', widgets: '',
  history: '', refresh: '', menu: '', open_in_new: '', play_arrow: '', pause: '',
  delete: '', check: '', close: '', check_circle: '', error: '', warning: '',
  arrow_upward: '', arrow_downward: '', vpn_lock: '', movie: '', tv: '', live_tv: '',
  subtitles: '', chevron_right: '', hourglass_empty: '', block: '', add: '', storage: '',
  manage_search: '', calendar_month: '', downloading: '', cloud_download: '', video_library: '',
  search_off: '', person: '', schedule: '', article: '', restart_alt: '', stop: '',
  sync: '', public: '', speed: '', rss_feed: '', backup: '', upload: '',
  how_to_reg: '', info: '', lock: '', inbox: '', playlist_add: '',
  shield: '\ue9e0', notifications: '\ue7f4', insights: '\uf092', bar_chart: '\ue26b', system_update: '\ue62a', android: '\ue859',
  update: '\ue923', dark_mode: '\ue51c', light_mode: '\ue518', brightness_auto: '\ue1ab', healing: '\ue3f3',
  travel_explore: '\ue2db', login: '\uea77', key: '\ue73c', link: '\ue157', content_copy: '\ue14d',
  person_add: '\ue7fe', send: '\ue163', chevron_left: '\ue5cb', task_alt: '\ue2e6', gpp_maybe: '\uf014',
  gpp_good: '\uf013', folder_open: '\ue2c8', timer: '\ue425', keyboard: '\ue312', find_replace: '\ue881',
  group: '\ue7ef', arrow_back: '\ue5c4', install_mobile: '\ueb72',
  tune: '\ue429', trending_up: '\ue8e5', event: '\ue878', data_usage: '\ue1af', table_chart: '\ue265', language: '\ue894',
  keyboard_arrow_up: '\ue316', keyboard_arrow_down: '\ue313', visibility: '\ue8f4', visibility_off: '\ue8f5', more_horiz: '\ue5d3',
  new_releases: '\ue031', event_busy: '\ue615', done_all: '\ue877', explore: '\ue87a',
};
const ic = (name, cls) => h('span', { class: 'mi' + (cls ? ' ' + cls : ''), 'aria-hidden': 'true' }, ICONS[name] || '');

const fmt = {
  bytes(n) {
    if (n == null || isNaN(n)) return '–';
    const u = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
    let i = 0;
    while (Math.abs(n) >= 1000 && i < u.length - 1) { n /= 1024; i++; }
    return `${n >= 100 || i === 0 ? Math.round(n) : n.toFixed(1)} ${u[i]}`;
  },
  speed(n) { return n ? `${fmt.bytes(n)}/s` : '0 B/s'; },
  dur(sec) {
    if (sec == null || sec < 0 || sec >= 8640000) return '∞';
    if (sec < 60) return `${Math.round(sec)}s`;
    if (sec < 3600) return `${Math.round(sec / 60)}m`;
    if (sec < 86400) return `${Math.floor(sec / 3600)}h ${Math.round((sec % 3600) / 60)}m`;
    return `${Math.floor(sec / 86400)}d ${Math.round((sec % 86400) / 3600)}h`;
  },
  rel(iso) {
    if (!iso) return '–';
    const d = (new Date(iso) - Date.now()) / 1000;
    const a = Math.abs(d);
    const txt = a < 90 ? 'a moment' : a < 5400 ? `${Math.round(a / 60)} min` : a < 129600 ? `${Math.round(a / 3600)} h` : `${Math.round(a / 86400)} d`;
    return d < 0 ? `${txt} ago` : `in ${txt}`;
  },
  date(iso) { return iso ? new Date(iso).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }) : '–'; },
  time(iso) { return new Date(iso).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' }); },
  day(iso) {
    const d = new Date(iso);
    const key = d.toLocaleDateString('sv');
    const off = (n) => new Date(Date.now() + n * 86400000).toLocaleDateString('sv');
    if (key === off(0)) return 'Today';
    if (key === off(1)) return 'Tomorrow';
    if (key === off(-1)) return 'Yesterday';
    return d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
  },
  pct(x) { return `${Math.floor((x || 0) * 1000) / 10}%`; },
  num(n) { return n == null ? '–' : Number(n).toLocaleString(); },
};

const isErr = (x) => x && typeof x === 'object' && !Array.isArray(x) && 'error' in x;
const epCode = (sub) => (sub || '').split(' · ')[0];

async function api(path, body) {
  const opt = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  let res;
  try { res = await fetch(path, opt); } catch (e) { throw new Error('arrhub is not reachable'); }
  let data = null;
  try { data = await res.json(); } catch (e) { /* empty body */ }
  if (res.status === 401 && path !== '/api/login') { showLogin(); throw new Error('Signed out'); }
  if (!res.ok) throw new Error((data && data.error) || `HTTP ${res.status}`);
  return data;
}

function toast(msg, bad) {
  const t = h('div', { class: 'toast' + (bad ? ' bad' : '') }, ic(bad ? 'error' : 'check_circle'), h('span', null, msg));
  $('#toasts').append(t);
  setTimeout(() => t.remove(), bad ? 8000 : 4000);
}

/** Runs a POST action with button feedback and a toast. Returns the response, or undefined on failure. */
async function act(path, body, okMsg, btn) {
  if (btn) btn.disabled = true;
  try {
    const r = await api(path, body);
    toast(typeof okMsg === 'function' ? okMsg(r) : okMsg);
    setTimeout(refresh, 600);
    return r;
  } catch (e) {
    toast(e.message, true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* ------------------------------------------------------------ components */

const BGS = ['bg1', 'bg2', 'bg3', 'bg4'];
const bgFor = (s) => BGS[[...String(s || '')].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7) % 4];
const kindIcon = (app) => (app === 'sonarr' || app === 'series' || app === 'tv' ? 'tv' : 'movie');

function img(src, cls) {
  if (!src) return null;
  const el = h('img', { src, alt: '', loading: 'lazy', decoding: 'async', referrerPolicy: 'no-referrer', class: cls || null });
  el.addEventListener('error', () => el.remove());
  return el;
}

/**
 * Jellyfin-style portrait card.
 * o: { title, sub, poster, icon, indicator: 'check' | number | {icon, cls}, progress, center: {icon,label,onclick},
 *      actions: [{icon,label,onclick}], footer: [nodes], onclick }
 */
function card(o) {
  const box = h('div', { class: 'card-img ' + bgFor(o.title) }, ic(o.icon || 'movie'), img(o.poster));
  const ind = o.indicator;
  if (ind != null && ind !== false) {
    const node = ind === 'check' ? h('div', { class: 'indicator', title: 'Downloaded' }, ic('check'))
      : typeof ind === 'number' ? h('div', { class: 'indicator' }, String(ind))
        : h('div', { class: 'indicator ' + (ind.cls || ''), title: ind.title || null }, ic(ind.icon));
    box.append(h('div', { class: 'indicators' }, node));
  }
  if (o.progress != null) box.append(h('div', { class: 'card-progress' }, h('i', { style: { width: `${Math.max(0, Math.min(1, o.progress)) * 100}%` } })));
  const btn = (a, cls) => h('button', {
    class: 'icon-btn ' + cls, type: 'button', title: a.label, 'aria-label': a.label,
    onclick: (e) => { e.stopPropagation(); a.onclick(e.currentTarget); },
  }, ic(a.icon));
  if (o.center || (o.actions && o.actions.length)) {
    box.append(h('div', { class: 'card-overlay' }, o.center ? btn(o.center, 'center') : null, (o.actions || []).map((a) => btn(a, 'small'))));
  }
  const el = h('div', {
    class: 'card' + (o.onclick ? ' clickable' : ''), tabindex: o.onclick ? '0' : null, role: o.onclick ? 'button' : null,
    'aria-label': o.onclick ? o.title : null,
    onclick: o.onclick || null,
    onkeydown: o.onclick ? (e) => { if (e.key === 'Enter' && e.target === el) o.onclick(); } : null,
  }, box, h('div', { class: 'card-footer' },
    h('div', { class: 'card-text', title: o.title }, o.title),
    o.sub ? h('div', { class: 'card-text', title: o.sub }, o.sub) : null,
    o.footer ? h('div', { class: 'card-actions' }, o.footer) : null));
  return el;
}

function section(title, body, opt = {}) {
  const head = opt.href ? h('a', { href: opt.href }, title, ic('chevron_right')) : title;
  return h('section', { class: 'section' },
    h('h2', { class: 'section-title' }, head, opt.count != null ? h('span', { class: 'count' }, String(opt.count)) : null,
      opt.actions ? h('div', { class: 'actions' }, opt.actions) : null),
    body);
}
const scroller = (cards) => h('div', { class: 'scroller' }, cards);
const grid = (cards) => h('div', { class: 'card-grid' }, cards);

function wrapThumb(poster, title, icon) {
  return h('div', { class: 'thumb ' + bgFor(title) }, ic(icon || 'movie'), img(poster));
}

function listItem(o) {
  return h(o.href ? 'a' : 'div', { class: 'list-item' + (o.hover ? ' hoverable' : ''), href: o.href || null, target: o.href ? '_blank' : null, rel: o.href ? 'noopener' : null },
    o.lead || (o.poster !== undefined ? wrapThumb(o.poster, o.title, o.icon) : null),
    h('div', { class: 'body' },
      h('div', { class: 'primary', title: o.title }, o.primary || o.title),
      o.secondary ? h('div', { class: 'secondary', title: typeof o.secondary === 'string' ? o.secondary : null }, o.secondary) : null,
      o.extra || null),
    o.aside ? h('div', { class: 'aside' }, o.aside) : null);
}

const tag = (text, cls) => h('span', { class: 'tag ' + (cls || '') }, text);
const appTag = (app) => (app === 'sonarr' ? tag('TV', 'tv') : tag('Movie', 'movie'));
const progress = (frac, cls) => h('div', { class: 'progress ' + (cls || '') }, h('i', { style: { width: `${Math.max(0, Math.min(1, frac || 0)) * 100}%` } }));
const empty = (text, icon) => h('div', { class: 'empty' }, ic(icon || 'info'), text);
const alertBox = (level, body) => h('div', { class: 'alert ' + level, role: 'alert' }, ic(level === 'info' ? 'info' : level === 'warning' ? 'warning' : 'error'), h('div', { class: 'alert-body' }, body));
const errBox = (label, e) => alertBox('error', [h('b', null, label + ': '), (e && e.error) || String(e)]);
const iconBtn = (icon, label, onclick, cls) => h('button', { class: 'icon-btn small ' + (cls || ''), type: 'button', title: label, 'aria-label': label, onclick: (e) => onclick(e.currentTarget) }, ic(icon));
const button = (label, onclick, cls, icon) => h('button', { class: 'btn ' + (cls || ''), type: 'button', onclick: (e) => onclick(e.currentTarget) }, icon ? ic(icon) : null, label);

function stat(icon, value, label, href, external) {
  return h(href ? 'a' : 'div', { class: 'paper stat', href: href || null, target: external ? '_blank' : null, rel: external ? 'noopener' : null },
    ic(icon), h('div', { class: 'grow' }, h('div', { class: 'value' }, value), h('div', { class: 'label' }, label)));
}

function table(heads, rows) {
  return h('div', { class: 'table-wrap' }, h('table', null,
    h('thead', null, h('tr', null, heads.map((x) => (typeof x === 'string' ? h('th', null, x) : x)))),
    h('tbody', null, rows)));
}
const nameCell = (t, s) => h('td', { class: 'name' }, h('div', { class: 't', title: t }, t), s ? h('div', { class: 's', title: s }, s) : null);

/** Row of filter chips (MUI "choice chips"). options: [[value, label, count?]] */
function chipGroup(options, value, onpick) {
  const el = h('div', { class: 'toolbar', role: 'group' });
  el.redraw = (v, counts) => fill(el, options.map(([val, label]) => h('button', {
    type: 'button', class: 'chip' + (val === v ? ' on' : ''), 'aria-pressed': String(val === v),
    onclick: () => { el.redraw(val, counts); onpick(val); },
  }, label, counts && counts[val] != null ? h('span', { class: 'faint num' }, ' ' + counts[val]) : null)));
  el.redraw(value);
  return el;
}

let OPEN_DIALOGS = 0;  // polling pauses while a dialog is open

/** Modal dialog. Each call gets its own <dialog>, so a confirm can open on top of another dialog. */
function openDialog({ title, body, buttons, wide, detail }) {
  const d = h('dialog', { class: [wide ? 'wide' : '', detail ? 'detail' : ''].join(' ').trim() || null });
  document.body.append(d);
  OPEN_DIALOGS++;
  return new Promise((resolve) => {
    let done = false;
    const close = (v) => {
      if (done) return;
      done = true;
      OPEN_DIALOGS--;
      if (d.open) d.close();
      d.remove();
      resolve(v);
    };
    fill(d,
      detail ? null : h('div', { class: 'dlg-head' }, title),
      h('div', { class: detail ? 'dlg-scroll' : 'dlg-body' }, body),
      h('div', { class: 'dlg-foot' }, buttons.map((b) => h('button', {
        class: 'btn ' + (b.cls || ''), type: 'button',
        onclick: () => (b.keepOpen ? b.onclick() : close(typeof b.value === 'function' ? b.value() : b.value)),
      }, b.label))));
    d.addEventListener('cancel', (e) => { e.preventDefault(); close(undefined); });
    d.showModal();
  });
}

function confirmDlg(title, text, okLabel, danger) {
  return openDialog({
    title, body: typeof text === 'string' ? h('div', null, text) : text,
    buttons: [{ label: 'Cancel' }, { label: okLabel || 'OK', cls: danger ? 'danger' : 'primary', value: true }],
  });
}

const remember = (k, v) => {
  try {
    if (v === undefined) return JSON.parse(localStorage.getItem('arrhub.' + k));
    localStorage.setItem('arrhub.' + k, JSON.stringify(v));
  } catch (e) { /* private mode */ }
  return undefined;
};

/** Reuse a built DOM subtree while its data is unchanged: keeps row scroll positions and avoids image flicker on polls. */
const memo = new Map();
function keep(key, data, build) {
  const sig = JSON.stringify(data);
  const m = memo.get(key);
  if (m && m.sig === sig) return m.node;
  const node = build();
  memo.set(key, { sig, node });
  return node;
}

/* ------------------------------------------------------------ global state, app bar, drawer */

const G = { ov: null, links: {} };
const svcUrl = (key) => G.links[key] || null;

const APPS = [
  ['jellyfin', 'Jellyfin', 'live_tv'], ['seerr', 'Seerr', 'how_to_reg'], ['sonarr', 'Sonarr', 'tv'], ['radarr', 'Radarr', 'movie'],
  ['prowlarr', 'Prowlarr', 'dns'], ['bazarr', 'Bazarr', 'subtitles'], ['qbittorrent', 'qBittorrent', 'downloading'],
  ['sabnzbd', 'SABnzbd', 'cloud_download'], ['wizarr', 'Wizarr', 'person'], ['authentik', 'Authentik', 'lock'],
];

async function pollOverview() {
  const ov = await api('/api/overview');
  G.ov = ov;
  drawChips(ov);
  drawNav();
  return ov;
}

function chip(icon, text, cls, title) {
  return h('span', { class: 'chip num ' + (cls || ''), title: title || null }, ic(icon), text);
}

function drawChips(ov) {
  const chips = [];
  const tr = ov.transfer || {};
  const qb = tr.qbittorrent, sb = tr.sabnzbd;
  if (qb && !isErr(qb)) {
    const dl = (qb.dl || 0) + (sb && !isErr(sb) ? sb.dl || 0 : 0);
    chips.push(chip('arrow_downward', fmt.speed(dl), '', 'Download speed (torrents + usenet)'));
    chips.push(chip('arrow_upward', fmt.speed(qb.up), 'hide-sm', 'Upload speed'));
    chips.push(chip('vpn_lock', qb.ip || qb.status, 'hide-sm ' + (qb.status === 'connected' ? 'ok' : 'bad'), 'Public address of the torrent client (through the VPN)'));
  }
  const down = (Array.isArray(ov.services) ? ov.services : []).filter((s) => !s.ok);
  if (down.length) chips.push(chip('error', `${down.length} down`, 'bad'));
  fill($('#chips'), chips);
}
