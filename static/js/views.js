'use strict';
/* arrhub views: home, downloads, discover, calendar, wanted, requests, indexers, containers, activity. */

/* ------------------------------------------------------------ overview (home) */

const QUICK = [
  ['Search missing movies', 'manage_search', { app: 'radarr', name: 'search_missing' }, 'Radarr is searching for all missing movies'],
  ['Search missing episodes', 'manage_search', { app: 'sonarr', name: 'search_missing' }, 'Sonarr is searching for all missing episodes'],
  ['RSS sync', 'rss_feed', [{ app: 'radarr', name: 'rss' }, { app: 'sonarr', name: 'rss' }], 'RSS sync started in Radarr and Sonarr'],
  ['Refresh metadata', 'sync', [{ app: 'radarr', name: 'refresh' }, { app: 'sonarr', name: 'refresh' }], 'Refreshing all movies and series'],
  ['Scan Jellyfin library', 'video_library', { app: 'jellyfin', name: 'scan' }, 'Jellyfin library scan started'],
  ['Sync indexers to apps', 'dns', { app: 'prowlarr', name: 'sync' }, 'Prowlarr is syncing indexers'],
  ['Back up *arr configs', 'backup', [{ app: 'radarr', name: 'backup' }, { app: 'sonarr', name: 'backup' }, { app: 'prowlarr', name: 'backup' }], 'Backups started'],
];

async function runQuick(cmds, msg, btn) {
  btn.disabled = true;
  try {
    for (const c of [].concat(cmds)) await api('/api/command', c);
    toast(msg);
  } catch (e) { toast(e.message, true); }
  btn.disabled = false;
}

function searchOne(app, id, title, btn) {
  return act('/api/wanted/search', { app, ids: [].concat(id) }, `Searching for ${title}`, btn);
}

function renderOverview([ov, cal, hist, jf, trk]) {
  const out = [];
  const services = Array.isArray(ov.services) ? ov.services : [];
  const conts = Array.isArray(ov.containers) ? ov.containers : [];
  const byName = Object.fromEntries(conts.map((c) => [c.name, c]));

  // problems first
  const problems = [];
  for (const s of services) {
    if (!s.ok) problems.push(['error', `${s.label} is not responding: ${s.error}`]);
    for (const i of s.issues || []) if (i.level !== 'notice') problems.push([i.level === 'error' ? 'error' : 'warning', `${s.label}: ${i.text}`]);
  }
  for (const c of conts) {
    if (c.state !== 'running') problems.push(['error', `Container ${c.name} is ${c.state} (${c.status})`]);
    else if (c.health === 'unhealthy') problems.push(['error', `Container ${c.name} is unhealthy`]);
  }
  for (const k of ['services', 'containers', 'disks']) if (isErr(ov[k])) problems.push(['warning', `Could not load ${k}: ${ov[k].error}`]);
  if (problems.length) {
    out.push(alertBox(problems.some((p) => p[0] === 'error') ? 'error' : 'warning', h('ul', null, problems.map((p) => h('li', null, p[1])))));
  }

  // stats
  const c = isErr(ov.counts) ? {} : ov.counts || {};
  const tr = ov.transfer || {};
  const qb = isErr(tr.qbittorrent) ? null : tr.qbittorrent;
  const sb = isErr(tr.sabnzbd) ? null : tr.sabnzbd;
  const n = (x) => (typeof x === 'number' ? fmt.num(x) : '–');
  const lib = c.library && !isErr(c.library) ? c.library : {};
  const subs = c.subtitles && !isErr(c.subtitles) ? c.subtitles : {};
  const reqs = c.requests && !isErr(c.requests) ? c.requests : {};
  const qn = [c.queue_movies, c.queue_episodes].reduce((a, q) => a + (q && !isErr(q) ? q.totalCount || 0 : 0), 0);
  const prefs = homePrefs();
  const blocks = {};
  const tiles = {
    down: () => stat('arrow_downward', fmt.speed((qb ? qb.dl : 0) + (sb ? sb.dl : 0)), 'Downloading', '#downloads'),
    up: () => stat('arrow_upward', fmt.speed(qb ? qb.up : 0), 'Seeding', '#downloads'),
    queue: () => stat('downloading', String(qn), 'In import queue', '#downloads'),
    streams: () => stat('live_tv', String(Array.isArray(ov.streams) ? ov.streams.length : '–'), 'Now streaming'),
    missing: () => stat('manage_search', `${n(c.missing_movies)} / ${n(c.missing_episodes)}`, 'Missing movies / episodes', '#wanted'),
    requests: () => stat('how_to_reg', n(reqs.pending), 'Requests to approve', '#requests'),
    subs: () => stat('subtitles', `${n(subs.movies)} / ${n(subs.episodes)}`, 'Subtitles wanted', '#subtitles'),
    tracker: () => stat('shield', trk && !isErr(trk) && trk.summary ? String(trk.summary.at_risk) : '–', 'Tracker torrents at risk', '#tracker'),
    library: () => stat('video_library', `${n(lib.movies)} / ${n(lib.series)}`, `Movies / shows · ${n(lib.episodes)} episodes`, svcUrl('jellyfin'), true),
  };
  const shownTiles = HOME_TILES.map(([k]) => k).filter((k) => !prefs.tiles.includes(k));
  blocks.stats = shownTiles.length ? h('div', { class: 'grid stats' }, shownTiles.map((k) => tiles[k]())) : null;

  // poster rows, Jellyfin home style
  if (isErr(cal)) blocks.coming = errBox('Coming up', cal);
  else {
    const today = new Date(); today.setHours(0, 0, 0, 0);
    const up = cal.items.filter((it) => new Date(it.date) >= today).slice(0, 30);
    blocks.coming = (keep('ov-up', up, () => section('Coming up', up.length ? scroller(up.map((it) => card({
      title: it.title, poster: it.poster, icon: kindIcon(it.app),
      sub: it.app === 'sonarr' ? `${fmt.day(it.date)} ${fmt.time(it.date)} · ${epCode(it.sub)}` : `${fmt.day(it.date)} · ${it.sub}`,
      indicator: it.have ? 'check' : null, onclick: () => { location.hash = '#calendar'; },
    }))) : empty('Nothing airing or releasing in the next 7 days.', 'calendar_month'), { href: '#calendar' })));
  }
  if (isErr(hist)) blocks.imported = errBox('Recently imported', hist);
  else {
    const seen = new Set();
    const recent = hist.items.filter((x) => x.event === 'Imported' && !seen.has(x.title + x.sub) && seen.add(x.title + x.sub)).slice(0, 24);
    blocks.imported = (keep('ov-recent', recent.map((x) => [x.title, x.sub, x.date, x.poster]), () => section('Recently imported', recent.length ? scroller(recent.map((x) => card({
      title: x.title, poster: x.poster, icon: kindIcon(x.app), indicator: 'check',
      sub: [x.sub ? epCode(x.sub) : x.quality, fmt.rel(x.date)].filter(Boolean).join(' · '),
      onclick: () => { location.hash = '#activity'; },
    }))) : empty('Nothing imported recently.', 'history'), { href: '#activity' })));
  }
  blocks.jellyfin = jellyfinRow(jf);

  // services / streams / storage / vpn
  const svcPanel = h('div', { class: 'paper flush' }, h('h3', null, ic('dns'), 'Services'), services.map((s) => {
    const cont = byName[s.key] || byName[s.key === 'authentik' ? 'authentik-server' : s.key];
    const worst = !s.ok ? 'bad' : (s.issues || []).some((i) => i.level === 'error') ? 'bad' : (s.issues || []).some((i) => i.level !== 'notice') ? 'warn' : 'ok';
    return listItem({
      href: svcUrl(s.key), lead: h('span', { class: 'dot ' + worst }), title: s.label,
      secondary: s.ok ? [s.role, s.version ? `v${s.version}` : null].filter(Boolean).join(' · ') : (cont && cont.state !== 'running' ? `container ${cont.state}` : `not responding: ${s.error}`),
      extra: (s.issues || []).length ? h('div', { class: 'messages' }, s.issues.map((i) => i.text).join(' · ')) : null,
      aside: s.ok ? h('span', { class: 'faint num' }, `${s.ms} ms`) : null,
    });
  }));

  const streams = Array.isArray(ov.streams) ? ov.streams : [];
  const streamPanel = h('div', { class: 'paper' }, h('h3', null, ic('live_tv'), 'Now playing'),
    isErr(ov.streams) ? h('div', { class: 'muted' }, ov.streams.error)
      : streams.length ? h('div', { class: 'stack' }, streams.map((s) => h('div', { class: 'stack' },
        h('div', { class: 'toolbar' }, h('div', { class: 'grow ellipsis', title: s.title }, s.title), tag(s.paused ? 'Paused' : s.method || 'Playing', s.method === 'Transcode' ? 'warn' : 'ok')),
        progress(s.progress), h('div', { class: 'muted' }, `${s.user} · ${s.client} on ${s.device}`))))
        : empty('Nobody is watching right now.', 'live_tv'));

  const disks = Array.isArray(ov.disks) ? ov.disks : [];
  const diskPanel = h('div', { class: 'paper' }, h('h3', null, ic('storage'), 'Storage'), h('div', { class: 'stack' }, disks.map((d) => {
    const used = 1 - d.free / d.total;
    return h('div', { class: 'stack' },
      h('div', { class: 'toolbar' }, h('span', { class: 'grow' }, d.path === '/data' ? 'Media' : d.path === '/' ? 'System / configs' : d.path),
        h('span', { class: 'muted num' }, `${fmt.bytes(d.free)} free of ${fmt.bytes(d.total)}`)),
      progress(used, used > 0.92 ? 'bad' : used > 0.8 ? 'warn' : ''));
  })));

  const vpnName = SESSION.vpn || 'gluetun';
  const glu = byName[vpnName];
  const vpnPanel = h('div', { class: 'paper' }, h('h3', null, ic('vpn_lock'), 'VPN & torrent client'), qb ? h('dl', { class: 'kv' },
    h('dt', null, 'Public address'), h('dd', { class: 'num' }, qb.ip || 'unknown'),
    h('dt', null, 'Incoming connections'), h('dd', null, tag(qb.status === 'connected' ? 'Connectable' : qb.status, qb.status === 'connected' ? 'ok' : 'bad')),
    h('dt', null, vpnName), h('dd', null, glu ? tag(glu.health || glu.state, glu.health === 'healthy' ? 'ok' : glu.state === 'running' ? 'warn' : 'bad') : '–'),
    h('dt', null, 'This session'), h('dd', { class: 'num' }, `↓ ${fmt.bytes(qb.session_dl)} · ↑ ${fmt.bytes(qb.session_up)}`))
    : h('div', { class: 'muted' }, isErr(tr.qbittorrent) ? tr.qbittorrent.error : 'No data'));

  blocks.panels = (h('div', { class: 'grid cols' }, svcPanel, h('div', { class: 'stack' }, streamPanel, vpnPanel), h('div', { class: 'stack' }, diskPanel, watchedPanel(jf))));

  blocks.quick = section('Quick actions', h('div', { class: 'actions' },
    QUICK.map(([label, icon, cmds, msg]) => button(label, (b) => runQuick(cmds, msg, b), '', icon))));
  for (const k of prefs.order) if (!prefs.hidden.includes(k) && blocks[k]) out.push(blocks[k]);
  return out;
}

/* ------------------------------------------------------------ downloads */

const T = { filter: '', group: 'all', sort: 'added', sel: new Set(), limit: 100, rows: [] };

function tGroup(s) {
  if (s === 'error' || s === 'missingFiles') return 'error';
  if (/^(stopped|paused)/.test(s)) return 'paused';
  if (/UP$/.test(s) || s === 'uploading') return 'seeding';
  return 'downloading';
}
const T_LABEL = {
  downloading: 'Downloading', forcedDL: 'Downloading', stalledDL: 'Stalled', metaDL: 'Fetching metadata', forcedMetaDL: 'Fetching metadata',
  queuedDL: 'Queued', checkingDL: 'Checking', allocating: 'Allocating', uploading: 'Seeding', forcedUP: 'Seeding', stalledUP: 'Seeding',
  queuedUP: 'Queued', checkingUP: 'Checking', stoppedDL: 'Paused', pausedDL: 'Paused', stoppedUP: 'Stopped', pausedUP: 'Stopped',
  error: 'Error', missingFiles: 'Missing files', moving: 'Moving', checkingResumeData: 'Checking',
};
const T_SORT = {
  added: (a, b) => b.added_on - a.added_on,
  name: (a, b) => a.name.localeCompare(b.name),
  size: (a, b) => b.size - a.size,
  progress: (a, b) => a.progress - b.progress,
  down: (a, b) => b.dlspeed - a.dlspeed,
  up: (a, b) => b.upspeed - a.upspeed,
  ratio: (a, b) => b.ratio - a.ratio,
  seeded: (a, b) => a.seeding_time - b.seeding_time,
};

function torrentRows() {
  const f = T.filter.trim().toLowerCase();
  return T.rows.filter((t) => (T.group === 'all' || tGroup(t.state) === T.group)
    && (!f || t.name.toLowerCase().includes(f) || (t.category || '').toLowerCase().includes(f) || (t.tracker || '').includes(f)))
    .sort(T_SORT[T.sort]);
}

async function removeTorrents(hashes) {
  const picked = T.rows.filter((t) => hashes.includes(t.hash));
  const early = picked.filter((t) => t.private && t.seeding_time < MIN_SEED_HOURS * 3600);
  const files = h('input', { type: 'checkbox' });
  const ok = await openDialog({
    title: `Remove ${picked.length} torrent${picked.length === 1 ? '' : 's'}?`,
    body: [
      h('div', { class: 'primary' }, picked.slice(0, 6).map((t) => h('div', { class: 'ellipsis' }, t.name)), picked.length > 6 ? h('div', { class: 'muted' }, `…and ${picked.length - 6} more`) : null),
      early.length ? h('div', { class: 'warnbox' }, ic('warning'), h('span', null, `${early.length} of these ${early.length === 1 ? 'is a private-tracker torrent that has' : 'are private-tracker torrents that have'} seeded for less than ${MIN_SEED_HOURS} h. Removing ${early.length === 1 ? 'it' : 'them'} now breaks the tracker's seeding rule.`)) : null,
      h('label', { class: 'check' }, files, 'Also delete the downloaded files from disk'),
    ],
    buttons: [{ label: 'Cancel' }, { label: 'Remove', cls: 'danger', value: () => ({ deleteFiles: files.checked }) }],
  });
  if (!ok) return;
  const r = await act('/api/torrents', { action: 'delete', hashes, deleteFiles: ok.deleteFiles }, (x) => `Removed ${x.count} torrent(s)`);
  if (r) hashes.forEach((x) => T.sel.delete(x));
}

function torrentBulk(action, btn) {
  const hashes = [...T.sel];
  if (!hashes.length) return toast('Select torrents first', true);
  if (action === 'delete') return removeTorrents(hashes);
  return act('/api/torrents', { action, hashes }, (r) => `${action[0].toUpperCase() + action.slice(1)}: ${r.count} torrent(s)`, btn);
}

function drawTorrents() {
  const host = $('#torrents');
  if (!host) return;
  const rows = torrentRows();
  const shown = rows.slice(0, T.limit);
  const groups = { all: T.rows.length, downloading: 0, seeding: 0, paused: 0, error: 0 };
  for (const t of T.rows) groups[tGroup(t.state)]++;
  $('#tgroups').redraw(T.group, groups);
  $('#tsel').textContent = T.sel.size ? `${T.sel.size} selected` : `${rows.length} torrent${rows.length === 1 ? '' : 's'}`;

  const all = h('input', {
    type: 'checkbox', title: 'Select all shown', 'aria-label': 'Select all shown', checked: shown.length > 0 && shown.every((t) => T.sel.has(t.hash)),
    onchange: (e) => { shown.forEach((t) => (e.target.checked ? T.sel.add(t.hash) : T.sel.delete(t.hash))); drawTorrents(); },
  });
  const body = shown.map((t) => {
    const g = tGroup(t.state);
    const seedH = t.seeding_time / 3600;
    return h('tr', { class: T.sel.has(t.hash) ? 'selected' : null },
      h('td', { class: 'tight' }, h('input', {
        type: 'checkbox', checked: T.sel.has(t.hash), 'aria-label': 'Select ' + t.name,
        onchange: (e) => { if (e.target.checked) T.sel.add(t.hash); else T.sel.delete(t.hash); drawTorrents(); },
      })),
      nameCell(t.name, [t.category, t.tracker, t.private ? 'private' : null].filter(Boolean).join(' · ')),
      h('td', { class: 'tight' }, tag(T_LABEL[t.state] || t.state, g === 'error' ? 'bad' : g === 'paused' ? 'warn' : g === 'seeding' ? 'ok' : 'info')),
      h('td', { class: 'tight' }, t.progress >= 1 ? h('span', { class: 'muted' }, 'Done') : h('div', { class: 'stack' }, progress(t.progress), h('span', { class: 'muted num' }, `${fmt.pct(t.progress)} · ${fmt.dur(t.eta)}`))),
      h('td', { class: 'r' }, fmt.bytes(t.size)),
      h('td', { class: 'r' }, t.dlspeed ? fmt.speed(t.dlspeed) : ''),
      h('td', { class: 'r' }, t.upspeed ? fmt.speed(t.upspeed) : ''),
      h('td', { class: 'r' }, (t.ratio || 0).toFixed(2)),
      h('td', { class: 'r', title: t.private && seedH < MIN_SEED_HOURS && t.progress >= 1 ? `Needs ${MIN_SEED_HOURS} h on the private tracker` : null },
        t.progress >= 1 ? h('span', { class: t.private && seedH < MIN_SEED_HOURS ? 'faint' : null }, fmt.dur(t.seeding_time)) : ''));
  });
  fill(host,
    rows.length ? table([h('th', { class: 'tight' }, all), 'Name', 'State', 'Progress', h('th', { class: 'r' }, 'Size'), h('th', { class: 'r' }, 'Down'),
      h('th', { class: 'r' }, 'Up'), h('th', { class: 'r' }, 'Ratio'), h('th', { class: 'r' }, 'Seeded')], body) : empty('No torrents match.', 'search_off'),
    rows.length > shown.length ? h('div', null, button(`Show more (${rows.length - shown.length} hidden)`, () => { T.limit += 200; drawTorrents(); })) : null);
}

function mountDownloads(root) {
  T.limit = 100;
  fill(root,
    h('div', { id: 'dl-stuck' }),
    h('div', { id: 'dl-queue' }),
    h('div', { id: 'dl-sab' }),
    section('Torrents', h('div', { class: 'stack' },
      h('div', { class: 'toolbar' },
        h('label', { class: 'search-field' }, ic('search'), h('input', { type: 'search', placeholder: 'Filter by name, category or tracker', value: T.filter, 'aria-label': 'Filter torrents', oninput: (e) => { T.filter = e.target.value; T.limit = 100; drawTorrents(); } })),
        h('select', { 'aria-label': 'Sort torrents', onchange: (e) => { T.sort = e.target.value; drawTorrents(); } },
          [['added', 'Newest first'], ['name', 'Name'], ['size', 'Largest'], ['progress', 'Least complete'], ['down', 'Download speed'], ['up', 'Upload speed'], ['ratio', 'Highest ratio'], ['seeded', 'Shortest seed time']]
            .map(([v, l]) => h('option', { value: v, selected: v === T.sort }, l)))),
      Object.assign(chipGroup([['all', 'All'], ['downloading', 'Downloading'], ['seeding', 'Seeding'], ['paused', 'Paused'], ['error', 'Error']], T.group, (v) => { T.group = v; T.limit = 100; drawTorrents(); }), { id: 'tgroups' }),
      h('div', { class: 'toolbar' },
        h('span', { id: 'tsel', class: 'muted grow' }),
        button('Resume', (b) => torrentBulk('resume', b), 'text small', 'play_arrow'),
        button('Pause', (b) => torrentBulk('pause', b), 'text small', 'pause'),
        button('Recheck', (b) => torrentBulk('recheck', b), 'text small', 'refresh'),
        button('Reannounce', (b) => torrentBulk('reannounce', b), 'text small', 'sync'),
        button('Remove', () => torrentBulk('delete'), 'text small danger', 'delete')),
      h('div', { id: 'torrents', class: 'stack' }))));
}

async function removeQueueItem(q) {
  const block = h('input', { type: 'checkbox' });
  const client = h('input', { type: 'checkbox', checked: true });
  const ok = await openDialog({
    title: 'Remove from queue?',
    body: [h('div', { class: 'primary' }, q.release || q.title),
      h('label', { class: 'check' }, client, 'Remove from the download client too'),
      h('label', { class: 'check' }, block, 'Blocklist this release and search for another')],
    buttons: [{ label: 'Cancel' }, { label: 'Remove', cls: 'danger', value: () => ({ blocklist: block.checked, removeFromClient: client.checked }) }],
  });
  if (ok) act('/api/queue/remove', { app: q.app, id: q.id, ...ok }, 'Removed from queue');
}

function renderDownloads([d, stuck]) {
  fill($('#dl-stuck'), renderStuck(stuck));
  // import queue (what Sonarr/Radarr are tracking)
  const q = d.queue;
  if (isErr(q)) fill($('#dl-queue'), errBox('Import queue', q));
  else {
    const errs = Object.entries(q.errors || {}).map(([app, e]) => errBox(app, { error: e }));
    fill($('#dl-queue'), section('Import queue', h('div', { class: 'stack' }, errs, q.items.length ? h('div', { class: 'list' }, q.items.map((x) => {
      const frac = x.size ? 1 - x.left / x.size : 0;
      const st = x.tracked === 'error' ? 'bad' : x.tracked === 'warning' ? 'warn' : 'info';
      return listItem({
        poster: x.poster, title: x.title, icon: kindIcon(x.app),
        secondary: [x.sub, x.release].filter(Boolean).join(' · '),
        extra: [x.messages.length ? h('div', { class: 'messages' }, x.messages.join(' · ')) : null,
          h('div', { class: 'toolbar' }, h('div', { class: 'grow' }, progress(frac, st === 'info' ? '' : st)), h('span', { class: 'faint num' }, `${fmt.pct(frac)} of ${fmt.bytes(x.size)}${x.timeleft ? ' · ' + x.timeleft : ''}`))],
        aside: [h('span', { class: 'hide-sm' }, tag(x.state || x.status, st)), iconBtn('delete', 'Remove from queue', () => removeQueueItem(x))],
      });
    })) : empty('Nothing is waiting to be imported.', 'check_circle')), { count: q.items.length }));
  }

  // usenet
  const s = d.sab;
  if (isErr(s)) fill($('#dl-sab'), errBox('SABnzbd', s));
  else {
    fill($('#dl-sab'), section(`Usenet${s.paused ? ' · paused' : s.speed ? ' · ' + fmt.speed(s.speed) : ''}`,
      s.slots.length ? h('div', { class: 'list' }, s.slots.map((x) => listItem({
        lead: wrapThumb(null, x.name, 'cloud_download'), title: x.name,
        secondary: [x.cat && x.cat !== '*' ? x.cat : null, x.status].filter(Boolean).join(' · '),
        extra: h('div', { class: 'toolbar' }, h('div', { class: 'grow' }, progress(x.progress, x.status === 'Paused' ? 'warn' : '')), h('span', { class: 'faint num' }, `${fmt.pct(x.progress)} of ${fmt.bytes(x.size)}${x.timeleft ? ' · ' + x.timeleft : ''}`)),
        aside: [
          iconBtn(x.status === 'Paused' ? 'play_arrow' : 'pause', x.status === 'Paused' ? 'Resume' : 'Pause', (b) => act('/api/sab', { action: x.status === 'Paused' ? 'resume' : 'pause', id: x.id }, 'Done', b)),
          iconBtn('delete', 'Delete', async () => { if (await confirmDlg('Delete this download?', x.name, 'Delete', true)) act('/api/sab', { action: 'delete', id: x.id }, 'Deleted'); }),
        ],
      }))) : empty('The usenet queue is empty.', 'cloud_download'),
      { count: s.slots.length, actions: button(s.paused ? 'Resume all' : 'Pause all', (b) => act('/api/sab', { action: s.paused ? 'resume_all' : 'pause_all' }, s.paused ? 'SABnzbd resumed' : 'SABnzbd paused', b), 'text small', s.paused ? 'play_arrow' : 'pause') }));
  }

  // torrents
  if (isErr(d.torrents)) fill($('#torrents'), errBox('qBittorrent', d.torrents));
  else {
    T.rows = d.torrents;
    const live = new Set(T.rows.map((t) => t.hash));
    for (const x of [...T.sel]) if (!live.has(x)) T.sel.delete(x);
    drawTorrents();
  }
  if (d.transfer && G.ov) { G.ov.transfer = d.transfer; drawChips(G.ov); }
}

/* ------------------------------------------------------------ discover (search & add) */

const A = { q: '', timer: null, opts: null };

function mountDiscover(root) {
  const input = h('input', {
    type: 'search', placeholder: 'Search for a movie or show to add', value: A.q, 'aria-label': 'Search movies and shows',
    oninput: (e) => { A.q = e.target.value; clearTimeout(A.timer); A.timer = setTimeout(refresh, 500); },
    onkeydown: (e) => { if (e.key === 'Enter') { clearTimeout(A.timer); refresh(); } },
  });
  fill(root, h('label', { class: 'search-field big' }, ic('search'), input),
    h('div', { id: 'results', class: 'view' }, empty('Loading what’s trending…', 'trending_up')));
  setTimeout(() => input.focus(), 0);
}

async function openDetail(r) {
  const isMovie = r.kind === 'movie';
  let o = null;
  if (!r.inLibrary) {
    try {
      if (!A.opts) A.opts = await api('/api/options');
      o = A.opts[isMovie ? 'radarr' : 'sonarr'];
      if (isErr(o)) throw new Error(o.error);
    } catch (e) { return toast(e.message, true); }
  }
  const field = (label, el) => h('label', { class: 'field' }, label, el);
  const sel = (items, val) => h('select', null, items.map(([v, l]) => h('option', { value: v, selected: String(v) === String(val) }, l)));
  let form = null;
  let collect = null;
  if (o) {
    const last = remember(r.kind) || {};
    const animeRoot = o.roots.find((x) => /anime/i.test(x.path));
    const lastRoot = o.roots.some((x) => x.path === last.root) ? last.root : null;
    const plainRoot = o.roots.find((x) => !/anime/i.test(x.path)) || o.roots[0];
    const defRoot = !isMovie && r.anime && animeRoot ? animeRoot.path
      : !isMovie ? (lastRoot && !/anime/i.test(lastRoot) ? lastRoot : plainRoot.path)
        : lastRoot || o.roots[0].path;
    const root = sel(o.roots.map((x) => [x.path, `${x.path}  (${fmt.bytes(x.free)} free)`]), defRoot);
    const profile = sel(o.profiles.map((p) => [p.id, p.name]), last.profileId ?? o.profiles[0].id);
    const search = h('input', { type: 'checkbox', checked: last.search !== false });
    const monitor = sel([['all', 'All episodes'], ['future', 'Future episodes only'], ['missing', 'Missing episodes'], ['firstSeason', 'First season'], ['lastSeason', 'Latest season'], ['pilot', 'Pilot only'], ['none', 'None']], last.monitor || 'all');
    const stype = sel([['standard', 'Standard'], ['anime', 'Anime'], ['daily', 'Daily']], r.anime ? 'anime' : 'standard');
    const avail = sel([['released', 'Released'], ['inCinemas', 'In cinemas'], ['announced', 'Announced']], last.availability || 'released');
    form = h('div', { class: 'form' }, field('Root folder', root), field('Quality profile', profile),
      isMovie ? field('Minimum availability', avail) : [field('Monitor', monitor), field('Series type', stype)],
      h('label', { class: 'check' }, search, 'Start searching right away'));
    collect = () => ({ root: root.value, profileId: Number(profile.value), search: search.checked, monitor: monitor.value, seriesType: stype.value, availability: avail.value });
  }
  const backdrop = h('div', { class: 'backdrop' });
  if (r.fanart) backdrop.style.backgroundImage = `url("${r.fanart.replace(/"/g, '%22')}")`;
  const meta = [r.year, r.runtime ? `${r.runtime} min` : null, r.meta || null].filter(Boolean);
  const status = r.inLibrary ? tag(r.have ? 'In library' : 'In library · not downloaded', r.have ? 'ok' : 'warn') : null;
  const picked = await openDialog({
    detail: true, wide: false,
    body: [backdrop,
      h('div', { class: 'head' }, card({ title: r.title, poster: r.poster, icon: kindIcon(r.kind), indicator: r.have ? 'check' : null }),
        h('div', { class: 'stack' }, h('h2', null, r.title), h('div', { class: 'meta' }, meta.map((m) => h('span', null, String(m))), status))),
      h('p', { class: 'overview' }, r.overview || 'No description available.'),
      form],
    buttons: form ? [{ label: 'Cancel' }, { label: isMovie ? 'Add movie' : 'Add show', cls: 'primary', value: collect }] : [{ label: 'Close' }],
  });
  if (!picked) return;
  remember(r.kind, { root: picked.root, profileId: picked.profileId, search: picked.search, monitor: picked.monitor, availability: picked.availability });
  const res = await act('/api/add', { kind: r.kind, id: r.id, ...picked }, (x) => `Added ${x.title} to ${x.app === 'radarr' ? 'Radarr' : 'Sonarr'}`);
  if (res) { r.inLibrary = true; memo.clear(); }
}

function renderDiscover(d) {
  if (!d) return;
  if (d.lists) return renderTrending(d);
  const out = [];
  for (const [key, label] of [['movies', 'Movies'], ['series', 'Shows']]) {
    const list = d[key];
    if (isErr(list)) { out.push(errBox(`${label} search failed`, list)); continue; }
    if (!list.length) continue;
    out.push(section(label, grid(list.map((r) => card({
      title: r.title, poster: r.poster, icon: kindIcon(r.kind),
      sub: [r.year, r.inLibrary ? (r.have ? 'In library' : 'In library · not downloaded') : null].filter(Boolean).join(' · '),
      indicator: r.inLibrary ? (r.have ? 'check' : { icon: 'hourglass_empty', cls: 'warn', title: 'In library, not downloaded yet' }) : null,
      center: r.inLibrary ? null : { icon: 'add', label: `Add ${r.title}`, onclick: () => openDetail(r) },
      onclick: () => openDetail(r),
    }))), { count: list.length }));
  }
  fill($('#results'), out.length ? out : empty(`Nothing found for “${A.q}”.`, 'search_off'));
}

/* ------------------------------------------------------------ calendar */

const C = { days: Number(remember('days')) || 14, mode: remember('calmode') || 'list', month: null };

const monthStart = () => { const d = C.month || new Date(); return new Date(d.getFullYear(), d.getMonth(), 1); };
const gridStart = () => { const m = monthStart(); return new Date(m.getFullYear(), m.getMonth(), 1 - ((m.getDay() + 6) % 7)); };

function mountCalendar(root) {
  const modes = chipGroup([['list', 'List'], ['month', 'Month']], C.mode, (v) => { C.mode = v; remember('calmode', v); mountCalendar(root); refresh(); });
  const shift = (n) => { const m = monthStart(); C.month = new Date(m.getFullYear(), m.getMonth() + n, 1); mountCalendar(root); refresh(); };
  const ctrl = C.mode === 'list'
    ? chipGroup([[7, 'Week'], [14, '2 weeks'], [30, 'Month']], C.days, (v) => { C.days = v; remember('days', v); refresh(); })
    : h('div', { class: 'toolbar' }, iconBtn('chevron_left', 'Previous month', () => shift(-1)),
      h('h2', { class: 'cal-title' }, monthStart().toLocaleDateString(undefined, { month: 'long', year: 'numeric' })),
      iconBtn('chevron_right', 'Next month', () => shift(1)), button('Today', () => { C.month = null; mountCalendar(root); refresh(); }, 'text small'));
  fill(root, h('div', { class: 'toolbar' }, modes, ctrl), h('div', { id: 'cal', class: 'view' }, empty('Loading…', 'hourglass_empty')));
}

function calendarLoad() {
  if (C.mode === 'month') return api(`/api/calendar?start=${gridStart().toLocaleDateString('sv')}&days=42`);
  return api('/api/calendar?days=' + C.days);
}

function calItem(it) {
  return h('div', { class: 'cal-item ' + (it.app === 'sonarr' ? 'tv' : 'movie') + (it.have ? ' have' : ''), title: `${it.title} · ${it.sub}` },
    h('span', { class: 'ellipsis' }, it.app === 'sonarr' ? `${it.title} ${epCode(it.sub)}` : it.title));
}

function renderMonth(d) {
  const byDay = new Map();
  for (const it of d.items) {
    const key = new Date(it.date).toLocaleDateString('sv');
    if (!byDay.has(key)) byDay.set(key, []);
    byDay.get(key).push(it);
  }
  const start = gridStart();
  const month = monthStart().getMonth();
  const today = new Date().toLocaleDateString('sv');
  const heads = [...Array(7)].map((_, i) => h('div', { class: 'cal-head' }, new Date(2024, 0, 1 + i).toLocaleDateString(undefined, { weekday: 'short' })));
  const cells = [...Array(42)].map((_, i) => {
    const day = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i);
    const key = day.toLocaleDateString('sv');
    const items = byDay.get(key) || [];
    const more = items.length - 3;
    return h('div', { class: 'cal-cell' + (day.getMonth() !== month ? ' out' : '') + (key === today ? ' today' : '') },
      h('div', { class: 'cal-day' }, String(day.getDate())),
      items.slice(0, 3).map(calItem),
      more > 0 ? h('button', { class: 'cal-more', type: 'button', onclick: () => openDialog({
        title: fmt.day(items[0].date), body: h('div', { class: 'list' }, items.map((it) => listItem({ poster: it.poster, icon: kindIcon(it.app), title: it.title, secondary: it.sub, aside: it.have ? tag('Downloaded', 'ok') : null }))),
        buttons: [{ label: 'Close' }],
      }) }, `+${more} more`) : null);
  });
  return h('div', { class: 'cal-grid' }, heads, cells);
}

function renderCalendar(d) {
  const errs = Object.entries(d.errors || {}).map(([app, e]) => errBox(app, { error: e }));
  if (C.mode === 'month') return fill($('#cal'), errs, keep('calm-' + gridStart().toISOString(), d.items, () => renderMonth(d)));
  const days = new Map();
  for (const it of d.items) {
    const key = new Date(it.date).toLocaleDateString('sv');
    if (!days.has(key)) days.set(key, []);
    days.get(key).push(it);
  }
  fill($('#cal'), errs, keep('cal-' + C.days, d.items, () => h('div', { class: 'view' }, days.size ? [...days.values()].map((items) => section(fmt.day(items[0].date), scroller(items.map((it) => {
    const past = new Date(it.date) < Date.now();
    return card({
      title: it.title, poster: it.poster, icon: kindIcon(it.app),
      sub: it.app === 'sonarr' ? `${fmt.time(it.date)} · ${epCode(it.sub)}` : it.sub,
      indicator: it.have ? 'check' : past ? { icon: 'error', cls: 'warn', title: 'Aired but not downloaded' } : null,
      actions: it.have ? null : [{ icon: 'search', label: `Search for ${it.title}`, onclick: (b) => searchOne(it.app, it.id, it.title, b) }],
    });
  })), { count: items.length })) : empty('Nothing scheduled in this period.', 'calendar_month'))));
}

/* ------------------------------------------------------------ wanted */

function showEpisodes(group) {
  return openDialog({
    title: group.title,
    body: h('div', { class: 'list' }, group.items.map((it) => listItem({
      title: epCode(it.sub), secondary: [it.sub.split(' · ').slice(1).join(' · '), it.date ? fmt.date(it.date) : null].filter(Boolean).join(' · '),
      aside: [iconBtn('search', 'Search', (b) => searchOne('sonarr', it.id, `${group.title} ${epCode(it.sub)}`, b)),
        iconBtn('travel_explore', 'Pick a release', () => manualSearch({ app: 'sonarr', episodeId: it.id }, `${group.title} ${epCode(it.sub)}`))],
    }))),
    buttons: [{ label: 'Search all', cls: 'primary', keepOpen: true, onclick: () => searchOne('sonarr', group.items.map((i) => i.id), group.title) }, { label: 'Close' }],
  });
}

function renderWanted(d) {
  const out = [];
  const mv = d.radarr;
  if (isErr(mv)) out.push(errBox('Movies', mv));
  else {
    out.push(keep('wanted-mv', mv, () => section('Movies', mv.items.length ? grid(mv.items.map((it) => card({
      title: it.title, poster: it.poster, icon: 'movie',
      sub: it.sub === 'Released' ? `Released ${it.date ? fmt.rel(it.date) : ''}`.trim() : it.date ? `Out ${fmt.date(it.date)}` : 'Not released yet',
      center: { icon: 'search', label: `Search for ${it.title}`, onclick: (b) => searchOne('radarr', it.id, it.title, b) },
      actions: [{ icon: 'travel_explore', label: `Pick a release for ${it.title}`, onclick: () => manualSearch({ app: 'radarr', movieId: it.id }, it.title) }],
    }))) : empty('No movies missing.', 'check_circle'), {
      count: mv.total,
      actions: mv.total ? button('Search all', (b) => act('/api/command', { app: 'radarr', name: 'search_missing' }, 'Searching for all missing movies', b), 'text small', 'manage_search') : null,
    })));
  }
  const tv = d.sonarr;
  if (isErr(tv)) out.push(errBox('Episodes', tv));
  else {
    const groups = new Map();
    for (const it of tv.items) {
      const k = it.seriesId ?? it.title;
      if (!groups.has(k)) groups.set(k, { title: it.title, poster: it.poster, items: [] });
      groups.get(k).items.push(it);
    }
    out.push(keep('wanted-tv', tv, () => section('Shows', groups.size ? grid([...groups.values()].map((g) => card({
      title: g.title, poster: g.poster, icon: 'tv', indicator: g.items.length,
      sub: g.items.length === 1 ? epCode(g.items[0].sub) : `${g.items.length} episodes missing`,
      center: { icon: 'search', label: `Search ${g.items.length} episode(s) of ${g.title}`, onclick: (b) => searchOne('sonarr', g.items.map((i) => i.id), g.title, b) },
      onclick: () => showEpisodes(g),
    }))) : empty('No episodes missing.', 'check_circle'), {
      count: tv.total,
      actions: tv.total ? button('Search all', (b) => act('/api/command', { app: 'sonarr', name: 'search_missing' }, 'Searching for all missing episodes', b), 'text small', 'manage_search') : null,
    })));
    if (tv.total > tv.items.length) out.push(h('div', { class: 'muted' }, `Showing the ${tv.items.length} most recent of ${tv.total} missing episodes.`));
  }
  return out;
}

/* ------------------------------------------------------------ requests */

const REQ_LABEL = (r) => (r.media === 'available' ? 'Available' : r.status === 'declined' ? 'Declined' : r.status === 'failed' ? 'Failed' : r.media === 'partially available' ? 'Partly available' : 'Processing');

function renderRequests(d) {
  const pending = d.items.filter((r) => r.status === 'pending');
  const rest = d.items.filter((r) => r.status !== 'pending');
  const title = (r) => `${r.title}${r.year ? ` (${r.year})` : ''}`;
  const seasons = (r) => (r.kind === 'tv' && r.seasons.length ? `Season ${r.seasons.join(', ')}` : null);
  const c = d.count;
  return [
    keep('req-pending', pending, () => section('Waiting for approval', pending.length ? grid(pending.map((r) => card({
      title: title(r), poster: r.poster, icon: kindIcon(r.kind),
      sub: [r.by, seasons(r), r.is4k ? '4K' : null, fmt.rel(r.date)].filter(Boolean).join(' · '),
      footer: [
        button('Approve', (b) => act('/api/requests/act', { id: r.id, action: 'approve' }, `Approved ${r.title}`, b), 'primary small'),
        button('Decline', (b) => act('/api/requests/act', { id: r.id, action: 'decline' }, `Declined ${r.title}`, b), 'small'),
      ],
    }))) : empty('No requests are waiting for approval.', 'check_circle'), { count: pending.length })),
    keep('req-recent', [rest, c], () => section('Recent requests', rest.length ? grid(rest.map((r) => card({
      title: title(r), poster: r.poster, icon: kindIcon(r.kind),
      sub: [REQ_LABEL(r), r.by, fmt.rel(r.date)].filter(Boolean).join(' · '),
      indicator: r.media === 'available' ? 'check' : r.status === 'declined' || r.status === 'failed' ? { icon: 'block', cls: 'bad', title: REQ_LABEL(r) } : null,
    }))) : empty('No requests yet.', 'inbox'), { count: c ? `${fmt.num(c.total)} total · ${fmt.num(c.processing)} processing` : null })),
  ];
}

/* ------------------------------------------------------------ indexers */

async function testIndexers(btn) {
  btn.disabled = true;
  try {
    const r = await api('/api/indexers/test', {});
    if (r.failed.length) await openDialog({ title: `${r.failed.length} of ${r.tested} indexers failed`, body: r.failed.map((f) => h('div', null, h('b', null, f.name), ': ', f.error || 'failed')), buttons: [{ label: 'Close' }] });
    else toast(`All ${r.tested} indexers passed`);
  } catch (e) { toast(e.message, true); }
  btn.disabled = false;
  refresh();
}

function renderIndexers(d) {
  return [d.items.length ? table(['', 'Indexer', 'Type', h('th', { class: 'r' }, 'Queries'), h('th', { class: 'r' }, 'Grabs'), h('th', { class: 'r' }, 'Failed'), h('th', { class: 'r' }, 'Avg response')],
    d.items.map((i) => {
      const blocked = i.disabledTill && new Date(i.disabledTill) > Date.now();
      return h('tr', null,
        h('td', { class: 'tight' }, h('span', { class: 'dot ' + (!i.enabled ? '' : blocked ? 'bad' : 'ok'), title: !i.enabled ? 'Disabled' : blocked ? 'Failing' : 'OK' })),
        nameCell(i.name, !i.enabled ? 'Disabled' : blocked ? `Backing off until ${fmt.time(i.disabledTill)} after failures` : i.lastFailure ? `Last failure ${fmt.rel(i.lastFailure)}` : ''),
        h('td', { class: 'tight muted' }, `${i.protocol} · ${i.privacy}`),
        h('td', { class: 'r' }, fmt.num(i.queries)), h('td', { class: 'r' }, fmt.num(i.grabs)), h('td', { class: 'r' }, fmt.num(i.failures)),
        h('td', { class: 'r' }, i.avgMs != null ? `${i.avgMs} ms` : '–'));
    })) : empty('No indexers configured in Prowlarr.', 'dns')];
}

/* ------------------------------------------------------------ containers */

async function showLogs(name) {
  const pre = h('pre', { class: 'logs' }, 'Loading…');
  const tail = h('select', { 'aria-label': 'Lines' }, [100, 300, 1000, 2000].map((n) => h('option', { value: n, selected: n === 300 }, `${n} lines`)));
  const load = async () => {
    try {
      const r = await api(`/api/containers/logs?name=${encodeURIComponent(name)}&tail=${tail.value}`);
      pre.textContent = r.text || '(no output)';
      pre.scrollTop = pre.scrollHeight;
    } catch (e) { pre.textContent = e.message; }
  };
  tail.onchange = load;
  load();
  await openDialog({ title: [h('span', { class: 'grow' }, `Logs · ${name}`), tail], body: pre, wide: true, buttons: [{ label: 'Refresh', keepOpen: true, onclick: load }, { label: 'Close' }] });
}

async function containerAct(c, action, btn) {
  if (action !== 'start') {
    const extra = c.name === (SESSION.vpn || 'gluetun') ? ' The torrent client shares its network and will be restarted as well; torrents pause briefly.'
      : c.name === (SESSION.torrent || 'qbittorrent') ? ' Torrents stop seeding until it is back.' : c.name.startsWith('authentik') ? ' Sign-in through Authentik is unavailable meanwhile.' : '';
    const verb = action[0].toUpperCase() + action.slice(1);
    if (!(await confirmDlg(`${verb} ${c.name}?`, `This will ${action} the ${c.name} container.${extra}`, verb, action === 'stop'))) return;
  }
  act('/api/containers/act', { name: c.name, action }, (r) => r.note || `${c.name}: ${action} done`, btn);
}

function renderContainers(list) {
  const running = list.filter((c) => c.state === 'running');
  const mem = running.reduce((a, c) => a + (c.mem || 0), 0);
  return [
    h('div', { class: 'muted' }, `${running.length} of ${list.length} running · ${fmt.bytes(mem)} memory in use`),
    table(['', 'Container', 'State', h('th', { class: 'r' }, 'CPU'), h('th', { class: 'r' }, 'Memory'), h('th', { class: 'hide-sm' }, 'Image'), h('th', { class: 'r' }, '')], list.map((c) => {
      const bad = c.state !== 'running' || c.health === 'unhealthy';
      return h('tr', null,
        h('td', { class: 'tight' }, h('span', { class: 'dot ' + (bad ? 'bad' : c.health === 'health: starting' ? 'warn' : 'ok') })),
        nameCell(c.name, c.status),
        h('td', { class: 'tight' }, tag(c.health || c.state, bad ? 'bad' : c.health === 'health: starting' ? 'warn' : 'ok')),
        h('td', { class: 'r' }, c.cpu != null ? `${c.cpu.toFixed(1)}%` : ''),
        h('td', { class: 'r' }, c.mem != null ? fmt.bytes(c.mem) : ''),
        h('td', { class: 'name hide-sm' }, h('div', { class: 's', title: c.image }, c.image)),
        h('td', { class: 'tight r' },
          iconBtn('article', `Logs of ${c.name}`, () => showLogs(c.name)),
          c.state === 'running' ? iconBtn('restart_alt', `Restart ${c.name}`, (b) => containerAct(c, 'restart', b))
            : iconBtn('play_arrow', `Start ${c.name}`, (b) => containerAct(c, 'start', b)),
          c.state === 'running' && !c.protected ? iconBtn('stop', `Stop ${c.name}`, (b) => containerAct(c, 'stop', b)) : null));
    })),
  ];
}

/* ------------------------------------------------------------ activity */

function renderHistory(d) {
  const cls = { Grabbed: 'info', Imported: 'ok', Failed: 'bad', Deleted: 'warn' };
  const errs = Object.entries(d.errors || {}).map(([app, e]) => errBox(app, { error: e }));
  return [...errs, d.items.length ? h('div', { class: 'list' }, d.items.map((x) => listItem({
    poster: x.poster, title: x.title, icon: kindIcon(x.app),
    primary: [x.title, x.sub ? h('span', { class: 'muted' }, ' · ' + x.sub) : null],
    secondary: [x.release, x.detail].filter(Boolean).join(' · '),
    aside: [x.quality ? h('span', { class: 'hide-sm' }, tag(x.quality)) : null, tag(x.event, cls[x.event] || ''),
      h('span', { class: 'faint num hide-sm', title: new Date(x.date).toLocaleString() }, fmt.rel(x.date))],
  }))) : empty('No activity yet.', 'history')];
}
