import os
import threading
import time
from collections import deque
from contextlib import contextmanager


class CapacityGate:
    def __init__(self, capacity=4):
        self.capacity = max(1, int(capacity))
        self._sem = threading.BoundedSemaphore(self.capacity)
        self._lock = threading.Lock()
        self._active = 0
        self._accepted = 0
        self._rejected = 0

    def try_acquire(self):
        ok = self._sem.acquire(blocking=False)
        with self._lock:
            if ok:
                self._active += 1
                self._accepted += 1
            else:
                self._rejected += 1
        return ok

    def release(self):
        with self._lock:
            self._active = max(0, self._active - 1)
        self._sem.release()

    def snapshot(self):
        with self._lock:
            return {
                "active_jobs": self._active,
                "capacity": self.capacity,
                "available_slots": max(0, self.capacity - self._active),
                "accepted_jobs": self._accepted,
                "capacity_rejections": self._rejected,
                "occupancy_pct": round(100 * self._active / self.capacity, 1),
            }


class Metrics:
    def __init__(self, window=600):
        self.started_at = time.time()
        self._window = max(120, int(window))
        self._lock = threading.Lock()
        self._events = deque(maxlen=4000)  # (timestamp, duration_ms, success, kind)
        self._cache_hits = 0
        self._cache_misses = 0

    def record(self, duration_ms, success=True, kind="route"):
        now = time.time()
        with self._lock:
            self._events.append((now, float(duration_ms), bool(success), str(kind)))
            self._trim(now)

    def cache_hit(self):
        with self._lock:
            self._cache_hits += 1

    def cache_miss(self):
        with self._lock:
            self._cache_misses += 1

    def _trim(self, now):
        cutoff = now - self._window
        while self._events and self._events[0][0] < cutoff:
            self._events.popleft()

    def snapshot(self):
        now = time.time()
        with self._lock:
            self._trim(now)
            events = list(self._events)
            cache_hits, cache_misses = self._cache_hits, self._cache_misses
        recent = [e for e in events if e[0] >= now - 60]
        route_recent = [e for e in recent if e[3] == "route" or str(e[3]).startswith("precalc")]
        durations = sorted(e[1] for e in route_recent)
        avg = round(sum(durations) / len(durations), 1) if durations else 0.0
        if durations:
            idx = min(len(durations) - 1, max(0, int(round(.95 * (len(durations) - 1)))))
            p95 = round(durations[idx], 1)
        else:
            p95 = 0.0
        errors = sum(1 for e in route_recent if not e[2])
        total_cache = cache_hits + cache_misses
        return {
            "uptime_s": round(now - self.started_at),
            "requests_min": len(route_recent),
            "response_avg_ms": avg,
            "response_p95_ms": p95,
            "error_rate_pct": round(100 * errors / max(1, len(route_recent)), 2),
            "cache_hits": cache_hits,
            "cache_misses": cache_misses,
            "cache_hit_pct": round(100 * cache_hits / max(1, total_cache), 1),
        }


def system_snapshot():
    try:
        import psutil
        proc = psutil.Process(os.getpid())
        mem = psutil.virtual_memory()
        return {
            "cpu_pct": round(float(psutil.cpu_percent(interval=None)), 1),
            "memory_pct": round(float(mem.percent), 1),
            "process_memory_mb": round(proc.memory_info().rss / 1024 / 1024, 1),
            "pid": os.getpid(),
        }
    except Exception:
        return {"cpu_pct": None, "memory_pct": None, "process_memory_mb": None, "pid": os.getpid()}
