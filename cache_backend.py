import json
import threading
import time


class SharedCache:
    def __init__(self, redis_url="", default_ttl=24):
        self.redis_url = (redis_url or "").strip()
        self.default_ttl = max(1, int(default_ttl))
        self._memory = {}
        self._lock = threading.Lock()
        self._redis = None
        if self.redis_url:
            try:
                import redis
                client = redis.Redis.from_url(self.redis_url, socket_connect_timeout=1.5, socket_timeout=1.5, decode_responses=True)
                client.ping()
                self._redis = client
            except Exception:
                self._redis = None

    @property
    def mode(self):
        return "redis" if self._redis is not None else "memory"

    def get(self, key):
        if self._redis is not None:
            try:
                raw = self._redis.get(key)
                return json.loads(raw) if raw else None
            except Exception:
                pass
        now = time.time()
        with self._lock:
            item = self._memory.get(key)
            if not item:
                return None
            exp, payload = item
            if exp < now:
                self._memory.pop(key, None)
                return None
            return json.loads(json.dumps(payload))

    def set(self, key, payload, ttl=None):
        ttl = max(1, int(ttl or self.default_ttl))
        if self._redis is not None:
            try:
                self._redis.setex(key, ttl, json.dumps(payload, separators=(",", ":"), ensure_ascii=False))
                return
            except Exception:
                pass
        with self._lock:
            self._memory[key] = (time.time() + ttl, json.loads(json.dumps(payload)))
            if len(self._memory) > 512:
                now = time.time()
                expired = [k for k,v in self._memory.items() if v[0] <= now]
                for k in expired[:160]: self._memory.pop(k, None)
                if len(self._memory) > 512:
                    for k,_ in sorted(self._memory.items(), key=lambda kv: kv[1][0])[:96]: self._memory.pop(k, None)

    def delete(self, key):
        if self._redis is not None:
            try:
                self._redis.delete(key)
            except Exception:
                pass
        with self._lock:
            self._memory.pop(key, None)
