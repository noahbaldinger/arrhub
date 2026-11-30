#!/usr/bin/env python3
"""arrhub - one console for the whole media stack.

Stdlib only. Talks to Sonarr, Radarr, Prowlarr, Bazarr, Seerr, qBittorrent, SABnzbd, Jellyfin, Wizarr and
(through a locked-down socket proxy) Docker, and serves a small web UI. The code lives in the hub/ package.
Config: /config/config.json (written by discover.py). Optional writable state: /state.
"""
from hub.web import main

if __name__ == "__main__":
    main()
