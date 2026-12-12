"""Local quota history. No prompts, account names or credentials."""

import sqlite3
import threading
import time
from contextlib import closing


def forecast(samples, now):
    """Predict exhaustion only from sustained growth in the current window."""
    if len(samples) < 3:
        return None
    first, last = samples[0], samples[-1]
    span = last[0] - first[0]
    growth = last[1] - first[1]
    if span < 600 or growth < 2 or last[1] >= 100 or now - last[0] > 1200:
        return None
    if any(a[1] > b[1] for a, b in zip(samples, samples[1:])):
        return None
    eta = last[0] + span * (100 - last[1]) / growth
    return eta if now < eta else None


class UsageHistory:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.last_prune = 0
        self.latest = {}

    def _open(self):
        db = sqlite3.connect(self.path, timeout=1)
        db.execute("""CREATE TABLE IF NOT EXISTS sample (
            provider TEXT, scope TEXT, label TEXT, stamp INTEGER,
            used REAL, reset REAL, PRIMARY KEY(provider,scope,label,stamp))""")
        return db

    def record(self, provider, scope, stamp, rows, thresholds=(), resets=False, *, persist=True):
        """Track crossings in memory. Only open the database with explicit consent."""
        events, inserts = [], []
        with self.lock:
            for label, pct, reset in rows:
                if reset and reset <= stamp:
                    continue
                key = (provider, scope, label)
                prev = self.latest.get(key)
                if prev:
                    if prev[0] > stamp:
                        continue
                    if prev[2] and prev[2] <= stamp and reset and reset > prev[2]:
                        if resets and pct < prev[1]:
                            events.append((label, "reset", pct))
                    else:
                        passed = [n for n in thresholds if prev[1] < n <= pct]
                        if passed:
                            events.append((label, "threshold", max(passed)))
                    if stamp - prev[0] < 600 and prev[1:] == (pct, reset, persist):
                        continue
                self.latest[key] = (stamp, pct, reset, persist)
                if persist:
                    inserts.append((*key, int(stamp), pct, reset))
            if inserts:
                with closing(self._open()) as db, db:
                    if stamp - self.last_prune >= 86400:
                        db.execute("DELETE FROM sample WHERE stamp < ?", (stamp - 93 * 86400,))
                        self.last_prune = stamp
                    db.executemany("INSERT OR REPLACE INTO sample VALUES(?,?,?,?,?,?)", inserts)
        return events

    def series(self, provider, scope, label, days=1):
        if not self.path.exists():
            return [], None
        now = time.time()
        with self.lock, closing(self._open()) as db:
            points = db.execute(
                "SELECT stamp,used,reset FROM sample WHERE provider=? AND scope=? "
                "AND label=? AND stamp>=? ORDER BY stamp",
                (provider, scope, label, now - days * 86400),
            ).fetchall()
        if not points:
            return [], None
        last_reset = points[-1][2]
        recent = [
            (ts, pct) for ts, pct, reset in points if ts > now - 6 * 3600 and reset == last_reset
        ]
        eta = forecast(recent, now)
        if last_reset and eta and eta >= last_reset:
            eta = None
        return points, eta
