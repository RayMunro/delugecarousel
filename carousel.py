#!/usr/bin/env python3
# Deluge Carousel. Copyright © 2026 Ray Munro.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Move slow or stalled Deluge downloads to the back of the queue.

Deluge's own queue then stops them and starts the next torrents in line.
Nothing is ever removed, and torrents you paused by hand are left alone.
Standard library only.
"""

import gzip
import json
import math
import os
import sys
import threading
import time
import urllib.request
from collections import deque
from http.cookiejar import CookieJar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

__version__ = "1.1.0"
COPYRIGHT = "Copyright © 2026 Ray Munro. Licensed under GPL-3.0-or-later."
HERE = Path(__file__).resolve().parent

FIELDS = [
    "name", "state", "progress", "total_done", "download_payload_rate",
    "queue", "is_auto_managed", "is_finished", "num_seeds", "label",
    "upload_payload_rate",
]


def log(message):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), message, flush=True)


def valid_speed(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("Speed must be a number")
    if not math.isfinite(value) or not 0 <= value <= 1_000_000:
        raise ValueError("Speed must be between 0 and 1000000 KiB/s")
    return float(value)


class Settings:
    def __init__(self, env=os.environ):
        def number(name, default, minimum):
            raw = env.get(name, "").strip() or str(default)
            try:
                value = float(raw)
            except ValueError:
                raise SystemExit(f"{name} must be a number, got {raw!r}")
            if value < minimum:
                raise SystemExit(f"{name} must be at least {minimum}")
            return value

        self.url = (env.get("DELUGE_URL", "").strip() or "http://localhost:8112").rstrip("/")
        self.password = env.get("DELUGE_PASSWORD", "")
        # The container setting. A speed saved from the web page overrides it
        # until the container setting is changed.
        self.default_min_speed = number("MIN_SPEED_KBPS", 20, 0) * 1024
        self.min_speed = self.default_min_speed
        self.file = Path(env.get("CONFIG_DIR", "").strip() or "/config") / "settings.json"
        self.saved = False
        self.load()
        self.window = number("STALL_MINUTES", 10, 1) * 60
        self.interval = number("CHECK_SECONDS", 10, 5)
        self.max_per_cycle = int(number("MAX_ROTATIONS", 3, 1))
        # Line speed in megabits per second. 0 turns the busy-line check off.
        self.line_speed = number("LINE_SPEED_MBPS", 0, 0) * 1_000_000 / 8
        self.busy_percent = number("BUSY_PERCENT", 80, 1)
        self.exclude_label = env.get("EXCLUDE_LABEL", "").strip().lower()
        self.dry_run = env.get("DRY_RUN", "true").strip().lower() not in ("false", "0", "no", "off")
        self.web_port = int(number("WEB_PORT", 8113, 0))

    def load(self):
        try:
            data = json.loads(self.file.read_text())
            if data["container_value"] * 1024 == self.default_min_speed:
                self.min_speed = valid_speed(data["min_speed_kbps"]) * 1024
                self.saved = True
        except (OSError, ValueError, KeyError, TypeError):
            pass  # nothing saved yet, or the file is unreadable

    def set_min_speed(self, kbps):
        """Apply a new slow speed now, and keep it if /config is writable."""
        kbps = valid_speed(kbps)
        self.min_speed = kbps * 1024
        data = {"min_speed_kbps": kbps, "container_value": self.default_min_speed / 1024}
        try:
            if not self.file.parent.is_dir():
                raise OSError("no config folder")
            temp = self.file.with_suffix(".tmp")
            temp.write_text(json.dumps(data))
            temp.replace(self.file)
            self.saved = True
        except OSError:
            self.saved = False
        log(f"Slow speed set to {kbps:g} KiB/s" + ("" if self.saved else " (until restart)"))


class Deluge:
    """Minimal client for the Deluge Web JSON-RPC API."""

    def __init__(self, url, password):
        self.endpoint = url + "/json"
        self.password = password
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(CookieJar()))
        self.request_id = 0

    def call(self, method, *params):
        self.request_id += 1
        body = json.dumps({"method": method, "params": list(params), "id": self.request_id})
        request = urllib.request.Request(
            self.endpoint, data=body.encode(),
            headers={"Content-Type": "application/json", "Accept": "application/json"})
        with self.opener.open(request, timeout=30) as response:
            raw = response.read()
        if raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        reply = json.loads(raw)
        if reply.get("error"):
            raise RuntimeError(f"{method}: {reply['error'].get('message', reply['error'])}")
        return reply.get("result")

    def connect(self):
        """Log in if needed, and attach the web UI to a daemon if it is not already."""
        if not self.password:
            raise RuntimeError("Set DELUGE_PASSWORD to the Deluge web UI password")
        if not self.call("auth.check_session") and not self.call("auth.login", self.password):
            raise RuntimeError("Deluge rejected the web UI password")
        if self.call("web.connected"):
            return
        hosts = self.call("web.get_hosts")
        if not hosts:
            raise RuntimeError("The Deluge web UI has no daemon configured")
        self.call("web.connect", hosts[0][0])
        if not self.call("web.connected"):
            raise RuntimeError("The Deluge web UI could not connect to its daemon")


class Rotator:
    def __init__(self, settings, client, clock=time.monotonic):
        self.settings = settings
        self.client = client
        self.clock = clock
        self.history = {}  # torrent id -> deque of (time, bytes downloaded)
        self.events = deque(maxlen=100)
        self.speeds = deque()  # (unix time, download bytes/s) for the last hour
        self.moves = 0
        self.snapshot = {"active": [], "queue": [], "speeds": [], "events": [], "warnings": [],
                         "download": 0, "upload": 0, "moves": 0, "error": None, "checked": None}

    def measure(self, torrent_id, done, now):
        """Average bytes/s over the window, or None until a full window is seen."""
        samples = self.history.setdefault(torrent_id, deque())
        # A large gap means Deluge was unreachable, so start the window again.
        if samples and now - samples[-1][0] > max(180, self.settings.interval * 3):
            samples.clear()
        samples.append((now, done))
        while len(samples) > 1 and now - samples[1][0] >= self.settings.window:
            samples.popleft()
        start, start_done = samples[0]
        if now - start < self.settings.window:
            return None
        return max(0, done - start_done) / (now - start)

    def check(self):
        s = self.settings
        self.client.connect()
        torrents = self.client.call("core.get_torrents_status", {}, FIELDS)
        config = self.client.call(
            "core.get_config_values", ["max_active_downloading", "max_active_limit"])
        now = self.clock()

        active, slow, waiting, queue, total_rate, upload = [], [], [], [], 0, 0
        downloading_ids = set()
        for torrent_id, t in torrents.items():
            total_rate += t.get("download_payload_rate", 0)
            upload += t.get("upload_payload_rate", 0)
            if t.get("is_finished"):
                continue
            excluded = bool(s.exclude_label) and (t.get("label") or "").lower() == s.exclude_label
            managed = bool(t.get("is_auto_managed"))
            if t["state"] == "Queued":
                if managed:
                    waiting.append(torrent_id)
                queue.append({"name": t["name"], "progress": t.get("progress", 0),
                              "position": t.get("queue", 0) + 1})
                continue
            if t["state"] != "Downloading":
                continue
            downloading_ids.add(torrent_id)
            average = self.measure(torrent_id, t.get("total_done", 0), now)
            row = {
                "name": t["name"],
                "progress": t.get("progress", 0),
                "rate": t.get("download_payload_rate", 0),
                "average": average,
                "seeds": t.get("num_seeds", 0),
                "note": "ok",
                "seconds_left": None,
            }
            if excluded:
                row["note"] = "excluded by label"
            elif not managed:
                row["note"] = "not auto managed"
            elif average is None:
                row["note"] = "measuring"
                started = self.history[torrent_id][0][0]
                row["seconds_left"] = max(0, round(s.window - (now - started)))
            elif average < s.min_speed:
                row["note"] = "slow"
                slow.append((average, torrent_id, row))
            active.append(row)

        # Forget torrents that stopped downloading so they get a fresh window later.
        for torrent_id in list(self.history):
            if torrent_id not in downloading_ids:
                del self.history[torrent_id]

        warnings = []
        if config.get("max_active_downloading", -1) < 0 and config.get("max_active_limit", -1) < 0:
            warnings.append("Deluge has no active download limit, so nothing ever waits in "
                            "the queue. Set Preferences > Queue > Total active downloading.")

        busy = s.line_speed > 0 and total_rate >= s.line_speed * s.busy_percent / 100
        if busy:
            warnings.append("Your line is busy, so nothing is being rotated.")
        elif slow and waiting:
            self.rotate(sorted(slow, key=lambda item: item[0], reverse=True), len(waiting))

        stamp = time.time()
        self.speeds.append((round(stamp), total_rate))
        while self.speeds[0][0] < stamp - 3600:
            self.speeds.popleft()

        # Copies only, so the web threads never see these change under them.
        self.snapshot = {
            "active": sorted(active, key=lambda row: row["rate"], reverse=True),
            "queue": sorted(queue, key=lambda row: row["position"]),
            "speeds": list(self.speeds), "events": list(self.events),
            "warnings": warnings, "download": total_rate, "upload": upload,
            "moves": self.moves, "error": None,
            "checked": time.strftime("%Y-%m-%d %H:%M:%S"),
        }

    def rotate(self, slow, waiting):
        """`slow` is ordered fastest first, so the worst ends up last in the queue."""
        count = min(len(slow), waiting, self.settings.max_per_cycle)
        chosen = slow[-count:]
        ids = [torrent_id for _, torrent_id, _ in chosen]
        if not self.settings.dry_run:
            self.client.call("core.queue_bottom", ids)
            self.moves += len(ids)
        verb = "Would move" if self.settings.dry_run else "Moved"
        for average, torrent_id, row in chosen:
            message = (f"{verb} to the back of the queue: {row['name']} "
                       f"(averaged {average / 1024:.1f} KiB/s)")
            log(message)
            self.events.appendleft((time.strftime("%Y-%m-%d %H:%M:%S"), message))
            row["note"] = "would rotate" if self.settings.dry_run else "rotated"
            # Start a new window, which also stops dry run repeating itself every check.
            del self.history[torrent_id]

    def run_forever(self):
        last_error = None
        while True:
            try:
                self.check()
                if last_error:
                    log("Connected to Deluge again")
                last_error = None
            except Exception as error:  # keep running through restarts and outages
                if str(error) != last_error:
                    log(f"Check failed: {error}")
                last_error = str(error)
                self.snapshot = dict(self.snapshot, error=last_error)
            time.sleep(self.settings.interval)


def status(rotator):
    s = rotator.settings
    return dict(rotator.snapshot, version=__version__, copyright=COPYRIGHT, dry_run=s.dry_run,
                min_speed=s.min_speed, window=s.window, interval=s.interval,
                line_speed=s.line_speed)


def serve(rotator, port):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            try:
                if self.path == "/":
                    kind, body = "text/html", (HERE / "web.html").read_bytes()
                elif self.path == "/api/status":
                    kind, body = "application/json", json.dumps(status(rotator)).encode()
                elif self.path == "/icon.png":
                    kind, body = "image/png", (HERE / "icon.png").read_bytes()
                elif self.path == "/license":
                    kind, body = "text/plain", (HERE / "LICENSE").read_bytes()
                else:
                    self.send_error(404)
                    return
            except OSError:
                self.send_error(500, "A file is missing from the app folder")
                return
            self.send_response(200)
            self.send_header("Content-Type", kind if kind.startswith("image/") else f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if self.path != "/api/settings":
                self.send_error(404)
                return
            # Other websites cannot send this content type here without
            # permission, which stops them changing the setting.
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                self.send_error(415)
                return
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 < length <= 1000:
                    raise ValueError("Bad request size")
                rotator.settings.set_min_speed(
                    json.loads(self.rfile.read(length))["min_speed_kbps"])
            except (ValueError, KeyError, TypeError):
                self.send_error(400, "Speed must be a number from 0 to 1000000")
                return
            body = json.dumps({"saved": rotator.settings.saved}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def drop_root(folder="/config"):
    """Hand the config folder to Unraid's nobody:users, then stop being root."""
    if not hasattr(os, "getuid") or os.getuid() != 0:
        return
    uid, gid = int(os.environ.get("PUID", 99)), int(os.environ.get("PGID", 100))
    if os.path.isdir(folder):
        for path in (folder, os.path.join(folder, "settings.json")):
            if os.path.exists(path):
                os.chown(path, uid, gid)
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)


def main():
    drop_root(os.environ.get("CONFIG_DIR", "").strip() or "/config")
    settings = Settings()
    rotator = Rotator(settings, Deluge(settings.url, settings.password))
    if settings.web_port:
        serve(rotator, settings.web_port)
    log(f"Deluge Carousel {__version__}. {COPYRIGHT}")
    log(f"Watching {settings.url} ({'dry run' if settings.dry_run else 'live'})")
    rotator.run_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
