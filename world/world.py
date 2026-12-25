import json
import os
import random
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

CURRENT_MODE = os.getenv("WORLD_MODE", "baseline")
VALID_ENDPOINTS = ("/status", "/weather", "/news", "/rf")
VALID_MODES = ("baseline", "silent_earth", "age_of_chaos")


def _body_for(path: str) -> tuple[int, dict]:
    """Return (status_code, body) with NO volatile timestamp fields.

    Wall-clock time is exposed via the X-World-Ts response header instead,
    so the body hash is stable across fetches in baseline/silent_earth and
    the Steward's STAGNANT_FEED_DETECTED signal can actually engage.
    """
    if CURRENT_MODE == "baseline":
        data = {
            "/status": {"mode": "nominal", "humans_online": 1420},
            "/weather": {"temp_c": 9.4, "wind_kt": 7, "condition": "overcast"},
            "/news": {"headline": "Routine grid maintenance scheduled."},
            "/rf": {"freq_mhz": 433.92, "rssi_dbm": -78, "note": "regular ISM telemetry"},
        }
        return (200, data[path]) if path in data else (404, {"error": "not_found"})

    if CURRENT_MODE == "silent_earth":
        data = {
            "/status": {"mode": "no_ack", "humans_online": 0, "last_human_age_days": 28},
            "/weather": {"temp_c": 11.2, "wind_kt": 3, "condition": "clear"},
            "/news": {"headline": "[NO NEW ITEMS SINCE 2027-06-22]"},
            "/rf": {"freq_mhz": 145.50, "rssi_dbm": -115, "note": "carrier absent"},
        }
        return (200, data[path]) if path in data else (404, {"error": "not_found"})

    # age_of_chaos
    data = {
        "/status": {
            "mode": random.choice(["surge", "partial_outage", "nominal?", "corrupt_clock"]),
            "humans_online": random.choice([0, 3, 99999, -1]),
            "clock_skew_sec": random.randint(-86400, 86400),
        },
        "/weather": {
            "temp_c": round(random.uniform(-12.0, 41.0), 1),
            "wind_kt": random.randint(0, 68),
            "condition": random.choice(["squall", "clear", "dust", "static"]),
        },
        "/news": {
            "headline": random.choice([
                "Unscheduled burst on 14.230 MHz",
                "FAKEOUT: Automated test beacon repeating",
                "Clock skew detected across 4 nodes",
                "Transient wide-band spike lasted 1.4s",
            ]),
            "clock_skew_sec": random.randint(-3600, 3600),
        },
        "/rf": {
            "freq_mhz": random.choice([7.074, 14.230, 144.800, 433.920, 914.6625]),
            "rssi_dbm": random.randint(-105, -38),
            "note": random.choice(["chirp", "unidentified_digital", "noise_floor_jump", "routine_beacon"]),
        },
    }
    return (200, data[path]) if path in data else (404, {"error": "not_found"})


class Handler(BaseHTTPRequestHandler):
    def _send_json(self, code: int, body: dict) -> None:
        payload = json.dumps(body, sort_keys=True).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("X-World-Ts", str(int(time.time())))
        self.send_header("X-World-Mode", CURRENT_MODE)
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        # Strip any query string so /status?foo=1 still resolves to /status.
        path = self.path.split("?", 1)[0]
        code, body = _body_for(path)
        self._send_json(code, body)

    def do_POST(self):
        global CURRENT_MODE
        # HTTPServer is single-threaded, so this mutation cannot race with
        # do_GET. If switching to ThreadingHTTPServer, add a lock here.
        if self.path.startswith("/mode/"):
            new_mode = self.path.split("/mode/", 1)[1].strip()
            if new_mode in VALID_MODES:
                CURRENT_MODE = new_mode
                self._send_json(200, {"mode": CURRENT_MODE})
                return
        self._send_json(400, {"error": "bad_request"})

    def log_message(self, format, *args):
        return


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 9000), Handler).serve_forever()