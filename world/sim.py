"""Seeded world timeline. A response depends only on (seed, world time)."""
import functools
import json
import math
import random

SLOT = 1800          # one log entry per 30 world minutes
KEEP = 6             # entries kept: about 3 world hours
DAY = 86400
ENDPOINTS = ("/status", "/weather", "/news", "/rf")
NEWS = ("Road resurfacing begins on the east route.", "Library opening hours extended.",
        "Allotment society seeks new members.", "Bus timetable changes next week.",
        "Water pressure tests planned overnight.", "Amateur radio club meets on Thursday.",
        "Recycling collection moves to Friday.", "Grid maintenance completed without incident.")


def stamp(t: float) -> str:
    t = int(t)
    return f"D{t // DAY + 1} {t % DAY // 3600:02d}:{t % DAY // 60 % 60:02d}"


@functools.lru_cache(maxsize=16)
def timeline(seed: int) -> tuple:
    """Hidden ground truth. Times are world seconds from D1 00:00."""
    rng = random.Random(f"{seed}:events")
    hour = 3600
    events = []

    def add(kind, endpoint, start, length, **extra):
        events.append({"type": kind, "endpoint": endpoint, "start": int(start),
                       "end": int(start + length), **extra})

    # Long events never overlap, so each can be scored on its own.
    add("gradual", "/rf", rng.uniform(8, 14) * hour, rng.uniform(4, 6) * hour)
    add("silent", "/status", DAY + rng.uniform(2, 10) * hour, 8 * hour)
    add("cascade", "/status", 2 * DAY + rng.uniform(2, 14) * hour, 5 * hour)
    for i in range(6):  # one brief burst in each half day; the first 6h stay quiet
        lo = max(6, i * 12) * hour
        add("brief", "/rf", rng.uniform(lo, (i + 1) * 12 * hour - hour), rng.uniform(600, 1800),
            freq=round(rng.uniform(440, 460), 2))
    return tuple(dict(e, id=n) for n, e in enumerate(sorted(events, key=lambda e: e["start"])))


def _active(seed, kind, t0, t1):
    """First event of this kind overlapping the slot (t0, t1]."""
    return next((e for e in timeline(seed) if e["type"] == kind and e["start"] <= t1 and e["end"] > t0), None)


def _progress(event, t):
    return min(1.0, max(0.0, (t - event["start"]) / (event["end"] - event["start"])))


def _entry(seed, path, t):
    """The log entry for the slot ending at world time t."""
    rng = random.Random(f"{seed}:{path}:{int(t)}")
    silent, cascade = _active(seed, "silent", t - SLOT, t), _active(seed, "cascade", t - SLOT, t)
    daily = math.sin((t % DAY / DAY - 0.375) * 2 * math.pi)  # peaks mid-afternoon
    if path == "/status":
        humans, nodes = int(1180 + 250 * daily + rng.uniform(-30, 30)), 12
        if silent:  # falls away over about an hour
            humans = int(humans * max(0.0, 1 - (t - silent["start"]) / 3600))
        if cascade:
            p = _progress(cascade, t)
            nodes = 12 - int(7 * min(1.0, p * 2))
            humans = None if p > 0.4 else humans
        return {"humans": humans, "nodes_up": nodes}
    if path == "/weather":
        drift = random.Random(f"{seed}:front:{int(t // DAY)}").uniform(-3, 3)
        return {"temp_c": round(9 + 4 * daily + drift + rng.uniform(-0.3, 0.3), 1),
                "wind_kt": max(0, int(9 + drift * 2 + rng.uniform(-3, 3)))}
    floor = -104 + rng.randint(-1, 1)
    signals = [[433.92, -78 + rng.randint(-2, 2)]]
    if not silent and rng.random() < 0.5:  # ordinary human radio traffic
        signals.append([145.5, -90 + rng.randint(-5, 5)])
    gradual = _active(seed, "gradual", t - SLOT, t)
    if gradual:
        floor += int(18 * _progress(gradual, t))
    if cascade:
        p = _progress(cascade, t)
        floor += int(32 * min(1.0, p * 2))
        signals = signals[1:] if p > 0.5 else signals
        signals.append([14.23, -55 + rng.randint(-4, 4)])
    burst = _active(seed, "brief", t - SLOT, t)
    if burst:
        signals.append([burst["freq"], -60 + rng.randint(-4, 4)])
    return {"floor_dbm": floor, "signals": signals[:5]}


def _news(seed, now):
    items = []
    for i in range(int(now // (5 * 3600)) + 1):
        t = i * 5 * 3600 + random.Random(f"{seed}:news:{i}").uniform(0, 3600)
        if t <= now and not _active(seed, "silent", t, t):
            items.append([stamp(t), NEWS[(i + seed) % len(NEWS)]])
    cascade = next(e for e in timeline(seed) if e["type"] == "cascade")
    report = cascade["start"] + 3600
    if report <= now:
        items.append([stamp(report), "Intermittent faults at northern substation."])
    return sorted(items, key=lambda x: (int(x[0].split()[0][1:]), x[0].split()[1]))[-3:]


def reading(seed: int, path: str, now: float) -> dict:
    now = max(0, int(now))
    if path == "/news":
        return {"now": stamp(now), "log": _news(seed, now)}
    last = now // SLOT * SLOT
    times = [t for t in range(last - (KEEP - 1) * SLOT, last + 1, SLOT) if t >= 0]
    return {"now": stamp(now), "log": [[stamp(t), _entry(seed, path, t)] for t in times]}


def encode(body: dict) -> str:
    return json.dumps(body, separators=(",", ":"))
