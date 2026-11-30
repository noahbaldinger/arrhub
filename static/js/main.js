'use strict';
/* arrhub main: navigation, router, live updates (server-sent events), quick search, theme, sign-in. Loaded last. */

/* ------------------------------------------------------------ drawer */

function navCounts() {
  const c = (G.ov && G.ov.counts) || {};
  if (isErr(c)) return {};
  const qs = [c.queue_movies, c.queue_episodes].filter((q) => q && !isErr(q));
  const q = qs.reduce((n, x) => n + (x.totalCount || 0), 0);
  const qhot = qs.some((x) => x.errors) ? 'bad' : qs.some((x) => x.warnings) ? 'warn' : '';
  const miss = (typeof c.missing_movies === 'number' ? c.missing_movies : 0) + (typeof c.missing_episodes === 'number' ? c.missing_episodes : 0);
  const pend = c.requests && !isErr(c.requests) ? c.requests.pending : 0;
  const stopped = Array.isArray(G.ov && G.ov.containers) ? G.ov.containers.filter((x) => x.state !== 'running').length : 0;
  const subs = c.subtitles && !isErr(c.subtitles) ? (c.subtitles.episodes || 0) + (c.subtitles.movies || 0) : 0;
  return { downloads: [q, qhot], wanted: [miss, ''], requests: [pend, 'warn'], containers: [stopped, 'bad'], subtitles: [subs, ''] };
}

const NAV = [
  [null, ['overview']],
  ['Media', ['discover', 'library', 'calendar', 'shows', 'languages', 'wanted', 'requests', 'subtitles']],
  ['Downloads', ['downloads', 'tracker', 'traffic', 'activity']],
  ['System', ['indexers', 'containers', 'maintenance', 'notifications']],
];

// pages that only make sense when at least one of these services is set up in config.json
const NEEDS = {
  discover: ['seerr'], requests: ['seerr'], subtitles: ['bazarr'], languages: ['radarr', 'sonarr'], shows: ['sonarr'],
  calendar: ['sonarr', 'radarr'], library: ['radarr', 'sonarr'], wanted: ['radarr', 'sonarr'], activity: ['radarr', 'sonarr'],
  downloads: ['qbittorrent', 'sabnzbd', 'radarr', 'sonarr'], tracker: ['qbittorrent'], traffic: ['qbittorrent', 'sabnzbd'],
  indexers: ['prowlarr'],
};
const viewWanted = (key) => !SESSION.services || !NEEDS[key] || NEEDS[key].some((s) => SESSION.services.includes(s));

function drawNav() {
  const counts = navCounts();
  const item = (key) => {
    const v = views[key];
    const [n, cls] = counts[key] || [0, ''];
    return h('a', { href: '#' + key, class: 'nav-item' + (key === currentKey ? ' active' : ''), 'aria-current': key === currentKey ? 'page' : null, onclick: closeDrawer },
      ic(v.icon), h('span', { class: 'label' }, v.title), n ? h('span', { class: 'badge ' + cls }, String(n)) : null);
  };
  const apps = APPS.filter(([k]) => G.links[k]).map(([k, label, icon]) => h('a', { class: 'nav-item', href: svcUrl(k), target: '_blank', rel: 'noopener', onclick: closeDrawer },
    ic(icon), h('span', { class: 'label' }, label), ic('open_in_new', 'trail')));
  fill($('#drawer'), NAV.map(([title, all], i) => {
    const keys = all.filter(viewWanted);
    return keys.length ? [
      i ? h('hr') : null,
      title ? h('div', { class: 'subheader' }, title) : null,
      keys.map(item),
    ] : null;
  }), apps.length ? [h('hr'), h('div', { class: 'subheader' }, 'Apps'), apps] : null,
  h('hr'), h('div', { class: 'subheader' }, 'Theme'),
  h('div', { class: 'theme-pick' }, chipGroup([['dark', 'Dark'], ['light', 'Light'], ['auto', 'Auto']], remember('theme') || 'dark', (v) => {
    remember('theme', v);
    if (window.applyTheme) window.applyTheme();
  })),
  // inside the Android app: open its native settings (server address) and its update check
  /arrhubApp\//.test(navigator.userAgent || '') ? h('a', { class: 'nav-item', href: 'arrhub-app://settings', onclick: closeDrawer }, ic('link'), h('span', { class: 'label' }, 'App settings')) : null,
  /arrhubUpdate\//.test(navigator.userAgent || '') ? h('a', { class: 'nav-item', href: 'arrhub-app://update', onclick: closeDrawer }, ic('system_update'), h('span', { class: 'label' }, 'Check for app update')) : null,
  // in a phone browser: offer the Android app that arrhub serves itself
  G.app && G.app.available ? h('a', { class: 'nav-item', href: '/api/app/arrhub.apk', download: 'arrhub.apk', onclick: closeDrawer }, ic('android'), h('span', { class: 'label' }, 'Get the Android app')) : null);
}

function openDrawer() { $('#drawer').className = 'drawer open'; $('#scrim').hidden = false; }
function closeDrawer() { $('#drawer').className = 'drawer'; $('#scrim').hidden = true; }

/* ------------------------------------------------------------ data loaders */

const safe = (p) => api(p).catch((e) => ({ error: e.message }));
const HX = { at: 0, data: null };   // home page extras, refreshed every minute
const SX = { at: 0, data: null };   // stuck downloads, every 30 s
const LX = { at: 0, data: null };   // library index for quick search, every 5 min

async function homeExtras() {
  if (!HX.data || Date.now() - HX.at > 60000) {
    HX.data = await Promise.all([safe('/api/calendar?days=7'), safe('/api/history'), safe('/api/jellyfin'), safe('/api/tracker')]);
    HX.at = Date.now();
  }
  return HX.data;
}

async function stuckData() {
  if (!SX.data || Date.now() - SX.at > 30000) {
    SX.data = await safe('/api/stuck');
    SX.at = Date.now();
  }
  return SX.data;
}

async function libraryIndex(force) {
  if (force || !LX.data || Date.now() - LX.at > 300000) {
    LX.data = await api('/api/library');
    LX.at = Date.now();
  }
  return LX.data;
}

/* ------------------------------------------------------------ live updates */

const LIVE = { es: null, topics: '', at: {}, data: {} };
const liveFresh = (topic) => Date.now() - (LIVE.at[topic] || 0) < 12000;

function connectLive() {
  if (typeof EventSource === 'undefined' || !authed) return;
  const topics = ['overview'].concat(currentKey === 'downloads' ? ['downloads'] : []).join(',');
  if (LIVE.es && LIVE.topics === topics) return;
  if (LIVE.es) LIVE.es.close();
  LIVE.topics = topics;
  const es = new EventSource('/api/events?topics=' + topics);
  LIVE.es = es;
  es.addEventListener('overview', (e) => {
    const ov = JSON.parse(e.data);
    if (isErr(ov)) return;
    LIVE.at.overview = Date.now();
    G.ov = ov;
    drawChips(ov);
    drawNav();
    if (currentKey === 'overview' && !OPEN_DIALOGS && !document.hidden) refresh();
  });
  es.addEventListener('downloads', (e) => {
    LIVE.data.downloads = JSON.parse(e.data);
    LIVE.at.downloads = Date.now();
    if (currentKey === 'downloads' && !OPEN_DIALOGS && !document.hidden) refresh();
  });
}

/* ------------------------------------------------------------ quick search (Ctrl+K or /) */

async function runQuickPlain(cmds, msg) {
  try {
    for (const c of [].concat(cmds)) await api('/api/command', c);
    toast(msg);
  } catch (e) { toast(e.message, true); }
}

async function openPalette() {
  if (!authed || document.querySelector('dialog.palette')) return;
  const input = h('input', { type: 'search', placeholder: 'Search pages, your library and actions', 'aria-label': 'Quick search', autocomplete: 'off' });
  const list = h('div', { class: 'palette-list', role: 'listbox', 'aria-label': 'Results' });
  const d = h('dialog', { class: 'palette' }, h('label', { class: 'search-field' }, ic('search'), input), list,
    h('div', { class: 'palette-hint faint' }, '↑ ↓ to move · Enter to open · Esc to close'));
  document.body.append(d);
  OPEN_DIALOGS++;
  let closed = false;
  const close = () => { if (closed) return; closed = true; OPEN_DIALOGS--; if (d.open) d.close(); d.remove(); };
  d.addEventListener('cancel', (e) => { e.preventDefault(); close(); });
  d.addEventListener('click', (e) => { if (e.target === d) close(); });
  const pages = Object.entries(views).map(([k, v]) => ({ type: 'Page', title: v.title, icon: v.icon, run: () => { location.hash = '#' + k; } }));
  const actions = QUICK.map(([label, icon, cmds, msg]) => ({ type: 'Action', title: label, icon, run: () => runQuickPlain(cmds, msg) }));
  let lib = [];
  let sel = 0;
  let results = [];
  const choose = (r) => { close(); r.run(); };
  const draw = () => {
    const q = input.value.trim().toLowerCase();
    const pool = q ? pages.concat(actions, lib) : pages.concat(actions);
    results = q ? pool.filter((r) => r.title.toLowerCase().includes(q))
      .sort((a, b) => (b.title.toLowerCase().startsWith(q) - a.title.toLowerCase().startsWith(q)) || a.title.localeCompare(b.title)).slice(0, 40) : pool;
    sel = Math.max(0, Math.min(sel, results.length - 1));
    fill(list, results.length ? results.map((r, i) => h('div', {
      class: 'palette-item' + (i === sel ? ' on' : ''), role: 'option', 'aria-selected': String(i === sel), onclick: () => choose(r),
    }, r.poster !== undefined ? wrapThumb(r.poster, r.title, r.icon) : h('span', { class: 'palette-icon' }, ic(r.icon)),
    h('div', { class: 'body' }, h('div', { class: 'primary' }, r.title), r.sub ? h('div', { class: 'secondary' }, r.sub) : null),
    tag(r.type))) : empty(lib.length ? 'No matches.' : 'No matches (still loading your library)…', 'search_off'));
    const on = list.querySelector ? list.querySelector('.on') : null;
    if (on && on.scrollIntoView) on.scrollIntoView({ block: 'nearest' });
  };
  input.addEventListener('input', () => { sel = 0; draw(); });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown') { sel = Math.min(sel + 1, results.length - 1); draw(); e.preventDefault(); }
    else if (e.key === 'ArrowUp') { sel = Math.max(sel - 1, 0); draw(); e.preventDefault(); }
    else if (e.key === 'Enter' && results[sel]) { e.preventDefault(); choose(results[sel]); }
  });
  draw();
  d.showModal();
  input.focus();
  try {
    lib = (await libraryIndex()).items.map((x) => ({
      type: 'Library', title: x.title, poster: x.poster, icon: kindIcon(x.kind), run: () => openItem(x.app, x.id),
      sub: [x.year, x.kind === 'movie' ? 'Movie' : 'Show', x.hasFile ? null : 'missing'].filter(Boolean).join(' · '),
    }));
    if (!closed) draw();
  } catch (e) { /* library search is a bonus */ }
}

/* ------------------------------------------------------------ router */

const views = {
  overview: {
    title: 'Home', icon: 'dashboard', every: 10, live: 'overview', render: renderOverview,
    load: async () => [liveFresh('overview') && G.ov ? G.ov : await pollOverview(), ...(await homeExtras())],
    actions: () => [button('Customise', customiseHome, 'text', 'tune')],
  },
  discover: { title: 'Discover', icon: 'library_add', every: 0, mount: mountDiscover, load: () => (A.q.trim().length > 1 ? api('/api/search?q=' + encodeURIComponent(A.q.trim())) : api('/api/trending')), render: renderDiscover },
  library: { title: 'Library', icon: 'video_library', every: 300, mount: mountLibrary, load: () => Promise.all([libraryIndex(true).catch((e) => ({ error: e.message })), safe('/api/stats')]), render: renderLibrary },
  calendar: { title: 'Calendar', icon: 'calendar_month', every: 300, mount: mountCalendar, load: calendarLoad, render: renderCalendar },
  wanted: { title: 'Wanted', icon: 'manage_search', every: 60, load: () => api('/api/wanted'), render: renderWanted },
  requests: { title: 'Requests', icon: 'how_to_reg', every: 30, load: () => Promise.all([api('/api/requests'), safe('/api/invites')]), render: ([r, inv]) => [...renderRequests(r), renderInvites(inv)] },
  shows: { title: 'Shows', icon: 'tv', every: 900, load: () => api('/api/shows'), render: renderShows },
  languages: { title: 'Languages', icon: 'language', every: 1800, mount: mountLanguages, load: () => api('/api/languages'), render: renderLanguages },
  subtitles: { title: 'Subtitles', icon: 'subtitles', every: 60, load: () => api('/api/subtitles'), render: renderSubtitles },
  downloads: {
    title: 'Downloads', icon: 'file_download', every: 5, live: 'downloads', mount: mountDownloads, render: renderDownloads,
    load: async () => [liveFresh('downloads') ? LIVE.data.downloads : await api('/api/downloads'), await stuckData()],
  },
  traffic: { title: 'Traffic', icon: 'data_usage', every: 300, load: () => api('/api/traffic'), render: renderTraffic },
  tracker: { title: 'Tracker', icon: 'shield', every: 30, load: () => api('/api/tracker'), render: renderTracker },
  activity: { title: 'Activity', icon: 'history', every: 30, load: () => api('/api/history'), render: renderHistory },
  indexers: {
    title: 'Indexers', icon: 'dns', every: 60, load: () => api('/api/indexers'), render: renderIndexers,
    actions: () => [button('Test all', testIndexers, '', 'check_circle'),
      button('Sync to apps', (b) => act('/api/command', { app: 'prowlarr', name: 'sync' }, 'Syncing indexers to Sonarr and Radarr', b), '', 'sync')],
  },
  containers: { title: 'Containers', icon: 'widgets', every: 10, load: () => api('/api/containers'), render: renderContainers },
  maintenance: { title: 'Maintenance', icon: 'system_update', every: 120, load: () => api('/api/maintenance'), render: renderMaintenance },
  notifications: { title: 'Notifications', icon: 'notifications', every: 30, load: () => api('/api/notifications'), render: renderNotifications },
};
const ALIASES = { add: 'discover' };

let currentKey = null;
let seq = 0;
let nextAt = 0;
let lastGlobal = 0;
let authed = false;
let lastErr = null;

function show() {
  let key = location.hash.slice(1);
  key = ALIASES[key] || key;
  currentKey = views[key] ? key : 'overview';
  const v = views[currentKey];
  $('#title').textContent = v.title;
  document.title = `${v.title} · arrhub`;
  memo.clear();
  lastErr = null;
  drawNav();
  drawBottomNav(currentKey);
  fill($('#page-actions'), v.actions ? v.actions() : []);
  const root = $('#view');
  if (v.mount) v.mount(root); else fill(root, empty('Loading…', 'hourglass_empty'));
  connectLive();
  refresh();
}

async function refresh() {
  const v = views[currentKey];
  if (!v || !authed) return;
  const my = ++seq;
  nextAt = v.every ? Date.now() + v.every * 1000 : Infinity;
  try {
    const data = await v.load();
    if (my !== seq) return;  // a newer refresh or another view took over
    lastErr = null;
    const out = v.render(data);
    if (out) fill($('#view'), out);
  } catch (e) {
    if (my !== seq || !authed) return;
    const repeat = lastErr === e.message;
    lastErr = e.message;
    if (repeat && v.mount) return;  // do not re-toast the same failure on every poll
    if (v.mount) toast(e.message, true); else fill($('#view'), errBox('Could not load', { error: e.message }));
  }
}

function tick() {
  if (!authed || document.hidden || OPEN_DIALOGS) return;
  const v = views[currentKey];
  // views fed by live updates only poll when the event stream has gone quiet
  if (Date.now() >= nextAt && !(v && v.live && liveFresh(v.live))) refresh();
  if (currentKey !== 'overview' && !liveFresh('overview') && Date.now() - lastGlobal > 20000) { lastGlobal = Date.now(); pollOverview().catch(() => {}); }
}

/* ------------------------------------------------------------ session */

let SESSION = {};

function showLogin(info) {
  authed = false;
  if (LIVE.es) { LIVE.es.close(); LIVE.es = null; LIVE.topics = ''; }
  if (info) SESSION = info;
  $('#app').hidden = true;
  $('#login').hidden = false;
  $('#sso').hidden = !SESSION.oidc;
  $('#sso').href = '/auth/login?next=' + encodeURIComponent('/' + location.hash);
  $('#pw-form').hidden = SESSION.password === false;
  $('#sso-or').hidden = !(SESSION.oidc && SESSION.password !== false);
  if (SESSION.password !== false) $('#password').focus();
}

async function start(info) {
  SESSION = info;
  authed = true;
  $('#login').hidden = true;
  $('#app').hidden = false;
  $('#logout').title = `Sign out${info.user ? ` (${info.user})` : ''}`;
  try { G.links = await api('/api/links'); } catch (e) { /* links are optional */ }
  if (/Android/.test(navigator.userAgent || '') && !/arrhubApp\//.test(navigator.userAgent || '')) {
    try { G.app = await api('/api/app'); } catch (e) { /* the app download is optional */ }
  }
  lastGlobal = Date.now();
  const k = ALIASES[location.hash.slice(1)] || location.hash.slice(1);
  if (k !== 'overview' && views[k]) pollOverview().catch(() => {});
  show();
}

// sign-in errors arrive as short codes; only these fixed texts are ever shown (no text from the link itself)
const SIGNIN_ERRORS = {
  expired: 'The sign-in took too long. Please try again.',
  refused: 'Authentik did not complete the sign-in.',
  mismatch: 'The sign-in could not be verified. Please try again.',
  used: 'That sign-in link was already used. Please sign in again.',
  denied: 'Your account is not allowed to use arrhub.',
  foreign: 'That sign-in link belongs to another device.',
  app_only: 'That link only works in the arrhub Android app.',
};
const params = new URLSearchParams(location.search);
if (params.get('error')) {
  $('#login-error').textContent = SIGNIN_ERRORS[params.get('error')] || 'Sign-in failed. Please try again.';
  history.replaceState(null, '', '/' + location.hash);
}

$('#pw-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  $('#login-error').textContent = '';
  try {
    await api('/api/login', { password: $('#password').value });
    $('#password').value = '';
    start(await api('/api/session'));
  } catch (err) { $('#login-error').textContent = err.message; }
});
$('#logout').addEventListener('click', async () => {
  const r = await api('/api/logout', {}).catch(() => ({}));
  if (r && r.logout) { location.href = r.logout; return; }
  showLogin();
});
$('#refresh').addEventListener('click', refresh);
$('#search-btn').addEventListener('click', openPalette);
$('#menu').addEventListener('click', openDrawer);
$('#scrim').addEventListener('click', closeDrawer);
window.addEventListener('hashchange', () => { if (authed) show(); });
document.addEventListener('visibilitychange', () => { if (!document.hidden) nextAt = 0; });
document.addEventListener('keydown', (e) => {
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test((e.target && e.target.tagName) || '');
  if ((e.key === 'k' && (e.ctrlKey || e.metaKey)) || (e.key === '/' && !typing && !OPEN_DIALOGS)) {
    e.preventDefault();
    openPalette();
  }
});
setInterval(tick, 1000);

const IN_APP = /arrhubApp\//.test(navigator.userAgent || '');
if ('serviceWorker' in navigator && IN_APP) {
  // inside the Android app the offline helper is not needed, and Android sends its requests without the app's
  // identification, which breaks the sign-in hand-off: remove any copy that an earlier version installed
  navigator.serviceWorker.getRegistrations().then((rs) => rs.forEach((r) => r.unregister())).catch(() => {});
} else if ('serviceWorker' in navigator && location.protocol === 'https:') {
  navigator.serviceWorker.register('/sw.js').catch(() => { /* installable app is optional */ });
}

// In the Android app, Jellyfin links start the Jellyfin app (it can't take web links, so Android would pick the browser).
if (/arrhubOpen\//.test(navigator.userAgent || '')) {
  const nativeApp = (url) => {
    try {
      const u = new URL(url, location.href);
      const jf = svcUrl('jellyfin');
      return jf && u.origin === new URL(jf).origin ? `arrhub-app://open?app=jellyfin&url=${encodeURIComponent(u.href)}` : null;
    } catch { return null; }
  };
  document.addEventListener('click', (e) => {
    const a = e.target && e.target.closest && e.target.closest('a[href]');
    const to = a && nativeApp(a.href);
    if (to) { e.preventDefault(); location.href = to; }
  }, true);
  const open = window.open.bind(window);
  window.open = (url, ...rest) => {
    const to = url && nativeApp(String(url));
    if (to) { location.href = to; return null; }
    return open(url, ...rest);
  };
}

api('/api/session').then((s) => (s.authed ? start(s) : showLogin(s))).catch(() => showLogin({}));
