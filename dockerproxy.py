#!/usr/bin/env python3
"""Allowlist proxy in front of the Docker socket, used only by arrhub.

Docker socket access is root-equivalent, so arrhub never gets the socket itself. This proxy
forwards exactly these calls and refuses everything else (no create, exec, delete, archive,
images, volumes...):

    GET  /containers/json                     list
    GET  /containers/<name>/logs              tail of logs (never follow)
    GET  /containers/<name>/stats             one-shot stats
    GET  /images/sha256:<id>/json             image metadata (to compare digests for update checks)
    POST /containers/<name>/start|stop|restart
"""
import http.client
import re
import socket
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SOCK = "/var/run/docker.sock"
NAME = r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}"
RULES = [
    # method, path regex, query params that may be passed through, params that are forced
    ("GET", re.compile(r"^/containers/json$"), {"all", "filters"}, {}),
    ("GET", re.compile(rf"^/containers/{NAME}/logs$"), {"tail", "timestamps"}, {"stdout": "1", "stderr": "1", "follow": "0"}),
    ("GET", re.compile(rf"^/containers/{NAME}/stats$"), set(), {"stream": "false"}),
    ("POST", re.compile(rf"^/containers/{NAME}/(start|stop|restart)$"), {"t"}, {}),
    ("GET", re.compile(r"^/images/sha256:[0-9a-f]{64}/json$"), set(), {}),  # local digests, for update checks
]


class UnixConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(SOCK)


class Proxy(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        if self.command != "GET" or str(args[1])[:1] != "2":
            print(f"{self.command} {self.path.split('?')[0]} -> {args[1]}", flush=True)

    def _reply(self, status, body, ctype="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _handle(self):
        self.close_connection = True
        url = urllib.parse.urlparse(self.path)
        for method, rx, passthrough, forced in RULES:  # noqa: B007 - used after break
            if method == self.command and rx.fullmatch(url.path):
                break
        else:
            return self._reply(403, b'{"message":"not allowed by arrhub docker proxy"}')
        query = {k: v[-1] for k, v in urllib.parse.parse_qs(url.query).items() if k in passthrough}
        query.update(forced)
        target = url.path + ("?" + urllib.parse.urlencode(query) if query else "")
        try:
            conn = UnixConnection("docker", timeout=150)
            conn.request(self.command, target, headers={"Host": "docker", "Content-Length": "0"} if self.command == "POST" else {"Host": "docker"})
            resp = conn.getresponse()
            body = resp.read()
            conn.close()
        except OSError as e:
            return self._reply(502, ('{"message":"docker socket: %s"}' % str(e).replace('"', "'")).encode())
        self._reply(resp.status, body, resp.getheader("Content-Type") or "application/octet-stream")

    do_GET = do_POST = do_DELETE = do_PUT = do_HEAD = do_PATCH = _handle


if __name__ == "__main__":
    # only reachable on the internal arrhub-docker network
    srv = ThreadingHTTPServer(("0.0.0.0", 2375), Proxy)  # nosec B104
    srv.daemon_threads = True
    print("arrhub docker proxy listening on :2375", flush=True)
    srv.serve_forever()
