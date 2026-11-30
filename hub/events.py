"""Server-sent events: one shared poller per topic pushes fresh data to every open browser tab.

Instead of each tab polling the services every few seconds, a single background thread per topic
refreshes while at least one tab listens, and stops when nobody does.
"""
import json
import threading
import time

TOPICS = {}  # name -> Topic


class Topic:
    def __init__(self, name, fn, every):
        self.name, self.fn, self.every = name, fn, every
        self.cond = threading.Condition()
        self.version, self.payload = 0, None
        self.listeners = 0
        self.thread = None

    def _run(self):
        while True:
            with self.cond:
                if self.listeners == 0:
                    self.thread = None
                    return
            try:
                data = json.dumps(self.fn(), separators=(",", ":"))
            except Exception as e:  # noqa: BLE001
                data = json.dumps({"error": f"{type(e).__name__}: {e}"})
            with self.cond:
                self.version += 1
                self.payload = data
                self.cond.notify_all()
            time.sleep(self.every)

    def join(self):
        with self.cond:
            self.listeners += 1
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, name=f"sse-{self.name}", daemon=True)
                self.thread.start()

    def leave(self):
        with self.cond:
            self.listeners -= 1

    def wait(self, seen, timeout):
        with self.cond:
            if self.version == seen:
                self.cond.wait(timeout)
            return self.version, self.payload


def register(name, fn, every):
    TOPICS[name] = Topic(name, fn, every)


def stream(handler, names):
    """Serve an event stream on a BaseHTTPRequestHandler until the client goes away."""
    topics = [TOPICS[n] for n in names if n in TOPICS]
    if not topics:
        return handler._send(400, {"error": "unknown topic"})
    handler.close_connection = True
    handler.connection.settimeout(60)  # a stalled reader is dropped instead of holding the thread forever
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Accel-Buffering", "no")
    handler.send_header("Connection", "close")
    handler.send_header("Content-Security-Policy", "default-src 'none'")
    handler.end_headers()
    for t in topics:
        t.join()
    seen = {t.name: 0 for t in topics}
    try:
        handler.wfile.write(b"retry: 5000\n\n")
        handler.wfile.flush()
        last_ping = time.time()
        started = time.time()
        while time.time() - started < 3600:  # reconnect hourly, keeps threads from piling up behind proxies
            sent = False
            for t in topics:
                ver, payload = t.wait(seen[t.name], 0.5 if len(topics) > 1 else 15)
                if ver != seen[t.name] and payload:
                    seen[t.name] = ver
                    handler.wfile.write(f"event: {t.name}\ndata: {payload}\n\n".encode())
                    sent = True
            if sent:
                handler.wfile.flush()
                last_ping = time.time()
            elif time.time() - last_ping > 15:
                handler.wfile.write(b": ping\n\n")
                handler.wfile.flush()
                last_ping = time.time()
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    finally:
        for t in topics:
            t.leave()
