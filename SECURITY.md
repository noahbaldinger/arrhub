# Security

arrhub holds the API keys of your whole media stack and can start, stop and restart containers, so treat access to it
like access to the host. The README's [Security](README.md#security) section describes the protections in place.

## Reporting a vulnerability

Please report security problems privately through GitHub: **Security → Report a vulnerability** on this repository.
Don't open a public issue for them. Include the version (commit or image tag), what an attacker needs (network position,
signed in or not, guest page on or off), and the steps to reproduce.

## Hardening checklist

- Put arrhub behind HTTPS (a reverse proxy) before exposing it to the internet, and set `public_url` and
  `trusted_proxies` in `config.json`.
- Prefer Authentik sign-in for remote access and `"password_login": "lan"`, so the password only works at home.
- Leave the guest page off (the default) unless you want it, and set `"anywhere": false` to keep it on the LAN.
- Set `compose_project`, so arrhub only lists and controls your media stack's containers.
- Keep `config/arrhub/config.json` (mode 600) and your Android signing folder out of git and backups others can read.
