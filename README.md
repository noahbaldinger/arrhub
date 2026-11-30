# arrhub

One web console for a self-hosted media stack, styled after the Jellyfin 12 web client.
Instead of jumping between a dozen tabs, arrhub shows the whole stack in one place and lets you act on it.

It works with **Sonarr, Radarr, Prowlarr, Bazarr, Seerr, qBittorrent (optionally behind gluetun), SABnzbd, Jellyfin,
Wizarr and Authentik**, plus the Docker containers that run them. Every app is optional: pages for apps you don't run
are hidden.

## Features

| Page | What you get |
| --- | --- |
| **Home** | Service health, speeds, VPN status, storage, now playing; rows of upcoming, recently imported and recently added (Jellyfin) titles; who watched what. **Customise** hides and reorders rows and number tiles (saved per browser) |
| **Discover** | Trending and popular titles you don't have yet (from Seerr), requested with one click; search Radarr and Sonarr at once and add movies or shows |
| **Library** | Stats (space per folder, movie quality, additions per month, largest titles) and a poster grid; each title opens details with search and per-season actions |
| **Calendar** | Upcoming episodes and releases as a list or a month grid |
| **Shows** | Season premieres coming, seasons that just started, shows airing soon, shows waiting for a new season, and shows that ended in the last year |
| **Languages** | Which movies and episodes lack audio or subtitles in a language you pick. Audio comes from the files' tracks, subtitles from Bazarr (embedded and external) |
| **Wanted** | Missing movies and episodes: search with one click, or pick a specific release yourself |
| **Requests** | Approve or decline Seerr requests; create, copy and delete Wizarr invite links |
| **Subtitles** | Missing subtitles from Bazarr; search one language or everything |
| **Downloads** | Stuck downloads with one-click replace, the import queue, SABnzbd and qBittorrent with bulk actions |
| **Traffic** | Downloaded per month (Usenet and torrents, stacked) and uploaded per month, plus the private-tracker ratio over time. Each chart has a table view |
| **Tracker** | Private-tracker seeding rule per torrent (default: 120 h within 21 days): seed time, deadline, ratio, and share limits that would break the rule |
| **Activity, Indexers, Containers** | Grab/import history, Prowlarr status and tests, container stats, logs and restarts |
| **Maintenance** | Latest backup per app, and which container images have a newer version (it only checks, never pulls) |
| **Notifications** | ntfy, Gotify or Discord messages when something breaks and when it recovers; the self-healing rules and what they did |

Also: a read-only **guest page** at `/guest` with a "do we have it?" search (see below), self-healing (see below), quick search (`Ctrl+K` or `/`), dark/light/auto theme, live updates, and it installs as an app on a phone
(over HTTPS).

## How it works

- **No dependencies.** Python standard library only, no build step. The backend is the `hub/` package (`server.py` starts it);
  the front end is plain HTML, CSS and JavaScript in `static/`.
- **Two containers** from the same image (`ghcr.io/noahbaldinger/arrhub`, or the stock `python:3.13-alpine` with this
  folder mounted read-only):

| Container | Job |
| --- | --- |
| `arrhub` | The web app on port 8484. Read-only file system, no capabilities, no Docker socket. |
| `arrhub-docker` | `dockerproxy.py`: the only thing holding the Docker socket. It allows listing containers, logs, stats, image metadata and start/stop/restart, and refuses everything else (create, exec, delete, file access…). Only `arrhub` can reach it, over a private internal network. |

- **Config** lives in `config/arrhub/config.json` (API keys, password hash, settings). It holds secrets and is never part
  of this repo. `discover.py` creates it by reading each app's own config files.

## Setup

arrhub runs next to your stack in the same Docker Compose project and reaches the apps by their container names
(`http://sonarr:8989`, …). `discover.py` reads the API keys from the apps' own config files. It expects one folder per
app in a stack config folder (`sonarr/config.xml`, `radarr/config.xml`, `prowlarr/config.xml`,
`bazarr/config/config.yaml`, `sabnzbd/sabnzbd.ini`, `seerr/settings.json`). If your layout differs, skip it and write
`config.json` by hand (see [Settings](#settings)).

1. Put this repo next to your `docker-compose.yaml` as `arrhub/` and create the state folder:
   ```sh
   git clone https://github.com/noahbaldinger/arrhub.git arrhub
   mkdir -p config/arrhub-state        # must be writable by uid 1000 (the user arrhub runs as)
   ```
2. Collect the API keys and create the config. It prints the generated password:
   ```sh
   python3 arrhub/discover.py ./config      # the folder that holds sonarr/, radarr/, …
   ```
   It writes `./config/arrhub/config.json`. Without Python on the host, run it from the image instead:
   `docker run --rm -u 1000:10 -v "$PWD/config:/stack" ghcr.io/noahbaldinger/arrhub python /app/discover.py /stack`
3. Copy the two services and the network from `docker-compose.example.yml` into your compose file. Set `group_add` on
   `arrhub-docker` to the group of your Docker socket (`stat -c %g /var/run/docker.sock`). Then start them:
   ```sh
   docker compose up -d arrhub
   ```
4. Open `http://<host>:8484` and sign in.

Apps you don't run are simply left out. A service needs a `url` (and an `api_key` for the *arr apps, Bazarr, Seerr,
SABnzbd and Jellyfin); set `"enabled": false` on one to hide it without deleting it.

### Day to day

| Task | How |
| --- | --- |
| Update arrhub | Image: `docker compose pull arrhub arrhub-docker && docker compose up -d`. Mounted folder: `cd arrhub && git pull`, then `docker compose restart arrhub arrhub-docker` |
| Change the password | `python3 arrhub/passwd.py` (`--guest` for the guest page), then restart arrhub. Only a PBKDF2 hash is stored. |
| An app's API key changed | Re-run `discover.py`, then restart. It keeps everything else in `config.json`. |
| Any `config.json` edit | Takes effect after `docker compose restart arrhub` |

## Android app

`android/` is a small native app (about 1 MB) that shows arrhub in its own full-screen web view. It does not hand off to
Firefox or Chrome and keeps its own sign-in.

**Install:** build it yourself (below), then open arrhub in your phone's browser, sign in, and tap **Menu → Get the
Android app**. Open it, and allow installing from that app when Android asks. On first start the app asks for your
arrhub address unless you built it with one.

**Updates:** arrhub serves the newest build itself (`/api/app`, behind the sign-in; with the image, mount `android/dist`
at `/app/android/dist`). The app checks every 6 hours, or when you tap **Menu → Check for app update**, and offers to install
it. The first time, Android asks you to allow arrhub to install apps. The app checks the download's SHA-256, and it only
hands Android an APK with its own package name, signed with the same key as the installed app. A new build is offered as
soon as `android/build.sh` finishes on the server.

**How it behaves:**
- **Sign in with Authentik** opens in a browser tab over the app, where passkeys work (the app's own web view cannot use
  them). Afterwards the tab sends a one-time code back to the app, and the app keeps its own session for 30 days. The
  code only works together with a secret that never leaves the app, so another app that catches it can't use it.
- Jellyfin links start the Jellyfin app if it is installed (official app or Findroid; it opens at its home screen, because
  these apps cannot open a web link). Other links (Sonarr, Seerr, …) open in the app that handles them, or in your browser.
- The Android back button goes back within arrhub.
- On a phone, a bar at the bottom gives one-tap access to Home, Library, Calendar and Downloads; **More** opens the menu.
  The installed web app shows the same bar.
- To change the server address (e.g. `http://192.168.1.10:8484` at home), open **Menu → App settings**, or use the
  screen that appears when arrhub can't be reached.

**Build it yourself.** You only need Docker; the Android SDK is downloaded into a Docker volume on the first run:

```sh
android/build.sh /path/to/signing      # -> android/dist/arrhub.apk
```

The signing folder holds `arrhub-release.jks` and `signing.env` (`ANDROID_KEY_ALIAS`, `ANDROID_KEYSTORE_PASSWORD`,
`ANDROID_KEY_PASSWORD`). Keep it out of git and back it up: Android only accepts an update signed with the same key.
Create a key once with
`keytool -genkeypair -keystore arrhub-release.jks -alias arrhub -keyalg RSA -keysize 4096 -validity 10000`.

Your own build settings go into `android/local.env` (not in git):

```sh
ARRHUB_APP_ID=com.example.arrhub           # package name (default app.arrhub); never change it once installed
ARRHUB_DEFAULT_URL=https://arr.example.com  # address the app opens first (default: it asks)
ARRHUB_AUTH_HOST=auth.example.com           # your Authentik host, so its pages may open inside the app
```

The build runs in two steps: the build step downloads the SDK (checksum-pinned) and compiles with no key present, and the
signing step runs offline with the key mounted read-only. It prints the APK's SHA-256. A signed build also writes
`android/dist/arrhub.json`, which is how arrhub knows there is an update to offer. Without a signing folder you get a
debug-signed `arrhub-debug.apk`. CI compiles the app on every push, but does not sign it.

## iPhone and iPad

There is no iOS app, and none is planned. Apple only lets apps onto an iPhone through its paid developer program
($99 a year), builds need a Mac with Xcode, and a free Apple ID sideload stops working after 7 days. That is not worth it
for a wrapper around a web page.

Use the web app instead: open arrhub in Safari and tap **Share → Add to Home Screen**. It runs full-screen with its
own icon, the bottom bar and a 30-day session, and passkeys work for the Authentik sign-in. If you want a native app
anyway, fork the repo and build it; the server side (`/auth/app` hand-off, `arrhub-app://` links) is already there.

## Settings

Everything below is optional and goes into `config/arrhub/config.json` (comments are only for this README; JSON has none).

```jsonc
{
  "lan_host": "192.168.1.10",            // app links without a public "link" go to http://<lan_host>:<port>
  "services": {
    "sonarr":   { "url": "http://sonarr:8989", "api_key": "...", "port": 8989 },  // how arrhub reaches it; port: LAN link
    "jellyfin": { "link": "https://jellyfin.example.com" },   // public address for the app's link in the menu
    "wizarr":   { "link": "https://wizarr.example.com", "api_key": "..." }  // enables invites
  },
  "public_url": "https://arr.example.com",  // the only origins used as sign-in return address: this and http://<lan_host>:8484
  "password_login": "lan",               // true | false | "lan" (only when not coming through the reverse proxy)
  "guest": { "open": true, "anywhere": true },  // the /guest page; set with passwd.py --guest [--open|--off]
  "trusted_proxies": ["172.16.0.0/12"],  // proxies whose X-Forwarded-* / CF-Connecting-IP headers are believed (default: none)
  "compose_project": "media",            // only show this compose project's containers (default: every container)
  "vpn_container": "gluetun",            // VPN container the torrent client shares a network with (default gluetun)
  "torrent_container": "qbittorrent",    // restarted together with the VPN container (default qbittorrent)
  "oidc": { ... },                       // sign in with Authentik, see below
  "notifications": { ... },              // see below
  "tracker": { "min_seed_hours": 120, "window_days": 21 },
  "stuck":   { "stall_hours": 6, "auto": false },  // auto: replace stalled downloads by itself (never private-tracker ones)
  "heal":    { "vpn": true, "unhealthy": false, "after_min": 10, "cooldown_min": 60, "max_per_day": 4 }  // see Self-healing
}
```

### Sign in with Authentik

1. In Authentik, create an **OAuth2/OpenID provider** (confidential client) with:
   - redirect URIs (strict) `https://<arrhub address>/auth/callback`, plus `http://<lan ip>:8484/auth/callback` if you also use it on the LAN;
   - scopes `openid`, `profile` and `email`;
   - grant types including **`authorization_code`**. Authentik rejects the sign-in with "The request is otherwise
     malformed" if this is missing.
2. Create an **application** for it (slug e.g. `arrhub`), and bind a group to it so only that group may sign in.
3. Add it to `config.json`:
   ```json
   "oidc": {
     "public_base": "https://auth.example.com",
     "internal_base": "http://authentik-server:9000",
     "slug": "arrhub",
     "client_id": "...", "client_secret": "...",
     "allowed_groups": ["arrhub"]
   }
   ```
   `internal_base` is how the arrhub container reaches Authentik directly (the code exchange never leaves your network).
4. Restart arrhub. The sign-in page now offers **Sign in with Authentik**. With `"password_login": "lan"` the password
   only works on the local network.

### Guest page

`/guest` is a separate, read-only status page for people you share the link with. It shows:
- whether streaming, requests, downloads and subtitles are running;
- library counts and how many downloads are coming in;
- recently added titles and what comes out this week;
- a "do we have it?" search: guests type a title and see "in the library", "coming" with the date, or "not here" with a link to request it;
- buttons to Jellyfin and Seerr, if they have public links.

It never shows addresses, versions, containers, disk paths, people or devices, and guests can't change anything.
Only the guest status route and the posters of the titles it lists are reachable as a guest. The guest page never
gives access to anything else. A guest password, if you set one, has its own signing key and its own lockout. Setting a new guest password (and
restarting arrhub) signs out every guest who signed in with the old one.

```sh
python3 arrhub/passwd.py --guest --open   # no password: anyone with the link can see it
python3 arrhub/passwd.py --guest          # require a guest password instead
python3 arrhub/passwd.py --guest --off    # turn the guest page off
```

Restart arrhub after each change. The page works over the public address too. Set `"anywhere": false` under `"guest"`
in `config.json` to allow it only on the LAN. Signed-in admins can always open `/guest` to preview it.

### Self-healing

Off unless you turn it on under `"heal"` in `config.json`. The watcher checks every minute:
- `vpn`: if qBittorrent has not been connectable for `after_min` minutes, restart the VPN container (`vpn_container`,
  default gluetun). qBittorrent is restarted with it, because it uses the VPN container's network.
- `unhealthy`: if a container has reported unhealthy for `after_min` minutes, restart it. arrhub never restarts itself.

Each container is restarted at most once per `cooldown_min` minutes, and there are at most `max_per_day` restarts a day, so
a real outage can't cause a restart loop. Every action sends a notification (event `heal`). The Notifications page lists
the rules and the recent actions.

### Notifications

arrhub checks the stack every minute. It notifies on:
- a service or container that is down;
- the VPN or torrent port not connectable;
- low disk space (`disk_free_gb`, default 100);
- download errors and failed imports;
- new Seerr requests;
- private-tracker torrents at risk.

Down-type problems also get a "Resolved" message when they recover.

```json
"notifications": {
  "targets": [
    { "type": "ntfy",    "url": "https://ntfy.example.com/arrhub", "token": "tk_..." },
    { "type": "gotify",  "url": "https://gotify.example.com", "token": "app token" },
    { "type": "discord", "url": "https://discord.com/api/webhooks/..." }
  ],
  "click": "https://arrhub.example.com",
  "disk_free_gb": 100,
  "events": { "request": false }
}
```

- `click` makes a tapped notification open arrhub.
- `events` turns single kinds off: `service`, `container`, `vpn`, `disk`, `queue`, `failed`, `request`, `tracker`, `stuck`, `heal`.
- **Notifications → Send test** checks the setup.

For a self-hosted ntfy server, give arrhub a user that can only publish to its topic:

```sh
docker exec ntfy ntfy user add --role=user arrhub
docker exec ntfy ntfy access arrhub arrhub write-only
docker exec ntfy ntfy token add --label=arrhub arrhub      # put the tk_... token in config.json
```

## Security

- **Sessions:** every API route needs a session cookie: HttpOnly, SameSite=Strict, and Secure plus HSTS when served over
  HTTPS. State-changing requests must be JSON, which blocks cross-site form posts.
- **Login limits:** failed logins are limited per client (8 per 5 minutes) and overall.
- **Docker:** only `arrhub-docker` holds the socket, and it forwards an allowlist of calls. Those calls still let a
  signed-in admin start, stop and restart any container on the host and read its logs, so set `compose_project` to limit
  what arrhub lists and acts on, and treat the admin password like host access.
- **Client address:** behind a reverse proxy, the client's real address is read from `X-Forwarded-For` or Cloudflare's
  `CF-Connecting-IP`, but only when the request comes from a proxy in `trusted_proxies`. If you are behind Cloudflare,
  add [its ranges](https://www.cloudflare.com/ips/).
- **Sign-in:** uses the authorization code flow with PKCE. The return address is pinned to `public_url` / the LAN
  origin, the state works once, and redirects after sign-in only go to arrhub's own pages (strict path check).
- **Tokens:** session, sign-in state and app hand-off each have their own signing key and type. The app's hand-off code
  is an opaque single-use value that only works inside the app, together with the app's secret.
- **Requests:** bodies are size-checked (no chunked uploads), slow clients are dropped after 30 s, and every
  response carries a Content-Security-Policy.
- **Other headers:** the page has a strict Content-Security-Policy, and other sites cannot frame it.
- **State volume:** `/state` holds the notification history, the self-healing log and one traffic snapshot per day. The
  code and config are mounted read-only.

## Development

The same checks run in CI on every push:

```sh
pip install -r requirements-dev.txt
ruff check .
bandit -q -r hub server.py dockerproxy.py discover.py passwd.py -ll
for f in static/js/*.js static/theme.js static/sw.js; do node --check "$f"; done
python -m unittest discover -s tests -t . -v
```

| Path | Contents |
| --- | --- |
| `hub/web.py` | HTTP routes, auth gate, static files |
| `hub/auth.py` | Password hashing, sessions, lockout, Authentik sign-in |
| `hub/overview.py`, `downloads.py`, `media.py`, `extras.py` | Data for the pages |
| `hub/tracker.py`, `notify.py`, `maintenance.py`, `events.py` | Tracker rule, notifications, backups/updates, live updates |
| `hub/insights.py`, `traffic.py`, `heal.py`, `guest.py` | Languages, trending, shows; traffic history; self-healing; guest page |
| `static/js/core.js` | Helpers and UI components (loaded first) |
| `static/js/views.js`, `more.js` | The pages |
| `static/js/insights.js` | Languages, trending, shows, traffic charts, self-healing panel, home layout, bottom bar |
| `static/js/main.js` | Navigation, routing, quick search, sign-in (loaded last) |
| `android/` | The Android app (`MainActivity.java`) and `build.sh` |

Dependabot proposes updates for the pinned Python image, the GitHub Actions and the dev tools.

## License

[0BSD](LICENSE): do anything you like with it, no attribution needed. Noto Sans (SIL Open Font License 1.1,
`static/fonts/OFL.txt`) and Material Icons (Apache License 2.0, `static/fonts/LICENSE-material-icons.txt`) are bundled
in `static/fonts/` under their own licenses. The look follows the Jellyfin web client; arrhub is not affiliated with
Jellyfin or any of the apps it talks to.

arrhub manages software you already run. It does not download, host or index any content; what you do with your
stack is your responsibility.
