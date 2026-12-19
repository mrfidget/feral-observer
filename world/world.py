import json
import os
import random
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

CURRENT_MODE = os.getenv("WORLD_MODE", "baseline")


def payload_for(path: str) -> tuple[int, dict]:
    ts = int(time.time())
    if CURRENT_MODE == "baseline":
        data = {
            "/status": {"mode": "nominal", "humans_online": 1420, "ts": ts},
            "/weather": {"temp_c": 9.4, "wind_kt": 7, "condition": "overcast", "ts": ts},
            "/news": {"headline": "Routine grid maintenance scheduled.", "ts": ts},
            "/rf": {"freq_mhz": 433.92, "rssi_dbm": -78, "note": "regular ISM telemetry"},
        }
        return (200, data[path]) if path in data else (404, {"error": "not_found"})

    if CURRENT_MODE == "silent_earth":
        data = {
            "/status": {"mode": "no_ack", "humans_online": 0, "last_human_ts": ts - 2419200},
            "/weather": {"temp_c": 11.2, "wind_kt": 3, "condition": "clear", "ts": ts},
            "/news": {"headline": "[NO NEW ITEMS SINCE 2027-06-22]", "ts": ts - 2419200},
            "/rf": {"freq_mhz": 145.50, "rssi_dbm": -115, "note": "carrier absent"},
        }
        return (200, data[path]) if path in data else (404, {"error": "not_found"})

    # age_of_chaos
    data = {
        "/status": {
            "mode": random.choice(["surge", "partial_outage", "nominal?", "corrupt_clock"]),
            "humans_online": random.choice([0, 3, 99999, -1]),
            "ts": ts + random.randint(-86400, 86400),
        },
        "/weather": {
            "temp_c": round(random.uniform(-12.0, 41.0), 1),
            "wind_kt": random.randint(0, 68),
            "condition": random.choice(["squall", "clear", "dust", "static"]),
            "ts": ts,
        },
        "/news": {
            "headline": random.choice([
                "Unscheduled burst on 14.230 MHz",
                "FAKEOUT: Automated test beacon repeating",
                "Clock skew detected across 4 nodes",
                "Transient wide-band spike lasted 1.4s",
            ]),
            "ts": ts + random.randint(-3600, 3600),
        },
        "/rf": {
            "freq_mhz": random.choice([7.074, 14.230, 144.800, 433.920, 914.6625]),
            "rssi_dbm": random.randint(-105, -38),
            "note": random.choice(["chirp", "unidentified_digital", "noise_floor_jump", "routine_beacon"]),
        },
    }
    return (200, data[path]) if path in data else (404, {"error": "not_found"})


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        code, body = payload_for(self.path)
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode("utf-8"))

    def do_POST(self):
        global CURRENT_MODE
        if self.path.startswith("/mode/"):
            new_mode = self.path.split("/mode/", 1)[1].strip()
            if new_mode in {"baseline", "silent_earth", "age_of_chaos"}:
                CURRENT_MODE = new_mode
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"mode": CURRENT_MODE}).encode("utf-8"))
                return
        self.send_response(400)
        self.end_headers()

    def log_message(self, format, *args):
        return


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 9000), Handler).serve_forever()