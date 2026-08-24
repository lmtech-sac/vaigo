import copy
import threading
import time
from urllib.parse import quote

import requests

from geo import clamp, haversine_m, sanitize_bearing, sanitize_speed


class MapboxProvider:
    DIRECTIONS_URL = "https://api.mapbox.com/directions/v5/mapbox"

    def __init__(self, token, language="pt-BR", timeout_s=18, provider_cache_ttl_s=8):
        self.token = (token or "").strip()
        self.language = language or "pt-BR"
        self.timeout_s = float(timeout_s)
        self.provider_cache_ttl_s = max(1, int(provider_cache_ttl_s))
        self.session = requests.Session()
        self._cache = {}
        self._cache_lock = threading.Lock()
        self._inflight = {}
        self._inflight_lock = threading.Lock()

    def ready(self):
        return bool(self.token and "your_mapbox" not in self.token.lower())

    def _cache_get(self, key):
        now = time.time()
        with self._cache_lock:
            item = self._cache.get(key)
            if not item:
                return None
            ts, payload = item
            if now - ts > self.provider_cache_ttl_s:
                self._cache.pop(key, None)
                return None
            return copy.deepcopy(payload)

    def _cache_put(self, key, payload):
        with self._cache_lock:
            self._cache[key] = (time.time(), copy.deepcopy(payload))
            if len(self._cache) > 256:
                oldest = sorted(self._cache.items(), key=lambda x: x[1][0])[:64]
                for k, _ in oldest:
                    self._cache.pop(k, None)

    def _get(self, url, params, timeout=None):
        if not self.ready():
            raise RuntimeError("MAPBOX_ACCESS_TOKEN não configurado neste node.")
        params = dict(params or {})
        params["access_token"] = self.token
        key = (url, tuple(sorted((str(k), str(v)) for k, v in params.items())))
        cached = self._cache_get(key)
        if cached is not None:
            return cached

        owner = False
        with self._inflight_lock:
            job = self._inflight.get(key)
            if job is None:
                job = {"event": threading.Event(), "result": None, "error": None}
                self._inflight[key] = job
                owner = True
        if owner:
            try:
                r = self.session.get(url, params=params, timeout=timeout or self.timeout_s)
                r.raise_for_status()
                result = r.json() or {}
                job["result"] = result
                self._cache_put(key, result)
            except Exception as exc:
                job["error"] = exc
            finally:
                job["event"].set()
                with self._inflight_lock:
                    self._inflight.pop(key, None)
        else:
            job["event"].wait(timeout=(timeout or self.timeout_s) + 2)
        if job.get("error"):
            raise RuntimeError(f"Mapbox indisponível: {job['error']}") from job["error"]
        if job.get("result") is None:
            raise RuntimeError("Timeout aguardando requisição Mapbox compartilhada.")
        return copy.deepcopy(job["result"])

    @staticmethod
    def _profile(profile):
        return {
            "walking": "walking",
            "cycling": "cycling",
            "driving": "driving-traffic",
            "motorcycle": "driving-traffic",
        }.get(profile, "driving-traffic")

    def routes(self, start_lon, start_lat, end_lon, end_lat, profile="driving", depart_at="now",
               alternatives=True, exclusions=None, extra_excludes=None, start_bearing=None,
               start_speed=None, reroute=False):
        used_profile = self._profile(profile)
        coords = f"{float(start_lon):.6f},{float(start_lat):.6f};{float(end_lon):.6f},{float(end_lat):.6f}"
        params = {
            "alternatives": "true" if alternatives else "false",
            "steps": "true",
            "geometries": "geojson",
            "overview": "full",
            "language": self.language,
            "annotations": "distance,duration,speed",
        }
        if used_profile == "driving-traffic":
            # V2 keeps only annotations consumed by the routing engine. Voice/banner
            # instruction payloads and maxspeed/closure annotations are intentionally
            # omitted here to reduce response size and JSON parsing on free nodes.
            params["annotations"] = "distance,duration,speed,congestion,congestion_numeric"
            params["depart_at"] = depart_at if depart_at else "now"
            bearing = sanitize_bearing(start_bearing)
            speed = sanitize_speed(start_speed)
            if bearing is not None and speed is not None and speed >= 1.2:
                params["bearings"] = f"{bearing:.0f},70;"
                params["continue_straight"] = "true"
                if reroute:
                    params["avoid_maneuver_radius"] = str(int(clamp(45 + speed * 7.0, 45, 160)))
            excludes = []
            for value in extra_excludes or []:
                value = str(value or "").strip().lower()
                if value in {"unpaved", "toll", "ferry", "motorway", "tunnel", "cash_only_tolls"} and value not in excludes:
                    excludes.append(value)
            for point in (exclusions or [])[:18]:
                try:
                    lon, lat = float(point[0]), float(point[1])
                    excludes.append(f"point({lon:.6f} {lat:.6f})")
                except Exception:
                    pass
            if excludes:
                params["exclude"] = ",".join(excludes)

        direct_km = haversine_m(start_lat, start_lon, end_lat, end_lon) / 1000.0
        timeout = min(32, max(self.timeout_s, 26 if direct_km > 1200 else self.timeout_s))
        url = f"{self.DIRECTIONS_URL}/{used_profile}/{coords}"
        try:
            data = self._get(url, params, timeout=timeout)
        except Exception:
            if used_profile != "driving-traffic":
                raise
            fallback = dict(params)
            fallback.pop("depart_at", None)
            fallback["annotations"] = "distance,duration,speed"
            used_profile = "driving"
            data = self._get(f"{self.DIRECTIONS_URL}/driving/{coords}", fallback, timeout=timeout)
        if data.get("code") != "Ok":
            raise RuntimeError(data.get("message") or "Mapbox não encontrou uma rota.")
        routes = data.get("routes") or []
        if not routes:
            raise RuntimeError("Mapbox não retornou alternativas de rota.")
        for route in routes:
            route["_profile_used"] = used_profile
            route["_provider"] = "mapbox"
        return routes
