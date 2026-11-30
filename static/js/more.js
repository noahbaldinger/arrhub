'use strict';
/* arrhub extra pages & dialogs: stuck downloads, manual release search, item details, library & stats,
   tracker, subtitles, maintenance, notifications, Wizarr invites, Jellyfin rows. */

/* ------------------------------------------------------------ stuck downloads (top of Downloads) */

function renderStuck(st) {
  if (!st) return null;
  if (isErr(st)) return errBox('Stuck downloads', st);
  if (!st.items.length) return null;
  const replaceable = st.items.filter((x) => x.kind === 'stalled' && !x.private);
  return section('Needs attention', h('div', { class: 'list' }, st.items.map((x) => listItem({
    poster: x.poster, icon: kindIcon(x.app), title: x.title,
    secondary: [x.sub, x.release].filter(Boolean).join(' · '),
    extra: h('div', { class: 'messages' }, x.reason + (x.private ? ' · private tracker: removing it early can count as a hit-and-run' : '')),
    aside: [h('span', { class: 'hide-sm' }, tag(x.kind === 'import' ? 'Import blocked' : 'Stalled', x.kind === 'import' ? 'warn' : 'bad')),
      x.kind === 'stalled'
        ? button('Replace', (b) => replaceStuck(x, b), 'text small', 'find_replace')
        : (svcUrl(x.app) ? h('a', { class: 'btn text small', href: `${svcUrl(x.app)}/activity/queue`, target: '_blank', rel: 'noopener' }, ic('open_in_new'), 'Open') : null)],
  }))), {
    count: st.items.length,
    actions: replaceable.length > 1 ? button(`Replace ${replaceable.length} stalled`, (b) => replaceAll(replaceable, b), 'text small', 'find_replace') : null,
  });
}

async function replaceStuck(x, btn) {
  const text = x.private
    ? `${x.title} is from a private tracker. Removing it before it finishes can count as a hit-and-run. Replace it anyway?`
    : `${x.title}: the release is blocklisted, removed from the download client, and ${x.app === 'sonarr' ? 'Sonarr' : 'Radarr'} searches for another one.`;
  if (!(await confirmDlg('Replace this download?', text, 'Replace', x.private))) return;
  act('/api/stuck/replace', { app: x.app, id: x.id }, `Replacing ${x.title}`, btn);
}

async function replaceAll(items, btn) {
  if (!(await confirmDlg(`Replace ${items.length} stalled downloads?`, 'Each one is blocklisted and searched again. Private-tracker torrents are left alone.', 'Replace all'))) return;
  btn.disabled = true;
  let ok = 0;
  for (const x of items) {
    try { await api('/api/stuck/replace', { app: x.app, id: x.id }); ok++; } catch (e) { toast(`${x.title}: ${e.message}`, true); }
  }
  btn.disabled = false;
  toast(`Replaced ${ok} download${ok === 1 ? '' : 's'}`);
  refresh();
}

/* ------------------------------------------------------------ manual release search */

async function grabRelease(r, btn) {
  if (r.rejected && !(await confirmDlg('Grab a rejected release?', [h('div', { class: 'primary' }, r.title), h('div', null, 'Rejected because: ' + r.rejections.join('; '))], 'Grab anyway'))) return;
  const res = await act('/api/releases/grab', { app: r.app, guid: r.guid, indexerId: r.indexerId }, `Sent to the download client: ${r.title}`, btn);
  if (res) btn.replaceWith(tag('Grabbed', 'ok'));
}

function releaseTable(items) {
  return table(['Release', 'Indexer', 'Quality', h('th', { class: 'r' }, 'Size'), h('th', { class: 'r hide-sm' }, 'Age'), h('th', { class: 'r' }, 'Peers'), h('th', { class: 'r hide-sm' }, 'Score'), ''],
    items.map((r) => h('tr', { class: r.rejected ? 'dim' : null },
      h('td', { class: 'name' }, h('div', { class: 't', title: r.title }, r.title),
        r.rejections.length ? h('div', { class: 's bad-text', title: r.rejections.join(' · ') }, r.rejections.join(' · '))
          : h('div', { class: 's' }, [r.group, (r.languages || []).join(', ')].filter(Boolean).join(' · '))),
      h('td', { class: 'tight' }, r.indexer, ' ', tag(r.protocol === 'torrent' ? 'Torrent' : 'Usenet', r.protocol === 'torrent' ? 'info' : '')),
      h('td', { class: 'tight muted' }, r.quality || ''),
      h('td', { class: 'r' }, fmt.bytes(r.size)),
      h('td', { class: 'r hide-sm' }, r.age != null ? fmt.dur(r.age * 3600) : ''),
      h('td', { class: 'r' }, r.protocol === 'torrent' ? `${r.seeders ?? '–'} / ${r.leechers ?? '–'}` : '–'),
      h('td', { class: 'r hide-sm' }, r.score ? String(r.score) : ''),
      h('td', { class: 'tight r' }, button(r.rejected ? 'Grab…' : 'Grab', (b) => grabRelease(r, b), r.rejected ? 'text small' : 'primary small', 'file_download')))));
}

async function manualSearch(params, title) {
  const body = h('div', { class: 'stack' }, empty('Searching every indexer. This can take up to a minute…', 'hourglass_empty'));
  const p = openDialog({ title: `Releases · ${title}`, body, wide: true, buttons: [{ label: 'Close' }] });
  try {
    const qs = Object.entries(params).map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join('&');
    const r = await api('/api/releases?' + qs);
    const ok = r.items.filter((x) => !x.rejected).length;
    fill(body, r.items.length ? [h('div', { class: 'muted' }, `${r.items.length} releases, ${ok} accepted by your quality profile.`), releaseTable(r.items)]
      : empty('No releases found on any indexer.', 'search_off'));
  } catch (e) {
    fill(body, errBox('Search failed', { error: e.message }));
  }
  return p;
}

/* ------------------------------------------------------------ item details (library) */

async function openItem(app, id) {
  let it;
  try { it = await api(`/api/item?app=${encodeURIComponent(app)}&id=${encodeURIComponent(id)}`); } catch (e) { return toast(e.message, true); }
  const backdrop = h('div', { class: 'backdrop' });
  if (it.fanart) backdrop.style.backgroundImage = `url("${it.fanart.replace(/"/g, '%22')}")`;
  const meta = [it.year, it.runtime ? `${it.runtime} min` : null, it.network || it.studio, it.status,
    it.size ? fmt.bytes(it.size) : null, it.quality, it.kind === 'series' ? `${it.episodes || 0} / ${it.episodesTotal || 0} episodes` : null].filter(Boolean);
  const link = svcUrl(app) && it.slug ? `${svcUrl(app)}/${app === 'radarr' ? 'movie' : 'series'}/${it.slug}` : null;
  const name = app === 'radarr' ? 'Radarr' : 'Sonarr';
  const seasons = (it.seasons || []).filter((s) => s.total || s.number > 0).map((s) => listItem({
    title: s.number ? `Season ${s.number}` : 'Specials',
    secondary: `${s.have} of ${s.total} episodes${s.monitored ? '' : ' · not monitored'}`,
    extra: progress(s.total ? s.have / s.total : 0, s.total && s.have >= s.total ? 'ok' : ''),
    aside: [iconBtn('search', `Search season ${s.number}`, (b) => act('/api/item/search', { app, id, season: s.number }, `Searching ${it.title} season ${s.number}`, b)),
      iconBtn('travel_explore', `Pick a release for season ${s.number}`, () => manualSearch({ app, seriesId: id, seasonNumber: s.number }, `${it.title} · season ${s.number}`))],
  }));
  await openDialog({
    detail: true,
    body: [backdrop,
      h('div', { class: 'head' }, card({ title: it.title, poster: it.poster, icon: kindIcon(app), indicator: it.hasFile ? 'check' : null }),
        h('div', { class: 'stack' }, h('h2', null, it.title), h('div', { class: 'meta' }, meta.map((m) => h('span', null, String(m))),
          it.monitored ? null : tag('Not monitored', 'warn')))),
      h('p', { class: 'overview' }, it.overview || 'No description available.'),
      it.path ? h('p', { class: 'overview faint' }, it.path) : null,
      seasons.length ? h('div', { class: 'detail-list' }, h('div', { class: 'list' }, seasons)) : null],
    buttons: [
      ...(link ? [{ label: `Open in ${name}`, keepOpen: true, onclick: () => window.open(link, '_blank', 'noopener') }] : []),
      ...(app === 'radarr' ? [{ label: 'Pick a release', keepOpen: true, onclick: () => manualSearch({ app, movieId: id }, it.title) }] : []),
      { label: app === 'radarr' ? 'Search now' : 'Search missing', keepOpen: true, onclick: () => act('/api/item/search', { app, id }, `Searching for ${it.title}`) },
      { label: 'Close', cls: 'primary' }],
  });
}

/* ------------------------------------------------------------ library & stats */

const L = { filter: '', kind: 'all', limit: 120, items: [] };

function mountLibrary(root) {
  L.limit = 120;
  fill(root, h('div', { id: 'lib-stats', class: 'view' }, empty('Loading…', 'hourglass_empty')),
    section('Browse', h('div', { class: 'stack' },
      h('div', { class: 'toolbar' }, h('label', { class: 'search-field' }, ic('search'),
        h('input', { type: 'search', placeholder: 'Filter your library', value: L.filter, 'aria-label': 'Filter library', oninput: (e) => { L.filter = e.target.value; L.limit = 120; drawLibrary(); } }))),
      Object.assign(chipGroup([['all', 'All'], ['movie', 'Movies'], ['series', 'Shows'], ['missing', 'Missing'], ['unmonitored', 'Not monitored']],
        L.kind, (v) => { L.kind = v; L.limit = 120; drawLibrary(); }), { id: 'lib-kinds' }),
      h('div', { id: 'lib-grid', class: 'stack' }))));
}

function drawLibrary() {
  const host = $('#lib-grid');
  if (!host) return;
  const f = L.filter.trim().toLowerCase();
  const rows = L.items.filter((x) => (L.kind === 'all' || x.kind === L.kind
    || (L.kind === 'missing' && x.monitored && !x.hasFile) || (L.kind === 'unmonitored' && !x.monitored))
    && (!f || (x.title || '').toLowerCase().includes(f)))
    .sort((a, b) => (a.title || '').localeCompare(b.title || ''));
  const shown = rows.slice(0, L.limit);
  fill(host, h('div', { class: 'muted' }, `${rows.length} title${rows.length === 1 ? '' : 's'}`),
    rows.length ? grid(shown.map((x) => card({
      title: x.title, poster: x.poster, icon: kindIcon(x.kind), sub: [x.year, x.monitored ? null : 'not monitored', x.hasFile ? null : 'missing'].filter(Boolean).join(' · '),
      indicator: x.hasFile ? 'check' : null, onclick: () => openItem(x.app, x.id),
    }))) : empty('Nothing matches.', 'search_off'),
    rows.length > shown.length ? h('div', null, button(`Show more (${rows.length - shown.length} hidden)`, () => { L.limit += 240; drawLibrary(); })) : null);
}

/** Horizontal bars, one series: value label outside the bar end, name on the left. rows: [{label, value, text}] */
function hbars(rows) {
  const max = Math.max(1, ...rows.map((r) => r.value));
  return h('div', { class: 'hbars', role: 'list' }, rows.map((r) => h('div', { class: 'hbar', role: 'listitem', title: `${r.label}: ${r.text}`, tabindex: '0', 'aria-label': `${r.label}: ${r.text}` },
    h('span', { class: 'hbar-label ellipsis' }, r.label),
    h('span', { class: 'hbar-track' }, h('i', { style: { width: `${Math.max(1, (r.value / max) * 100)}%` } })),
    h('span', { class: 'hbar-value num' }, r.text))));
}

/** Columns for a short time series (months), one series, labelled on hover/focus and with the peak value shown. */
function columns(rows) {
  const max = Math.max(1, ...rows.map((r) => r.value));
  return h('div', { class: 'cols-chart', role: 'list' }, rows.map((r) => h('div', { class: 'col', role: 'listitem', tabindex: '0', title: `${r.label}: ${r.value}`, 'aria-label': `${r.label}: ${r.value}` },
    h('span', { class: 'col-value num' }, r.value === max || rows.length <= 6 ? String(r.value) : ''),
    h('span', { class: 'col-bar' }, h('i', { style: { height: `${Math.max(2, (r.value / max) * 100)}%` } })),
    h('span', { class: 'col-label' }, r.short))));
}

function statsBlock(st) {
  if (isErr(st)) return errBox('Library stats', st);
  const t = st.totals;
  const total = t.movieSize + t.seriesSize;
  const errs = Object.entries(st.errors || {}).map(([app, e]) => errBox(app, { error: e }));
  return [...errs,
    h('div', { class: 'grid stats' },
      stat('movie', fmt.num(t.movies), `Movies · ${fmt.bytes(t.movieSize)}`),
      stat('tv', fmt.num(t.series), `Shows · ${fmt.num(t.episodes)} episodes · ${fmt.bytes(t.seriesSize)}`),
      stat('storage', fmt.bytes(total), 'Total on disk'),
      stat('manage_search', fmt.num(t.missing), 'Movies released but missing', '#wanted'),
      stat('block', fmt.num(t.unmonitored), 'Not monitored')),
    h('div', { class: 'grid cols' },
      h('div', { class: 'paper' }, h('h3', null, ic('folder_open'), 'Space by folder'),
        hbars(st.roots.map((r) => ({ label: r.path, value: r.size, text: `${fmt.bytes(r.size)} · ${r.count}` })))),
      h('div', { class: 'paper' }, h('h3', null, ic('bar_chart'), 'Movie quality'),
        st.quality.length ? hbars(st.quality.slice(0, 8).map((q) => ({ label: q.name, value: q.count, text: fmt.num(q.count) }))) : empty('No movie files yet.')),
      h('div', { class: 'paper' }, h('h3', null, ic('insights'), 'Added per month'),
        st.added.length ? columns(st.added.map((a) => {
          const d = new Date(a.month + '-01T12:00');
          return { label: d.toLocaleDateString(undefined, { month: 'long', year: 'numeric' }), short: d.toLocaleDateString(undefined, { month: 'narrow' }), value: a.count };
        })) : empty('Nothing added in the last year.'))),
    section('Largest', scroller(st.largest.map((x) => card({
      title: x.title, poster: x.poster, icon: kindIcon(x.kind), sub: fmt.bytes(x.size), onclick: () => openItem(x.app, x.id),
    }))))];
}

function renderLibrary([idx, st]) {
  L.items = isErr(idx) ? [] : idx.items;
  fill($('#lib-stats'), keep('lib-stats', st, () => h('div', { class: 'view' }, statsBlock(st))));
  drawLibrary();
}

/* ------------------------------------------------------------ private tracker */

const TR_TAG = { at_risk: ['At risk', 'bad'], downloading: ['Downloading', 'info'], seeding: ['On track', 'ok'], met: ['Done', 'ok'] };

function renderTracker(d) {
  if (isErr(d)) return [errBox('qBittorrent', d)];
  MIN_SEED_HOURS = d.rule.min_seed_hours;
  const s = d.summary;
  const need = d.rule.min_seed_hours;
  const limitText = (m) => (m == null ? 'no limit' : m >= 1440 ? `${Math.round(m / 1440)} days` : `${Math.round(m / 60)} h`);
  const checks = [
    { ok: d.global_limit.ok, text: `Global seeding limit: ${limitText(d.global_limit.minutes)}${d.global_limit.action ? `, then ${d.global_limit.action.toLowerCase()}` : ''}` },
    ...d.categories.map((c) => ({ ok: c.ok, text: `Category ${c.name}: ${c.inherits ? 'uses the global limit' : limitText(c.minutes)}${!c.inherits && c.minutes != null ? `, then ${c.action.toLowerCase()}` : ''}` })),
  ];
  return [
    h('div', { class: 'grid stats' },
      stat('gpp_maybe', String(s.at_risk), 'At risk of breaking the rule'),
      stat('timer', String(s.seeding), `Seeding, on track for ${need} h`),
      stat('gpp_good', String(s.met), `Reached ${need} h`),
      stat('arrow_downward', String(s.downloading), 'Still downloading'),
      stat('swap_horiz', d.ratio != null ? d.ratio.toFixed(2) : '–', `Ratio · ↑ ${fmt.bytes(d.uploaded)} ↓ ${fmt.bytes(d.downloaded)}`)),
    alertBox(checks.every((c) => c.ok) ? 'info' : 'warning', [
      h('b', null, `Rule: seed every torrent at least ${need} h within ${d.rule.window_days} days of finishing.`),
      h('ul', null, checks.map((c) => h('li', null, c.ok ? '✓ ' : '⚠ ', c.text, c.ok ? '' : ` (shorter than ${need} h)`)))]),
    d.torrents.length ? table(['', 'Torrent', 'Status', 'Seeded', h('th', { class: 'r' }, 'Deadline'), h('th', { class: 'r' }, 'Ratio'), h('th', { class: 'hide-sm' }, 'Limit')],
      d.torrents.map((t) => {
        const [label, cls] = TR_TAG[t.status];
        const frac = Math.min(1, t.seeded / t.need);
        return h('tr', null,
          h('td', { class: 'tight' }, h('span', { class: 'dot ' + (t.tracker_ok ? 'ok' : 'bad'), title: t.tracker_ok ? `Tracker ${t.tracker} working` : 'Tracker not working' })),
          nameCell(t.name, t.why || [t.category, t.tracker].filter(Boolean).join(' · ')),
          h('td', { class: 'tight' }, tag(label, cls)),
          h('td', { class: 'tight' }, h('div', { class: 'stack' }, progress(frac, t.status === 'at_risk' ? 'bad' : frac >= 1 ? 'ok' : ''),
            h('span', { class: 'muted num' }, `${Math.floor(t.seeded / 3600)} / ${need} h`))),
          h('td', { class: 'r', title: t.deadline ? new Date(t.deadline * 1000).toLocaleString() : null },
            t.status === 'met' ? '–' : t.deadline ? fmt.rel(new Date(t.deadline * 1000).toISOString()) : '–'),
          h('td', { class: 'r' }, t.ratio.toFixed(2)),
          h('td', { class: 'muted hide-sm tight' }, t.limit_minutes == null ? 'none' : `${limitText(t.limit_minutes)} (${t.limit_source})`));
      })) : empty('No private-tracker torrents in qBittorrent.', 'shield'),
  ];
}

/* ------------------------------------------------------------ subtitles */

function subtitleBlock(key, label, data) {
  if (isErr(data)) return errBox(label, data);
  const kind = key === 'episodes' ? 'series' : 'movies';
  return section(label, data.items.length ? h('div', { class: 'list' }, data.items.map((x) => listItem({
    lead: h('div', { class: 'thumb ' + bgFor(x.title) }, ic(key === 'episodes' ? 'tv' : 'movie')),
    title: x.title, primary: [x.title, x.sub ? h('span', { class: 'muted' }, ' · ' + x.sub) : null], secondary: x.release || '',
    aside: x.missing.map((m) => button(`${m.code}${m.forced ? ' forced' : ''}${m.hi ? ' HI' : ''}`, (b) => act('/api/subtitles/search',
      { kind: x.kind, seriesId: x.seriesId, episodeId: x.episodeId, radarrId: x.radarrId, language: m.code, forced: m.forced, hi: m.hi },
      `Bazarr is searching ${m.name} subtitles for ${x.title}`, b), 'small', 'search')),
  }))) : empty(`No ${label.toLowerCase()} are missing subtitles.`, 'check_circle'), {
    count: data.total,
    actions: data.total ? button('Search all', (b) => act('/api/subtitles/search', { all: kind }, `Bazarr is searching all missing ${label.toLowerCase()} subtitles`, b), 'text small', 'manage_search') : null,
  });
}

function renderSubtitles(d) {
  return [h('div', { class: 'muted' }, 'Click a language to make Bazarr search for that subtitle now.'),
    subtitleBlock('episodes', 'Episodes', d.episodes), subtitleBlock('movies', 'Movies', d.movies)];
}

/* ------------------------------------------------------------ maintenance: backups & updates */

const BACKUP_CMD = { sonarr: 'backup', radarr: 'backup', prowlarr: 'backup' };
const UPD_TAG = { update: ['Update available', 'warn'], current: ['Up to date', 'ok'], pinned: ['Pinned', ''], unknown: ['Unknown', ''] };

function renderMaintenance(d) {
  const out = [];
  if (isErr(d.backups)) out.push(errBox('Backups', d.backups));
  else {
    out.push(section('Backups', table(['App', 'Latest backup', h('th', { class: 'r' }, 'Size'), h('th', { class: 'r' }, 'Kept'), ''], d.backups.map((b) => {
      const age = b.latest ? (Date.now() - new Date(b.latest.time)) / 86400000 : null;
      return h('tr', null,
        h('td', { class: 'tight' }, b.app[0].toUpperCase() + b.app.slice(1)),
        b.error ? h('td', { class: 'bad-text' }, b.error)
          : h('td', null, b.latest ? [fmt.rel(b.latest.time), ' ', age > 8 ? tag('Old', 'warn') : null] : tag('None yet', 'warn')),
        h('td', { class: 'r' }, b.latest ? fmt.bytes(b.latest.size) : ''),
        h('td', { class: 'r' }, b.count != null ? String(b.count) : ''),
        h('td', { class: 'tight r' }, BACKUP_CMD[b.app] ? button('Back up now', (btn) => act('/api/command', { app: b.app, name: BACKUP_CMD[b.app] }, `${b.app} backup started`, btn), 'text small', 'backup') : null));
    }))));
  }
  if (isErr(d.updates)) out.push(errBox('Image updates', d.updates));
  else {
    const n = d.updates.items.filter((x) => x.status === 'update').length;
    out.push(section('Image updates', h('div', { class: 'stack' },
      h('div', { class: 'muted' }, `${n ? `${n} container${n === 1 ? ' has' : 's have'} a newer image.` : 'All checked images are current.'} Checked ${fmt.rel(new Date(d.updates.checked * 1000).toISOString())}. arrhub only checks; pull and recreate with docker compose (or Dockhand) when it suits you.`),
      table(['Container', 'Image', 'Status', h('th', { class: 'hide-sm' }, 'Details')], d.updates.items.map((u) => {
        const [label, cls] = UPD_TAG[u.status] || [u.status, ''];
        return h('tr', null, h('td', { class: 'tight' }, u.name), nameCell(u.image), h('td', { class: 'tight' }, tag(label, cls)), h('td', { class: 'muted hide-sm' }, u.detail));
      }))), { actions: button('Check again', async (b) => { b.disabled = true; try { await api('/api/maintenance?refresh=1'); toast('Checked the registries'); refresh(); } catch (e) { toast(e.message, true); } b.disabled = false; }, 'text small', 'refresh') }));
  }
  return out;
}

/* ------------------------------------------------------------ notifications */

const NOTIFY_EXAMPLE = `"notifications": {
  "targets": [
    {"type": "ntfy", "url": "https://ntfy.sh/your-secret-topic"},
    {"type": "gotify", "url": "https://gotify.example.com", "token": "app-token"},
    {"type": "discord", "url": "https://discord.com/api/webhooks/..."}
  ]
}`;

function renderNotifications(d) {
  return [
    d.targets.length
      ? section('Delivered to', h('div', { class: 'list' }, d.targets.map((t) => listItem({ lead: h('span', { class: 'dot ok' }), title: t.type, secondary: t.target + (t.token ? ' · with token' : '') }))),
        { actions: button('Send test', (b) => act('/api/notifications/test', {}, (r) => `Test sent to ${r.count} target${r.count === 1 ? '' : 's'}`, b), 'text small', 'send') })
      : alertBox('info', [h('b', null, 'No notification targets yet. '), 'Add ntfy, Gotify or Discord to config/arrhub/config.json, then restart arrhub:', h('pre', { class: 'code' }, NOTIFY_EXAMPLE)]),
    section('Problems right now', d.active.length ? h('div', { class: 'list' }, d.active.map((a) => listItem({
      lead: h('span', { class: 'dot bad' }), title: a.title, secondary: `since ${fmt.rel(new Date(a.since * 1000).toISOString())}`,
    }))) : empty('Nothing is wrong.', 'check_circle'), { count: d.active.length }),
    section('What triggers a notification', h('div', { class: 'toolbar' }, d.events.map((e) => tag(e.title, e.on ? 'ok' : '')))),
    section('Recently sent', d.log.length ? h('div', { class: 'list' }, d.log.map((l) => listItem({
      lead: h('span', { class: 'dot ' + (l.errors.length ? 'bad' : 'ok') }), title: l.title,
      secondary: [l.message, l.errors.length ? `failed: ${l.errors.join('; ')}` : null].filter(Boolean).join(' · '),
      aside: h('span', { class: 'faint num' }, fmt.rel(new Date(l.time * 1000).toISOString())),
    }))) : empty('Nothing sent yet.', 'notifications')),
    healSection(d.heal),
    h('div', { class: 'muted' }, `Checks run every ${d.interval} s. Low disk space means under ${d.disk_free_gb} GB free.`),
  ];
}

/* ------------------------------------------------------------ Wizarr invites (Requests page) */

async function createInvite(servers) {
  const days = h('select', null, [[1, '1 day'], [7, '1 week'], [30, '1 month'], [0, 'Never']].map(([v, l]) => h('option', { value: v, selected: v === 7 }, l)));
  const server = servers.length > 1 ? h('select', null, servers.map((s) => h('option', { value: s.id }, s.name))) : null;
  const picked = await openDialog({
    title: 'Create an invite',
    body: [h('label', { class: 'field' }, 'Link expires after', days), server ? h('label', { class: 'field' }, 'Server', server) : null,
      h('div', { class: 'muted' }, 'The person opens the link, creates their Jellyfin account and gets the setup guide.')],
    buttons: [{ label: 'Cancel' }, { label: 'Create', cls: 'primary', value: () => ({ days: Number(days.value) || null, server_ids: server ? [Number(server.value)] : [] }) }],
  });
  if (!picked) return;
  try {
    const r = await api('/api/invites', picked);
    const input = h('input', { type: 'text', value: r.url || r.code, readOnly: true, 'aria-label': 'Invite link' });
    await openDialog({
      title: 'Invite ready', body: [input, h('div', { class: 'muted' }, r.expires ? `Expires ${fmt.date(r.expires)}.` : 'Does not expire.')],
      buttons: [{ label: 'Copy link', cls: 'primary', keepOpen: true, onclick: () => { input.select(); (navigator.clipboard ? navigator.clipboard.writeText(input.value) : Promise.reject()).then(() => toast('Link copied')).catch(() => toast('Select the link and copy it', true)); } }, { label: 'Close' }],
    });
    refresh();
  } catch (e) { toast(e.message, true); }
}

function renderInvites(d) {
  if (!d) return null;
  if (isErr(d)) return errBox('Invites', d);
  if (!d.configured) {
    return section('Invites', alertBox('info', ['Create Wizarr invite links from here: add a Wizarr API key (Wizarr → Settings → API keys) as ',
      h('code', null, 'services.wizarr.api_key'), ' in config/arrhub/config.json and restart arrhub.']));
  }
  return section('Invites', d.invites.length ? h('div', { class: 'list' }, d.invites.map((i) => listItem({
    lead: h('span', { class: 'dot ' + (i.used ? '' : 'ok') }), title: i.code,
    secondary: [i.used ? `used${i.usedBy ? ' by ' + i.usedBy : ''}` : 'not used yet', i.expires ? `expires ${fmt.date(i.expires)}` : 'no expiry'].join(' · '),
    aside: [i.url ? iconBtn('content_copy', 'Copy link', () => (navigator.clipboard ? navigator.clipboard.writeText(i.url).then(() => toast('Link copied')) : toast(i.url))) : null,
      iconBtn('delete', 'Delete invite', async (b) => { if (await confirmDlg('Delete this invite?', i.code, 'Delete', true)) act('/api/invites/delete', { id: i.id }, 'Invite deleted', b); })],
  }))) : empty('No invites yet.', 'person_add'), { count: d.invites.length, actions: button('Create invite', () => createInvite(d.servers || []), 'text small', 'person_add') });
}

/* ------------------------------------------------------------ Jellyfin rows (home) */

function jellyfinRow(jf) {
  if (!jf || isErr(jf)) return null;
  const rec = jf.recent;
  if (isErr(rec)) return errBox('Jellyfin', rec);
  return keep('jf-recent', rec, () => section('Recently added to Jellyfin', rec.length ? scroller(rec.map((x) => card({
    title: x.title, poster: `/api/jfimg?id=${x.id}&h=330`, icon: kindIcon(x.kind),
    sub: [x.sub, fmt.rel(x.added)].filter(Boolean).join(' · '),
    onclick: svcUrl('jellyfin') ? () => window.open(`${svcUrl('jellyfin')}/web/#/details?id=${x.id}`, '_blank', 'noopener') : null,
  }))) : empty('Nothing new in Jellyfin.', 'video_library'), { href: svcUrl('jellyfin') || null }));
}

function watchedPanel(jf) {
  const w = jf && !isErr(jf) ? jf.watched : null;
  return h('div', { class: 'paper' }, h('h3', null, ic('history'), 'Watched lately'),
    !w ? h('div', { class: 'muted' }, 'Jellyfin activity is not available.')
      : isErr(w) ? h('div', { class: 'muted' }, w.error)
        : w.length ? h('div', { class: 'stack' }, w.slice(0, 8).map((x) => h('div', { class: 'toolbar' },
          h('div', { class: 'grow ellipsis', title: x.title }, x.title), h('span', { class: 'muted ellipsis' }, `${x.user} · ${fmt.rel(x.date)}`))))
          : empty('Nobody has watched anything recently.', 'live_tv'));
}
