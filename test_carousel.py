# Deluge Carousel. Copyright © 2026 Ray Munro.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests against a mock Deluge web UI served over real HTTP."""

import gzip
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import carousel


class MockDeluge:
    def __init__(self):
        self.torrents = {}
        self.moved = []
        self.logins = 0
        self.connected = False
        self.config = {"max_active_downloading": 2, "max_active_limit": 8}
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                result, error = None, None
                method, params = request["method"], request["params"]
                if self.headers["Content-Type"] != "application/json":
                    error = {"message": "bad content type"}
                elif method == "auth.check_session":
                    result = "session=ok" in (self.headers["Cookie"] or "")
                elif method == "auth.login":
                    mock.logins += 1
                    result = params[0] == "secret"
                elif "session=ok" not in (self.headers["Cookie"] or ""):
                    error = {"message": "Not authenticated"}
                elif method == "web.connected":
                    result = mock.connected
                elif method == "web.get_hosts":
                    result = [["host1", "127.0.0.1", 58846, "localclient"]]
                elif method == "web.connect":
                    mock.connected = True
                elif method == "core.get_torrents_status":
                    result = mock.torrents
                elif method == "core.get_config_values":
                    result = mock.config
                elif method == "core.queue_bottom":
                    mock.moved.append(params[0])
                body = gzip.compress(json.dumps(
                    {"result": result, "error": error, "id": request["id"]}).encode())
                self.send_response(200)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(body)))
                if method == "auth.login" and result:
                    self.send_header("Set-Cookie", "session=ok; Path=/")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def add(self, torrent_id, state="Downloading", **extra):
        self.torrents[torrent_id] = {
            "name": torrent_id, "state": state, "progress": 10.0, "total_done": 0,
            "download_payload_rate": 0, "is_auto_managed": True, "is_finished": False,
            "num_seeds": 0, "label": "", **extra}


class RotatorTest(unittest.TestCase):
    def setUp(self):
        self.mock = MockDeluge()
        self.addCleanup(self.mock.server.server_close)
        self.addCleanup(self.mock.server.shutdown)
        self.now = 0
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config_dir = folder.name

    def make(self, **env):
        env = {"DELUGE_URL": self.mock.url, "DELUGE_PASSWORD": "secret",
               "DRY_RUN": "false", "CONFIG_DIR": self.config_dir, **env}
        settings = carousel.Settings(env)
        client = carousel.Deluge(settings.url, settings.password)
        return carousel.Rotator(settings, client, clock=lambda: self.now)

    def run_for(self, r, minutes, speeds=None):
        """Check once a minute, growing each torrent by its speed in bytes/s."""
        for _ in range(minutes + 1):
            r.check()
            self.now += 60
            for torrent_id, speed in (speeds or {}).items():
                self.mock.torrents[torrent_id]["total_done"] += speed * 60

    def test_rotates_stalled_but_not_fast(self):
        self.mock.add("stalled")
        self.mock.add("fast")
        self.mock.add("next", "Queued")
        self.run_for(self.make(), 10, {"fast": 500_000})
        self.assertEqual(self.mock.moved, [["stalled"]])

    def test_waits_for_full_window(self):
        self.mock.add("stalled")
        self.mock.add("next", "Queued")
        self.run_for(self.make(), 9)
        self.assertEqual(self.mock.moved, [])

    def test_nothing_waiting_means_nothing_moves(self):
        self.mock.add("stalled")
        self.mock.add("paused", "Paused")
        self.mock.add("seeding", "Queued", is_finished=True)
        self.run_for(self.make(), 15)
        self.assertEqual(self.mock.moved, [])

    def test_limited_by_waiting_and_slowest_goes_last(self):
        for name in ("dead", "crawling", "slow"):
            self.mock.add(name)
        self.mock.add("q1", "Queued")
        self.mock.add("q2", "Queued")
        self.run_for(self.make(), 10, {"crawling": 1000, "slow": 5000})
        self.assertEqual(self.mock.moved, [["crawling", "dead"]])

    def test_dry_run_is_default_and_changes_nothing(self):
        self.mock.add("stalled")
        self.mock.add("next", "Queued")
        r = self.make(DRY_RUN="")
        self.run_for(r, 12)
        self.assertEqual(self.mock.moved, [])
        self.assertEqual(len(r.events), 1)

    def test_skips_excluded_and_unmanaged(self):
        self.mock.add("keep", label="keep")
        self.mock.add("manual", is_auto_managed=False)
        self.mock.add("next", "Queued")
        self.run_for(self.make(EXCLUDE_LABEL="Keep"), 12)
        self.assertEqual(self.mock.moved, [])

    def test_busy_line_is_left_alone(self):
        self.mock.add("stalled")
        self.mock.add("fast", download_payload_rate=11_000_000)
        self.mock.add("next", "Queued")
        self.run_for(self.make(LINE_SPEED_MBPS="100"), 10, {"fast": 11_000_000})
        self.assertEqual(self.mock.moved, [])

    def test_gap_restarts_the_window(self):
        self.mock.add("stalled")
        self.mock.add("next", "Queued")
        r = self.make()
        self.run_for(r, 5)
        self.now += 3600
        self.run_for(r, 5)
        self.assertEqual(self.mock.moved, [])

    def test_wrong_password(self):
        with self.assertRaisesRegex(RuntimeError, "password"):
            self.make(DELUGE_PASSWORD="nope").check()

    def test_no_password_means_no_login_attempt(self):
        with self.assertRaisesRegex(RuntimeError, "DELUGE_PASSWORD"):
            self.make(DELUGE_PASSWORD="").check()
        self.assertEqual(self.mock.logins, 0)

    def test_logs_in_only_once(self):
        self.run_for(self.make(), 3)
        self.assertEqual(self.mock.logins, 1)

    def test_web_interface(self):
        self.mock.add("busy", download_payload_rate=1000)
        self.mock.add("next", "Queued")
        r = self.make()
        r.check()
        server = carousel.serve(r, 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def get(path):
            url = f"http://127.0.0.1:{server.server_port}{path}"
            with urllib.request.urlopen(url) as response:
                return response.read().decode()

        status = json.loads(get("/api/status"))
        self.assertEqual([row["name"] for row in status["active"]], ["busy"])
        self.assertEqual(status["active"][0]["seconds_left"], 600)
        self.assertEqual([row["name"] for row in status["queue"]], ["next"])
        self.assertEqual(status["download"], 1000)
        self.assertIn("Ray Munro", get("/"))
        self.assertIn("GNU GENERAL PUBLIC LICENSE", get("/license"))
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/icon.png") as response:
            self.assertEqual(response.headers["Content-Type"], "image/png")
    def post(self, port, body, kind="application/json"):
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/settings", data=body, headers={"Content-Type": kind})
        with urllib.request.urlopen(request) as response:
            return json.loads(response.read())

    def test_threshold_set_from_web_page_is_used_and_kept(self):
        self.mock.add("modest")
        self.mock.add("next", "Queued")
        r = self.make()
        server = carousel.serve(r, 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        reply = self.post(server.server_port, b'{"min_speed_kbps": 100}')
        self.assertTrue(reply["saved"])
        self.run_for(r, 10, {"modest": 50 * 1024})
        self.assertEqual(self.mock.moved, [["modest"]])
        self.assertEqual(self.make().settings.min_speed, 100 * 1024)
        # Changing the container setting takes over again.
        self.assertEqual(self.make(MIN_SPEED_KBPS="30").settings.min_speed, 30 * 1024)

    def test_bad_threshold_requests_are_refused(self):
        r = self.make()
        server = carousel.serve(r, 0)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        for body, kind in ((b'{"min_speed_kbps": -1}', "application/json"),
                           (b'{"min_speed_kbps": NaN}', "application/json"),
                           (b'{"min_speed_kbps": "5"}', "application/json"),
                           (b'[]', "application/json"),
                           (b'{"min_speed_kbps": 5}', "text/plain")):
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.post(server.server_port, body, kind)
            caught.exception.close()
        self.assertEqual(r.settings.min_speed, 20 * 1024)

    def test_without_config_folder_applies_but_is_not_kept(self):
        settings = self.make(CONFIG_DIR=self.config_dir + "/missing").settings
        settings.set_min_speed(40)
        self.assertEqual((settings.min_speed, settings.saved), (40 * 1024, False))


if __name__ == "__main__":
    unittest.main()
