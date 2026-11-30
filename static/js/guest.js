/* arrhub guest page (/guest): read-only status with a few harmless facts. Uses the helpers from core.js. */

let TIMER = null;

function showLogin() {  // core.js api() calls this on 401
  clearInterval(TIMER);
  $('#app').hidden = true;
  $('#login').hidden = false;
  $('#password').focus();
}

const n = (x) => (typeof x === 'number' ? x.toLocaleString() : '–');

function render(d) {
  const out = [];
  out.push(h('div', { class: 'paper guest-banner ' + (d.ok ? 'ok' : 'bad') },
    ic(d.ok ? 'check_circle' : 'error'),
    h('div', null, d.ok ? 'Everything is running.' : 'Something is not working right now. It is being looked at.')));

  out.push(h('div', { class: 'grid stats' },
    stat('movie', n(d.library.movies), 'Movies'),
    stat('tv', `${n(d.library.series)}`, `Shows · ${n(d.library.episodes)} episodes`),
    stat('downloading', n(d.downloading), 'Coming in right now')));

  if (d.status.length) {
    out.push(section('Status', h('div', { class: 'paper flush' }, d.status.map((s) => listItem({
      lead: h('span', { class: 'dot ' + (s.ok ? 'ok' : 'bad') }), title: s.label, secondary: s.apps,
      aside: h('span', { class: 'faint' }, s.ok ? 'Running' : 'Down'),
    })))));
  }

  const links = d.links || {};
  if (links.jellyfin || links.seerr) {
    out.push(h('div', { class: 'guest-links' },
      links.jellyfin ? h('a', { class: 'btn primary', href: links.jellyfin, target: '_blank', rel: 'noopener' }, ic('live_tv'), 'Watch on Jellyfin') : null,
      links.seerr ? h('a', { class: 'btn', href: links.seerr, target: '_blank', rel: 'noopener' }, ic('how_to_reg'), 'Request something') : null));
  }

  if (Array.isArray(d.recent) && d.recent.length) {
    out.push(section('Recently added', scroller(d.recent.map((x) => card({
      title: x.title, sub: x.sub || fmt.rel(x.added), icon: x.kind === 'series' ? 'tv' : 'movie',
      poster: x.id ? `/api/jfimg?id=${encodeURIComponent(x.id)}&h=360` : null,
    })))));
  }
  if (Array.isArray(d.upcoming)) {
    out.push(section('Coming up this week', d.upcoming.length ? scroller(d.upcoming.map((it) => card({
      title: it.title, poster: it.poster, icon: it.kind === 'series' ? 'tv' : 'movie', indicator: it.have ? 'check' : null,
      sub: it.kind === 'series' ? `${fmt.day(it.date)} · ${epCode(it.sub)}` : `${fmt.day(it.date)} · ${it.sub}`,
    }))) : empty('Nothing airing or releasing in the next 7 days.', 'calendar_month')));
  }
  if (d.time) out.push(h('div', { class: 'faint' }, `Updated ${fmt.rel(d.time)}`));
  fill($('#view'), out);
}

async function load() {
  try {
    render(await api('/api/guest/status'));
  } catch (e) {
    if (e.message !== 'Signed out') fill($('#view'), errBox('Status', { error: e.message }));
  }
}

/* "Do we have it?": read-only library search */
const GS = { timer: null, seq: 0 };

function mountSearch() {
  if ($('#gsearch').childElementCount) return;
  const input = h('input', {
    type: 'search', placeholder: 'Do we have it? Type a movie or show', 'aria-label': 'Search the library',
    oninput: () => { clearTimeout(GS.timer); GS.timer = setTimeout(() => runSearch(input.value), 350); },
  });
  fill($('#gsearch'), h('label', { class: 'search-field big' }, ic('search'), input), h('div', { id: 'gresults' }));
}

async function runSearch(q) {
  const my = ++GS.seq;
  q = q.trim();
  if (q.length < 2) return fill($('#gresults'));
  try {
    const d = await api('/api/guest/search?q=' + encodeURIComponent(q));
    if (my !== GS.seq) return;
    const request = d.seerr ? h('a', { class: 'btn small', href: d.seerr, target: '_blank', rel: 'noopener' }, ic('how_to_reg'), 'Request it') : null;
    fill($('#gresults'), d.items.length ? h('div', { class: 'paper flush' }, d.items.map((x) => listItem({
      poster: x.poster || null, icon: x.kind === 'series' ? 'tv' : 'movie', title: x.title,
      secondary: [x.year, x.kind === 'series' ? 'Show' : 'Movie',
        x.date ? `${x.kind === 'series' ? 'next episode' : 'out'} ${fmt.day(x.date)}` : null].filter(Boolean).join(' · '),
      aside: tag(x.state, x.tone),
    }))) : h('div', { class: 'paper guest-banner' }, ic('search_off'), h('div', { class: 'grow' }, `“${q}” is not here.`), request));
  } catch (e) {
    if (my === GS.seq && e.message !== 'Signed out') fill($('#gresults'), errBox('Search', { error: e.message }));
  }
}

function start() {
  $('#login').hidden = true;
  $('#app').hidden = false;
  mountSearch();
  load();
  clearInterval(TIMER);
  TIMER = setInterval(() => { if (!document.hidden) load(); }, 60000);
}

$('#pw-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  $('#login-error').textContent = '';
  try {
    await api('/api/guest/login', { password: $('#password').value });
    $('#password').value = '';
    start();
  } catch (err) {
    $('#login-error').textContent = err.message;
  }
});
$('#refresh').addEventListener('click', load);
$('#logout').addEventListener('click', async () => {
  try { await api('/api/guest/logout', {}); } catch (e) { /* signed out anyway */ }
  showLogin();
});

api('/api/guest/info').then((i) => {
  if (!i.enabled) {
    $('#login').hidden = false;
    fill($('.login-box'), h('div', { class: 'brand' }, h('span', { class: 'logo' }), h('span', null, 'arrhub')), h('h1', null, 'The guest page is turned off.'));
    return;
  }
  if (i.open) $('#logout').hidden = true;  // no password, nothing to leave
  start();  // shows the password form instead if one is needed (401)
}).catch(() => fill($('#view'), errBox('Status', { error: 'arrhub is not reachable' })));
