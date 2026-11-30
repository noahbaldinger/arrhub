"""Tests for the app integrations (hub.media, hub.downloads, hub.extras, hub.notify). Standard library only.

Every app is replaced by one local fake HTTP server, so the real request code (hub.util.http, the clients,
the qBittorrent login) runs end to end. Each test sets the responses it needs and then checks two things:
what arrhub sent to the app, and what it made of the answer.
"""
import json
import os
import sys
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# hub.settings reads its config once per process, so share the one test_hub.py writes instead of writing a second one.
try:
    import tests.test_hub  # noqa: E402,F401  (python -m unittest discover -s tests -t .)
except ImportError:
    import test_hub  # noqa: E402,F401  (python -m unittest discover -s tests)

from hub import clients, downloads, extras, media, notify, settings, util  # noqa: E402
from hub.util import ApiError  # noqa: E402

HASH_A, HASH_B = "a" * 40, "B" * 40


class FakeApps:
    """One HTTP server that answers for every app. Routes: {(METHOD, path): reply}.

    A reply is a JSON-able value (sent with status 200), a tuple (status, body[, headers]), or a function that
    takes the recorded request and returns one of those. bytes and str bodies are sent as they are.
    """

    def __init__(self):
        fake = self
        self.routes, self.calls = {}, []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def handle_one(self):
                url = urllib.parse.urlsplit(self.path)
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                ctype = self.headers.get("Content-Type") or ""
                if ctype.startswith("application/json"):
                    body = json.loads(raw)
                elif ctype.startswith("application/x-www-form-urlencoded"):
                    body = dict(urllib.parse.parse_qsl(raw.decode()))
                else:
                    body = raw
                req = {"method": self.command, "path": url.path, "query": dict(urllib.parse.parse_qsl(url.query)),
                       "headers": dict(self.headers), "body": body, "raw": raw}
                fake.calls.append(req)
                reply = fake.routes.get((self.command, url.path), (404, "no such route"))
                if callable(reply):
                    reply = reply(req)
                if not isinstance(reply, tuple):
                    reply = (200, reply)
                status, payload, headers = (reply + ({},))[:3]
                if isinstance(payload, bytes):
                    data = payload
                elif isinstance(payload, str):
                    data = payload.encode()
                else:
                    data = json.dumps(payload).encode()
                    headers = {"Content-Type": "application/json", **headers}
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = do_PATCH = do_DELETE = handle_one

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def reset(self):
        self.routes.clear()
        self.calls.clear()

    def called(self, method, path):
        return [c for c in self.calls if (c["method"], c["path"]) == (method, path)]

    def one(self, method, path):
        hits = self.called(method, path)
        if len(hits) != 1:
            raise AssertionError(f"expected one {method} {path}, got {len(hits)}: {[(c['method'], c['path']) for c in self.calls]}")
        return hits[0]


class IntegrationCase(unittest.TestCase):
    """Points every service at the fake server and restores the real config afterwards."""

    @classmethod
    def setUpClass(cls):
        cls.fake = FakeApps()
        u = cls.fake.url
        cls.services = {
            "sonarr": {"url": u, "api_key": "sonarr-key"}, "radarr": {"url": u, "api_key": "radarr-key"},
            "prowlarr": {"url": u, "api_key": "prowlarr-key"}, "bazarr": {"url": u, "api_key": "bazarr-key"},
            "seerr": {"url": u, "api_key": "seerr-key"}, "jellyfin": {"url": u, "api_key": "jf-key"},
            "sabnzbd": {"url": u, "api_key": "sab-key"},
            "qbittorrent": {"url": u, "username": "admin", "password": "pw"},
            "wizarr": {"url": u, "api_key": "wiz-key", "link": "https://join.example.com"},
        }

    @classmethod
    def tearDownClass(cls):
        cls.fake.srv.shutdown()
        cls.fake.srv.server_close()

    def setUp(self):
        self.fake.reset()
        self._saved = dict(settings.SVC)
        settings.SVC.clear()
        settings.SVC.update(json.loads(json.dumps(self.services)))
        util.bust("")  # empty prefix: drop every cached answer
        clients.qb_reset()

    def tearDown(self):
        settings.SVC.clear()
        settings.SVC.update(self._saved)
        util.bust("")
        clients.qb_reset()

    def route(self, method, path, reply):
        self.fake.routes[(method, path)] = reply

    def qbit_login(self, cookie="SID=abc"):
        self.route("POST", "/api/v2/auth/login", (200, "Ok.", {"Set-Cookie": f"{cookie}; HttpOnly; path=/"}))


# ================================================================ media

class MediaTests(IntegrationCase):
    def test_calendar_merges_apps_and_keeps_releases_in_the_window(self):
        self.route("GET", "/api/v3/calendar", lambda req: [
            {"id": 7, "airDateUtc": "2026-12-03T20:00:00Z", "seasonNumber": 2, "episodeNumber": 5, "title": "Ep",
             "hasFile": False, "series": {"title": "Show", "images": [
                 {"coverType": "poster", "remoteUrl": "https://image.tmdb.org/t/p/original/p.jpg"}]}},
        ] if "includeSeries" in req["query"] else [
            {"id": 3, "title": "Film", "year": 2026, "hasFile": True, "inCinemas": "2026-11-01T00:00:00Z",
             "digitalRelease": "2026-12-02T00:00:00Z", "physicalRelease": "2027-03-01T00:00:00Z"},
        ])
        out = media.calendar(7, start="2026-12-01")
        self.assertEqual(out["errors"], {})
        self.assertEqual([(i["app"], i["kind"]) for i in out["items"]], [("radarr", "digital"), ("sonarr", "episode")])
        ep = out["items"][1]
        self.assertEqual(ep["sub"], "S02E05 · Ep")
        self.assertEqual(ep["poster"], "https://image.tmdb.org/t/p/w342/p.jpg")
        self.assertEqual(out["items"][0]["title"], "Film (2026)")
        for c in self.fake.calls:
            self.assertEqual((c["query"]["start"], c["query"]["end"], c["query"]["unmonitored"]),
                             ("2026-12-01T00:00:00Z", "2026-12-08T00:00:00Z", "false"))
        keys = sorted(c["headers"]["X-Api-Key"] for c in self.fake.calls)
        self.assertEqual(keys, ["radarr-key", "sonarr-key"])

    def test_calendar_reports_one_failed_app_and_keeps_the_other(self):
        self.route("GET", "/api/v3/calendar", lambda req: (500, {"message": "db locked"}) if "includeSeries" in req["query"] else [])
        out = media.calendar(3, start="2026-12-01")
        self.assertEqual(out["items"], [])
        self.assertEqual(out["errors"], {"sonarr": "HTTP 500: db locked"})

    def test_wanted_search_commands(self):
        self.route("POST", "/api/v3/command", {"id": 1})
        self.assertEqual(media.wanted_search({"app": "sonarr", "ids": ["4", 5]}), {"ok": True, "count": 2})
        self.assertEqual(self.fake.one("POST", "/api/v3/command")["body"], {"name": "EpisodeSearch", "episodeIds": [4, 5]})
        with self.assertRaises(ApiError) as e:
            media.wanted_search({"app": "sonarr", "ids": []})
        self.assertEqual(e.exception.status, 400)
        with self.assertRaises(ApiError):
            media.wanted_search({"app": "lidarr", "ids": [1]})

    def test_history_maps_events_and_titles(self):
        self.route("GET", "/api/v3/history", lambda req: {"records": [
            {"date": "2026-11-20T10:00:00Z", "eventType": "downloadFolderImported", "sourceTitle": "Show.S01E01",
             "series": {"title": "Show"}, "episode": {"seasonNumber": 1, "episodeNumber": 1, "title": "Pilot"},
             "quality": {"quality": {"name": "WEBDL-1080p"}}, "data": {"downloadClientName": "qBittorrent"}},
        ]} if "includeSeries" in req["query"] else {"records": [
            {"date": "2026-11-21T10:00:00Z", "eventType": "somethingNew", "movie": {"title": "Film", "year": 2020},
             "data": {"indexer": "Tracker"}},
        ]})
        items = media.history()["items"]
        self.assertEqual([(i["app"], i["event"]) for i in items], [("radarr", "somethingNew"), ("sonarr", "Imported")])
        self.assertEqual(items[0]["title"], "Film (2020)")
        self.assertEqual(items[0]["detail"], "Tracker")
        self.assertEqual((items[1]["sub"], items[1]["quality"], items[1]["detail"]), ("S01E01 · Pilot", "WEBDL-1080p", "qBittorrent"))

    def _options(self):
        self.route("GET", "/api/v3/rootfolder", [{"path": "/movies", "freeSpace": 1}])
        self.route("GET", "/api/v3/qualityprofile", [{"id": 4, "name": "HD"}])

    def test_add_movie(self):
        self._options()
        self.route("GET", "/api/v3/movie/lookup", [{"tmdbId": 99, "title": "Other"}, {"tmdbId": 42, "title": "Film"}])
        self.route("POST", "/api/v3/movie", lambda req: {**req["body"], "id": 1})
        out = media.add({"kind": "movie", "id": "42", "root": "/movies", "profileId": 4, "search": False})
        self.assertEqual(out, {"ok": True, "title": "Film", "app": "radarr"})
        self.assertEqual(self.fake.one("GET", "/api/v3/movie/lookup")["query"]["term"], "tmdb:42")
        sent = self.fake.one("POST", "/api/v3/movie")["body"]
        self.assertEqual((sent["tmdbId"], sent["qualityProfileId"], sent["rootFolderPath"], sent["minimumAvailability"]),
                         (42, 4, "/movies", "released"))
        self.assertEqual(sent["addOptions"], {"searchForMovie": False, "monitor": "movieOnly"})

    def test_add_refuses_unknown_root_and_titles_already_there(self):
        self._options()
        with self.assertRaises(ApiError) as e:
            media.add({"kind": "movie", "id": 42, "root": "/elsewhere", "profileId": 4})
        self.assertEqual(e.exception.status, 400)
        self.route("GET", "/api/v3/movie/lookup", [{"tmdbId": 42, "title": "Film", "id": 8}])
        with self.assertRaises(ApiError) as e:
            media.add({"kind": "movie", "id": 42, "root": "/movies", "profileId": 4})
        self.assertEqual(e.exception.status, 409)
        self.assertEqual(self.fake.called("POST", "/api/v3/movie"), [])

    def test_add_series_falls_back_to_safe_choices(self):
        self._options()
        self.route("GET", "/api/v3/series/lookup", [{"tvdbId": 5, "title": "Show"}])
        self.route("POST", "/api/v3/series", lambda req: req["body"])
        media.add({"kind": "series", "id": 5, "root": "/movies", "profileId": 4, "monitor": "everything!", "seriesType": "weird"})
        sent = self.fake.one("POST", "/api/v3/series")["body"]
        self.assertEqual((sent["seriesType"], sent["addOptions"]["monitor"]), ("standard", "all"))
        self.assertTrue(sent["addOptions"]["searchForMissingEpisodes"])

    def test_command(self):
        self.route("POST", "/Library/Refresh", (204, b""))
        self.route("POST", "/api/v1/command", {"id": 1})
        media.command({"app": "jellyfin", "name": "scan"})
        self.assertEqual(self.fake.one("POST", "/Library/Refresh")["headers"]["Authorization"], 'MediaBrowser Token="jf-key"')
        media.command({"app": "prowlarr", "name": "sync"})
        self.assertEqual(self.fake.one("POST", "/api/v1/command")["body"], {"name": "ApplicationIndexerSync"})
        with self.assertRaises(ApiError):
            media.command({"app": "prowlarr", "name": "rm -rf"})

    def test_requests_list_dedups_and_survives_a_missing_title(self):
        req1 = {"id": 1, "type": "movie", "status": 1, "media": {"tmdbId": 10, "status": 2},
                "requestedBy": {"email": "a@example.com"}, "createdAt": "2026-11-01"}
        req2 = {"id": 2, "type": "tv", "status": 2, "media": {"tmdbId": 20, "status": 5}, "seasons": [{"seasonNumber": 1}],
                "requestedBy": {"displayName": "Bea"}}
        self.route("GET", "/api/v1/request", lambda req: {"results": [req1] if req["query"]["filter"] == "pending" else [req1, req2]})
        self.route("GET", "/api/v1/request/count", (500, "boom"))
        self.route("GET", "/api/v1/movie/10", {"title": "Film", "releaseDate": "2024-05-01", "posterPath": "/x.jpg"})
        self.route("GET", "/api/v1/tv/20", (404, {"message": "gone"}))
        out = media.requests_list()
        self.assertIsNone(out["count"])
        self.assertEqual([r["id"] for r in out["items"]], [1, 2])
        film, show = out["items"]
        self.assertEqual((film["status"], film["media"], film["by"], film["title"], film["year"]),
                         ("pending", "pending", "a@example.com", "Film", "2024"))
        self.assertEqual(film["poster"], "https://image.tmdb.org/t/p/w154/x.jpg")
        self.assertEqual((show["title"], show["seasons"], show["by"]), ("tmdb:20", [1], "Bea"))

    def test_request_act(self):
        self.route("POST", "/api/v1/request/12/approve", {})
        media.request_act({"action": "approve", "id": "12"})
        self.fake.one("POST", "/api/v1/request/12/approve")
        with self.assertRaises(ApiError):
            media.request_act({"action": "delete", "id": 12})

    def test_indexers_merge_status_and_stats(self):
        self.route("GET", "/api/v1/indexer", [{"id": 2, "name": "zeta", "enable": True}, {"id": 1, "name": "Alpha", "enable": False}])
        self.route("GET", "/api/v1/indexerstatus", [{"indexerId": 2, "disabledTill": "2026-12-01T00:00:00Z"}])
        self.route("GET", "/api/v1/indexerstats", {"indexers": [{"indexerId": 1, "numberOfQueries": 9, "averageResponseTime": 120}]})
        items = media.indexers()["items"]
        self.assertEqual([i["name"] for i in items], ["Alpha", "zeta"])
        self.assertEqual((items[0]["queries"], items[0]["avgMs"], items[0]["disabledTill"]), (9, 120, None))
        self.assertEqual(items[1]["disabledTill"], "2026-12-01T00:00:00Z")

    def test_indexers_status_failure_is_not_fatal_but_list_failure_is(self):
        self.route("GET", "/api/v1/indexer", [{"id": 1, "name": "A"}])
        self.route("GET", "/api/v1/indexerstatus", (500, "x"))
        self.route("GET", "/api/v1/indexerstats", (500, "x"))
        self.assertEqual(len(media.indexers()["items"]), 1)
        self.route("GET", "/api/v1/indexer", (401, {"message": "bad key"}))
        with self.assertRaises(ApiError) as e:
            media.indexers()
        self.assertIn("bad key", str(e.exception))

    def test_indexers_test_names_the_failures(self):
        self.route("POST", "/api/v1/indexer/testall", [{"id": 1, "isValid": True},
                                                       {"id": 2, "isValid": False, "validationFailures": [{"errorMessage": "timeout"}]}])
        self.route("GET", "/api/v1/indexer", [{"id": 1, "name": "A"}, {"id": 2, "name": "B"}])
        self.assertEqual(media.indexers_test({}), {"ok": True, "tested": 2, "failed": [{"name": "B", "error": "timeout"}]})


# ================================================================ downloads

class DownloadsTests(IntegrationCase):
    def test_qbit_logs_in_once_and_reuses_the_cookie(self):
        self.qbit_login()
        self.route("GET", "/api/v2/torrents/info", [
            {"hash": HASH_A, "name": "t", "tracker": "https://tracker.example:443/announce/abc", "secret": "x", "progress": 1}])
        rows = downloads.torrents()
        downloads.torrents()
        self.assertEqual(rows[0]["tracker"], "tracker.example")
        self.assertNotIn("secret", rows[0])
        login = self.fake.one("POST", "/api/v2/auth/login")
        self.assertEqual(login["body"], {"username": "admin", "password": "pw"})
        self.assertEqual(login["headers"]["Referer"], self.fake.url)
        for c in self.fake.called("GET", "/api/v2/torrents/info"):
            self.assertEqual(c["headers"]["Cookie"], "SID=abc")

    def test_qbit_logs_in_again_after_403(self):
        self.qbit_login()
        self.route("GET", "/api/v2/torrents/info", lambda req: (403, "Forbidden") if len(self.fake.called("GET", "/api/v2/torrents/info")) == 1 else [])
        self.assertEqual(downloads.torrents(), [])
        self.assertEqual(len(self.fake.called("POST", "/api/v2/auth/login")), 2)

    def test_qbit_login_problems(self):
        self.route("POST", "/api/v2/auth/login", (200, "Fails."))  # qBittorrent answers 200 without a cookie
        with self.assertRaises(ApiError) as e:
            downloads.torrents()
        self.assertIn("rejected", str(e.exception))
        settings.SVC["qbittorrent"]["password"] = ""
        with self.assertRaises(ApiError) as e:
            downloads.torrents()
        self.assertIn("no qBittorrent login", str(e.exception))

    def test_sab_queue_converts_units(self):
        self.route("GET", "/api", {"queue": {"paused": False, "kbpersec": "1.5", "timeleft": "0:10:00", "slots": [
            {"nzo_id": "SABnzbd_nzo_1", "filename": "file", "status": "Downloading", "percentage": "25", "mb": "2", "mbleft": "1.5"}]}})
        q = downloads.sab_queue()
        self.assertEqual(q["speed"], 1536)
        self.assertEqual(q["slots"][0]["progress"], 0.25)
        self.assertEqual((q["slots"][0]["size"], q["slots"][0]["left"]), (2 * 1048576, int(1.5 * 1048576)))
        sent = self.fake.one("GET", "/api")["query"]
        self.assertEqual((sent["mode"], sent["output"], sent["apikey"]), ("queue", "json", "sab-key"))

    def test_arr_queue_collects_messages(self):
        self.route("GET", "/api/v3/queue", lambda req: {"records": [
            {"id": 1, "title": "Show.S01E02", "series": {"title": "Show"}, "episode": {"seasonNumber": 1, "episodeNumber": 2, "title": "Two"},
             "trackedDownloadStatus": "warning", "errorMessage": "disk full",
             "statusMessages": [{"title": "Show.S01E02.mkv", "messages": ["Not an upgrade", "Sample"]}] * 3},
        ]} if "includeSeries" in req["query"] else (500, "down"))
        out = downloads.arr_queue()
        self.assertEqual(out["errors"], {"radarr": "HTTP 500: down"})
        item = out["items"][0]
        self.assertEqual((item["title"], item["sub"], item["release"]), ("Show", "S01E02 · Two", "Show.S01E02"))
        self.assertEqual(item["messages"][:3], ["disk full", "Show.S01E02.mkv", "Not an upgrade"])
        self.assertEqual(len(item["messages"]), 6)

    def test_torrent_action_validates_hashes(self):
        for hashes in ([], ["nothex"], [HASH_A, "x" * 40], [HASH_A + "|" + HASH_B]):
            with self.assertRaises(ApiError, msg=hashes):
                downloads.torrent_action({"action": "pause", "hashes": hashes})
        self.assertEqual(self.fake.calls, [])

    def test_torrent_pause_falls_back_to_qbittorrent_4_naming(self):
        self.qbit_login()
        self.route("POST", "/api/v2/torrents/pause", "Ok.")
        out = downloads.torrent_action({"action": "pause", "hashes": [HASH_A, HASH_B]})
        self.assertEqual(out, {"ok": True, "count": 2})
        self.fake.one("POST", "/api/v2/torrents/stop")  # 404 on the fake, like qBittorrent 4
        self.assertEqual(self.fake.one("POST", "/api/v2/torrents/pause")["body"], {"hashes": f"{HASH_A}|{HASH_B}"})

    def test_torrent_delete_keeps_files_unless_asked(self):
        self.qbit_login()
        self.route("POST", "/api/v2/torrents/delete", "Ok.")
        downloads.torrent_action({"action": "delete", "hashes": [HASH_A]})
        downloads.torrent_action({"action": "delete", "hashes": [HASH_A], "deleteFiles": True})
        flags = [c["body"]["deleteFiles"] for c in self.fake.called("POST", "/api/v2/torrents/delete")]
        self.assertEqual(flags, ["false", "true"])
        with self.assertRaises(ApiError):
            downloads.torrent_action({"action": "explode", "hashes": [HASH_A]})

    def test_sab_action(self):
        self.route("GET", "/api", {"status": True})
        downloads.sab_action({"action": "delete", "id": "SABnzbd_nzo_1"})
        downloads.sab_action({"action": "pause_all"})
        q1, q2 = (c["query"] for c in self.fake.called("GET", "/api"))
        self.assertEqual((q1["mode"], q1["name"], q1["value"], q1["del_files"]), ("queue", "delete", "SABnzbd_nzo_1", "1"))
        self.assertEqual(q2["mode"], "pause")
        with self.assertRaises(ApiError):
            downloads.sab_action({"action": "delete"})  # no id

    def test_queue_remove_and_replace(self):
        self.route("DELETE", "/api/v3/queue/9", (200, b""))
        downloads.queue_remove({"app": "radarr", "id": "9"})
        downloads.replace_stuck({"app": "radarr", "id": 9})
        plain, replace = (c["query"] for c in self.fake.called("DELETE", "/api/v3/queue/9"))
        self.assertEqual(plain, {"removeFromClient": "true", "blocklist": "false", "skipRedownload": "true"})
        self.assertEqual(replace, {"removeFromClient": "true", "blocklist": "true", "skipRedownload": "false"})
        with self.assertRaises(ApiError):
            downloads.queue_remove({"app": "prowlarr", "id": 1})

    def test_stuck_items_classifies(self):
        now = time.time()
        self.qbit_login()
        self.route("GET", "/api/v3/queue", lambda req: {"records": [
            {"id": 1, "title": "import", "trackedDownloadState": "importBlocked", "sizeleft": 0, "size": 10,
             "statusMessages": [{"title": "No files found"}], "downloadId": "x"},
            {"id": 2, "title": "error", "trackedDownloadStatus": "error", "sizeleft": 5, "size": 10, "downloadId": "y"},
            {"id": 3, "title": "nometa", "sizeleft": 10, "size": 10, "downloadId": HASH_A.upper()},
            {"id": 4, "title": "stalled", "sizeleft": 5, "size": 10, "downloadId": HASH_B},
            {"id": 5, "title": "fine", "sizeleft": 5, "size": 10, "downloadId": "c" * 40},
        ]} if "includeSeries" in req["query"] else {"records": []})
        self.route("GET", "/api/v2/torrents/info", [
            {"hash": HASH_A, "state": "metaDL", "added_on": now - 7200, "private": True},
            {"hash": HASH_B.lower(), "state": "stalledDL", "progress": 0.5, "added_on": now - 86400, "last_activity": now - 7 * 3600},
            {"hash": "c" * 40, "state": "stalledDL", "progress": 0.5, "added_on": now - 86400, "last_activity": now - 3600},
        ])
        out = downloads.stuck_items()
        got = {i["id"]: (i["kind"], i["reason"]) for i in out["items"]}
        self.assertEqual(got, {1: ("import", "No files found"), 2: ("stalled", "download error"),
                               3: ("stalled", "no metadata after 1 h (no peers)"), 4: ("stalled", "no download activity for 7 h")})
        self.assertTrue(next(i for i in out["items"] if i["id"] == 3)["private"])
        self.assertEqual(out["stall_hours"], 6.0)


# ================================================================ extras

class ExtrasTests(IntegrationCase):
    def test_releases_sorted_best_first(self):
        self.route("GET", "/api/v3/release", [
            {"guid": "rejected", "approved": False, "rejected": True, "customFormatScore": 999},
            {"guid": "low", "approved": True, "customFormatScore": 10, "seeders": 50},
            {"guid": "high", "approved": True, "customFormatScore": 100, "seeders": 1, "indexer": "Idx (Prowlarr)",
             "quality": {"quality": {"name": "Bluray-1080p"}}, "languages": [{"name": "English"}]},
        ])
        rows = extras.releases({"app": ["sonarr"], "seriesId": ["3"], "seasonNumber": ["1"]})["items"]
        self.assertEqual([r["guid"] for r in rows], ["high", "low", "rejected"])
        self.assertEqual((rows[0]["indexer"], rows[0]["quality"], rows[0]["languages"]), ("Idx", "Bluray-1080p", ["English"]))
        self.assertEqual(self.fake.one("GET", "/api/v3/release")["query"], {"seriesId": "3", "seasonNumber": "1"})
        with self.assertRaises(ApiError):
            extras.releases({"app": ["bazarr"]})

    def test_grab(self):
        self.route("POST", "/api/v3/release", {})
        extras.grab({"app": "radarr", "guid": 123, "indexerId": "4"})
        self.assertEqual(self.fake.one("POST", "/api/v3/release")["body"], {"guid": "123", "indexerId": 4})
        with self.assertRaises(ApiError):
            extras.grab({"app": "prowlarr", "guid": "x", "indexerId": 1})

    def test_stats(self):
        recent = (time.strftime("%Y-%m", time.gmtime()), time.strftime("%Y-%m-%dT00:00:00Z", time.gmtime()))
        self.route("GET", "/api/v3/movie", [
            {"id": 1, "title": "A", "hasFile": True, "monitored": True, "sizeOnDisk": 300, "rootFolderPath": "/movies/",
             "movieFile": {"quality": {"quality": {"name": "Bluray-1080p"}}}, "added": recent[1]},
            {"id": 2, "title": "B", "hasFile": False, "monitored": True, "isAvailable": True, "rootFolderPath": "/movies",
             "added": "2001-01-01T00:00:00Z"},
            {"id": 3, "title": "C", "hasFile": True, "monitored": False, "sizeOnDisk": 100, "rootFolderPath": "/4k", "added": "garbage"},
        ])
        self.route("GET", "/api/v3/series", [{"id": 9, "title": "S", "monitored": True, "rootFolderPath": "/tv",
                                              "statistics": {"sizeOnDisk": 1000, "episodeFileCount": 4, "episodeCount": 6}}])
        st = extras.stats({})
        self.assertEqual(st["totals"], {"movies": 3, "series": 1, "movieSize": 400, "seriesSize": 1000, "episodes": 4,
                                        "unmonitored": 1, "missing": 1})
        self.assertEqual([(r["path"], r["count"], r["size"]) for r in st["roots"]], [("/tv", 1, 1000), ("/movies", 2, 300), ("/4k", 1, 100)])
        self.assertEqual(st["quality"], [{"name": "Bluray-1080p", "count": 1}, {"name": "Unknown", "count": 1}])
        self.assertEqual(st["largest"][0]["title"], "S")
        self.assertEqual(st["added"], [{"month": recent[0], "count": 1}])
        extras.library_index({})  # second call is served from the cache
        self.assertEqual(len(self.fake.called("GET", "/api/v3/movie")), 1)

    def test_library_reports_a_failed_app(self):
        self.route("GET", "/api/v3/movie", (500, "x"))
        self.route("GET", "/api/v3/series", [])
        idx = extras.library_index({})
        self.assertEqual(idx["items"], [])
        self.assertEqual(idx["errors"], {"movies": "HTTP 500: x"})

    def test_item_series_seasons(self):
        self.route("GET", "/api/v3/series/5", {"title": "Show", "seasons": [
            {"seasonNumber": 0, "monitored": False}, {"seasonNumber": 1, "monitored": True,
                                                      "statistics": {"episodeFileCount": 3, "episodeCount": 8}}]})
        out = extras.item({"app": ["sonarr"], "id": ["5"]})
        self.assertEqual(out["seasons"], [{"number": 0, "monitored": False, "have": 0, "total": 0},
                                          {"number": 1, "monitored": True, "have": 3, "total": 8}])
        with self.assertRaises(ApiError):
            extras.item({"app": ["x"], "id": ["1"]})

    def test_item_search(self):
        self.route("POST", "/api/v3/command", {})
        extras.item_search({"app": "sonarr", "id": "5", "season": 0})
        extras.item_search({"app": "sonarr", "id": 5})
        bodies = [c["body"] for c in self.fake.called("POST", "/api/v3/command")]
        self.assertEqual(bodies, [{"name": "SeasonSearch", "seriesId": 5, "seasonNumber": 0}, {"name": "SeriesSearch", "seriesId": 5}])

    def test_subtitles_wanted(self):
        self.route("GET", "/api/episodes/wanted", {"total": 7, "data": [
            {"sonarrSeriesId": 1, "sonarrEpisodeId": 2, "seriesTitle": "Show", "episode_number": "1x02", "episodeTitle": "Two",
             "missing_subtitles": [{"code2": "de", "name": "German", "forced": False, "hi": True}]}]})
        self.route("GET", "/api/movies/wanted", (500, "x"))
        out = extras.subtitles({})
        self.assertEqual(out["episodes"]["total"], 7)
        self.assertEqual(out["episodes"]["items"][0]["sub"], "1x02 · Two")
        self.assertEqual(out["episodes"]["items"][0]["missing"], [{"code": "de", "name": "German", "forced": False, "hi": True}])
        self.assertIn("error", out["movies"])
        sent = self.fake.one("GET", "/api/episodes/wanted")
        self.assertEqual((sent["query"], sent["headers"]["X-Api-Key"]), ({"start": "0", "length": "100"}, "bazarr-key"))

    def test_subtitle_search(self):
        self.route("PATCH", "/api/episodes/subtitles", {})
        self.route("POST", "/api/system/tasks", {})
        extras.subtitle_search({"kind": "episode", "seriesId": "1", "episodeId": "2", "language": "pt-BR", "hi": 1})
        self.assertEqual(self.fake.one("PATCH", "/api/episodes/subtitles")["query"],
                         {"seriesid": "1", "episodeid": "2", "language": "pt-BR", "forced": "False", "hi": "True"})
        extras.subtitle_search({"all": "movies"})
        self.assertEqual(self.fake.one("POST", "/api/system/tasks")["query"], {"taskid": "wanted_search_missing_subtitles_movies"})
        for lang in ("", "english", "de&x=1", "../"):
            with self.assertRaises(ApiError, msg=lang):
                extras.subtitle_search({"kind": "movie", "radarrId": 1, "language": lang})

    def test_jellyfin_feed(self):
        self.route("GET", "/Items", {"Items": [
            {"Type": "Episode", "SeriesId": "s1", "SeriesName": "Show", "ParentIndexNumber": 1, "IndexNumber": 3, "Name": "Three"},
            {"Type": "Episode", "SeriesId": "s1", "SeriesName": "Show", "ParentIndexNumber": 1, "IndexNumber": 2, "Name": "Two"},
            {"Type": "Movie", "Id": "m1", "Name": "Film", "ProductionYear": 2020},
        ]})
        self.route("GET", "/System/ActivityLog/Entries", {"Items": [
            {"Type": "VideoPlaybackStopped", "Name": "bea has finished playing Film on Living room TV", "Date": "2"},
            {"Type": "VideoPlaybackStopped", "Name": "bea has finished playing Film on Phone", "Date": "1"},
            {"Type": "SessionStarted", "Name": "bea is online"},
            {"Type": "VideoPlaybackStopped", "Name": "unparseable"},
        ]})
        out = extras.jellyfin_feed({})
        self.assertEqual([(r["kind"], r["id"], r["sub"]) for r in out["recent"]], [("series", "s1", "S01E03 · Three"), ("movie", "m1", "2020")])
        self.assertEqual(out["watched"], [{"user": "bea", "title": "Film", "device": "Living room TV", "date": "2"}])
        self.assertEqual(self.fake.one("GET", "/Items")["headers"]["Authorization"], 'MediaBrowser Token="jf-key"')

    def test_jellyfin_image(self):
        iid = "0123456789abcdef0123456789abcdef"
        self.route("GET", f"/Items/{iid}/Images/Primary", (200, b"\x89PNG", {"Content-Type": "image/png"}))
        self.assertEqual(extras.jellyfin_image({"id": [iid], "h": ["5000"]}), (b"\x89PNG", "image/png"))
        self.assertEqual(self.fake.one("GET", f"/Items/{iid}/Images/Primary")["query"], {"maxHeight": "600", "quality": "85"})
        for bad in ("../System/Info", iid.upper(), iid + "0"):
            with self.assertRaises(ApiError, msg=bad):
                extras.jellyfin_image({"id": [bad]})

    def test_invites(self):
        self.route("GET", "/api/invitations", {"invitations": [
            {"id": 1, "code": "OLD", "url": "/j/OLD", "created": "2026-01-01"},
            {"id": 2, "code": "NEW", "created": "2026-02-01", "used_by": "bea"},
        ]})
        self.route("GET", "/api/servers", {"servers": [{"id": 3, "name": "Jellyfin"}]})
        out = extras.invites({})
        self.assertEqual([(i["code"], i["url"]) for i in out["invites"]],
                         [("NEW", "https://join.example.com/j/NEW"), ("OLD", "https://join.example.com/j/OLD")])
        self.assertEqual(out["servers"], [{"id": 3, "name": "Jellyfin"}])
        self.assertEqual(self.fake.calls[0]["headers"]["X-Api-Key"], "wiz-key")

    def test_invite_create_defaults(self):
        self.route("GET", "/api/invitations", [])
        self.route("GET", "/api/servers", [{"id": 3, "name": "Jellyfin"}, {"id": 4, "name": "Other"}])
        self.route("POST", "/api/invitations", {"invitation": {"code": "ABC", "url": "https://wiz/j/ABC", "expires": None}})
        out = extras.invite_create({"days": 3})
        self.assertEqual(self.fake.one("POST", "/api/invitations")["body"], {"expires_in_days": None, "unlimited": False, "server_ids": [3]})
        self.assertEqual(out, {"ok": True, "url": "https://wiz/j/ABC", "code": "ABC", "expires": None})

    def test_invite_delete_and_missing_key(self):
        self.route("DELETE", "/api/invitations/7", {})
        extras.invite_delete({"id": "7"})
        self.fake.one("DELETE", "/api/invitations/7")
        del settings.SVC["wizarr"]["api_key"]
        self.assertEqual(extras.invites({}), {"configured": False})
        with self.assertRaises(ApiError) as e:
            extras.invite_delete({"id": 7})
        self.assertEqual(e.exception.status, 409)


# ================================================================ notify

class NotifyTests(IntegrationCase):
    def setUp(self):
        super().setUp()
        self._ncfg, self._enabled = dict(notify.NCFG), dict(notify.ENABLED)
        self._log = list(notify.LOG)
        notify.LOG.clear()
        notify._state.update(active={}, seen={})
        self.saved_path = notify.state_path
        notify.state_path = lambda _name: None  # keep test state out of the real state folder

    def tearDown(self):
        notify.NCFG.clear()
        notify.NCFG.update(self._ncfg)
        notify.ENABLED.clear()
        notify.ENABLED.update(self._enabled)
        notify.LOG.clear()
        notify.LOG.extend(self._log)
        notify._state.update(active={}, seen={})
        notify.state_path = self.saved_path
        super().tearDown()

    def targets(self, *ts):
        notify.NCFG["targets"] = list(ts)

    def test_ntfy(self):
        self.route("POST", "/topic", "ok")
        notify.NCFG["click"] = "https://arr.example.com"
        notify._send_one({"type": "ntfy", "url": self.fake.url + "/topic", "token": "tk"}, "Disk", "5 GB free", "high", "disk")
        notify._send_one({"type": "ntfy", "url": self.fake.url + "/topic"}, "Resolved: Disk", "ok", "low", "disk")
        first, second = self.fake.called("POST", "/topic")
        self.assertEqual(first["raw"], b"5 GB free")
        h = first["headers"]
        self.assertEqual((h["Title"], h["Priority"], h["Tags"], h["Authorization"], h["Click"]),
                         ("Disk", "4", "floppy_disk", "Bearer tk", "https://arr.example.com"))
        self.assertEqual((second["headers"]["Priority"], second["headers"]["Tags"]), ("2", "white_check_mark"))
        self.assertNotIn("Authorization", second["headers"])

    def test_gotify_and_discord(self):
        self.route("POST", "/message", {})
        self.route("POST", "/hook", (204, b""))
        notify._send_one({"type": "gotify", "url": self.fake.url + "/", "token": "app"}, "T", "M", "high")
        g = self.fake.one("POST", "/message")
        self.assertEqual((g["query"], g["body"]), ({"token": "app"}, {"title": "T", "message": "M", "priority": 8}))
        notify._send_one({"type": "discord", "url": self.fake.url + "/hook"}, "T", "x" * 5000, "normal")
        d = self.fake.one("POST", "/hook")["body"]
        self.assertEqual(d["username"], "arrhub")
        self.assertTrue(d["content"].startswith("**T**\nxxx"))
        self.assertEqual(len(d["content"]), 1900)

    def test_bad_targets(self):
        with self.assertRaises(ApiError):
            notify._send_one({"type": "ntfy", "url": "file:///etc/passwd"}, "T", "M", "normal")
        with self.assertRaises(ApiError):
            notify._send_one({"type": "pager", "url": self.fake.url}, "T", "M", "normal")

    def test_one_broken_target_does_not_stop_the_others(self):
        self.route("POST", "/good", "ok")
        self.route("POST", "/broken", (500, "nope"))
        self.targets({"type": "ntfy", "url": self.fake.url + "/broken"}, {"type": "ntfy", "url": self.fake.url + "/good"},
                     {"type": "discord", "url": self.fake.url + "/broken"})
        errors = notify.send("T", "M")
        self.assertEqual(len(errors), 2)
        self.assertTrue(errors[0].startswith("ntfy: "))
        self.assertIn("HTTP 500", errors[1])
        self.fake.one("POST", "/good")
        self.assertEqual((notify.LOG[0]["delivered"], notify.LOG[0]["title"]), (1, "T"))

    def test_test_endpoint(self):
        with self.assertRaises(ApiError) as e:
            notify.test({})
        self.assertEqual(e.exception.status, 409)
        self.route("POST", "/good", "ok")
        self.targets({"type": "ntfy", "url": self.fake.url + "/good"})
        self.assertEqual(notify.test({}), {"ok": True, "count": 1})
        self.targets({"type": "ntfy", "url": self.fake.url + "/missing"})
        with self.assertRaises(ApiError):
            notify.test({})

    def test_status_masks_secrets(self):
        self.targets({"type": "gotify", "url": "https://gotify.example/message?token=SECRET", "token": "SECRET2"})
        st = notify.status({})
        self.assertEqual(st["targets"], [{"type": "gotify", "target": "https://gotify.example/message", "token": True}])
        self.assertNotIn("SECRET", json.dumps(st))

    def test_check_once_alerts_once_and_on_recovery(self):
        sent = []
        conds = {"cond": {}, "oneshot": []}
        with mock.patch.object(notify, "_conditions", lambda: (conds["cond"], conds["oneshot"])), \
                mock.patch.object(notify, "send", lambda *a: sent.append(a)):
            conds["cond"] = {"disk:/data": ("disk", "Low disk", "5 GB", "high"), "queue:sonarr:1": ("queue", "Download problem", "x", "normal")}
            conds["oneshot"] = [("request:1", "request", "New request", "by Bea", "normal")]
            notify.check_once(first_run=True)
            self.assertEqual([s[0] for s in sent], ["Low disk", "Download problem"])  # the old request is not news
            sent.clear()
            notify.check_once()
            self.assertEqual(sent, [])  # still broken: no repeat
            conds["cond"], conds["oneshot"] = {}, [("request:1", "request", "x", "y", "normal"), ("request:2", "request", "New request", "z", "normal")]
            notify.check_once()
            # recovery for disk; none for queue problems (they clear on their own); only the new request
            self.assertEqual([s[0] for s in sent], ["Resolved: Low disk", "New request"])
            sent.clear()
            notify.ENABLED["disk"] = False
            conds["cond"] = {"disk:/data": ("disk", "Low disk", "5 GB", "high")}
            notify.check_once()
            self.assertEqual(sent, [])  # event turned off
            self.assertIn("disk:/data", notify._state["active"])

    def test_conditions_from_app_answers(self):
        self.route("GET", "/api/v1/request", {"results": [{"id": 5, "requestedBy": {"displayName": "Bea"}}]})
        self.route("GET", "/api/v3/history", {"records": [{"id": 8, "series": {"title": "Show"}, "data": {"message": "bad rar"}}]})
        ok = {"key": "sonarr", "label": "Sonarr", "ok": True}
        with mock.patch("hub.overview.service_status", lambda: [ok, {"key": "sab", "label": "SABnzbd", "ok": False, "error": "refused"}]), \
                mock.patch("hub.overview.disks", lambda: [{"path": "/data", "free": 10 * 1024 ** 3}, {"path": "/big", "free": 500 * 1024 ** 3}]), \
                mock.patch("hub.overview.transfer", lambda: {"qbittorrent": {"status": "firewalled"}}), \
                mock.patch("hub.dockerops.containers", lambda stats=False: [
                    {"name": "radarr", "state": "exited", "status": "Exited (1)"},
                    {"name": "bazarr", "state": "running", "health": "unhealthy", "status": "Up"},
                    {"name": "sonarr", "state": "running", "status": "Up"}]), \
                mock.patch("hub.downloads.arr_queue", lambda: {"items": [{"app": "sonarr", "id": 1, "title": "Show", "tracked": "error",
                                                                          "messages": ["a", "b", "c"]}]}), \
                mock.patch("hub.tracker.tracker_view", lambda: {"torrents": [{"hash": "h", "name": "T", "status": "at_risk", "why": "stopped"}]}):
            notify.NCFG["disk_free_gb"] = 100
            cond, oneshot = notify._conditions()
        self.assertEqual(sorted(cond), ["container:bazarr", "container:radarr", "disk:/data", "queue:sonarr:1", "service:sab",
                                        "tracker:h", "vpn:qbit"])
        self.assertEqual(cond["service:sab"], ("service", "SABnzbd is down", "refused", "high"))
        self.assertEqual(cond["queue:sonarr:1"][2], "a; b")
        self.assertEqual(cond["disk:/data"][2], "10 GB free")
        self.assertEqual(sorted(o[0] for o in oneshot), ["failed:radarr:8", "failed:sonarr:8", "request:5"])
        hist = self.fake.called("GET", "/api/v3/history")[0]["query"]
        self.assertEqual(hist["eventType"], "4")


if __name__ == "__main__":
    unittest.main()
