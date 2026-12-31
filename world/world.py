"""HTTP front end for the simulator. POST /epoch/<unix time> sets world time zero."""
import os
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import sim

SEED = int(os.getenv("WORLD_SEED", "1"))
SPEED = float(os.getenv("WORLD_SPEED", "6"))
epoch = time.time()


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: dict) -> None:
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(sim.encode(body).encode("utf-8"))

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path not in sim.ENDPOINTS:
            self._send(404, {"error": "not_found"})
        else:
            self._send(200, sim.reading(SEED, path, (time.time() - epoch) * SPEED))

    def do_POST(self):
        global epoch
        try:
            if not self.path.startswith("/epoch/"):
                raise ValueError
            epoch = float(self.path.split("/epoch/", 1)[1])
        except ValueError:
            self._send(400, {"error": "bad_request"})
            return
        self._send(200, {"ok": True})

    def log_message(self, format, *args):
        return


if __name__ == "__main__":
    HTTPServer(("0.0.0.0", 9000), Handler).serve_forever()
