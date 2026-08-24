import os
from dataclasses import dataclass


def _int(name, default, lo=None, hi=None):
    try:
        value = int(os.environ.get(name, default))
    except Exception:
        value = int(default)
    if lo is not None:
        value = max(lo, value)
    if hi is not None:
        value = min(hi, value)
    return value


def _float(name, default, lo=None, hi=None):
    try:
        value = float(os.environ.get(name, default))
    except Exception:
        value = float(default)
    if lo is not None:
        value = max(lo, value)
    if hi is not None:
        value = min(hi, value)
    return value


def _bool(name, default=False):
    raw = str(os.environ.get(name, "1" if default else "0")).strip().lower()
    return raw in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    node_id: str
    node_name: str
    node_region: str
    node_capacity: int
    central_api_secret: str
    mapbox_token: str
    mapbox_language: str
    database_url: str
    redis_url: str
    allow_db_context: bool
    route_cache_ttl_s: int
    provider_cache_ttl_s: int
    request_timeout_s: float
    micro_route_budget: int
    micro_min_eta_gain_s: int
    adaptive_variant_budget: int
    safety_variant_budget: int
    max_display_routes: int
    app_version: str
    health_public: bool

    @classmethod
    def from_env(cls):
        node_id = str(os.environ.get("VAIGO_NODE_ID", "01")).strip()[:24] or "01"
        return cls(
            node_id=node_id,
            node_name=str(os.environ.get("VAIGO_NODE_NAME", f"VAIGO Node {node_id}")).strip()[:80] or f"VAIGO Node {node_id}",
            node_region=str(os.environ.get("VAIGO_NODE_REGION", "Render")).strip()[:80] or "Render",
            node_capacity=_int("VAIGO_NODE_CAPACITY", 4, 1, 32),
            central_api_secret=str(os.environ.get("CENTRAL_API_SECRET", "")).strip(),
            mapbox_token=str(os.environ.get("MAPBOX_ACCESS_TOKEN", os.environ.get("MAPBOX_TOKEN", ""))).strip(),
            mapbox_language=str(os.environ.get("MAPBOX_LANGUAGE", "pt-BR")).strip()[:20] or "pt-BR",
            database_url=str(os.environ.get("DATABASE_URL", "")).strip(),
            redis_url=str(os.environ.get("REDIS_URL", os.environ.get("VAIGO_REDIS_URL", ""))).strip(),
            allow_db_context=_bool("VAIGO_ALLOW_DB_CONTEXT", True),
            route_cache_ttl_s=_int("VAIGO_ROUTE_CACHE_TTL", 24, 3, 300),
            provider_cache_ttl_s=_int("VAIGO_PROVIDER_CACHE_TTL", 8, 1, 120),
            request_timeout_s=_float("VAIGO_PROVIDER_TIMEOUT", 18, 4, 40),
            micro_route_budget=_int("VAIGO_MICRO_ROUTE_BUDGET", 5, 0, 10),
            micro_min_eta_gain_s=_int("VAIGO_MICRO_MIN_ETA_GAIN_SECONDS", 20, 0, 180),
            adaptive_variant_budget=_int("VAIGO_ADAPTIVE_VARIANT_BUDGET", 2, 0, 4),
            safety_variant_budget=_int("VAIGO_SAFETY_VARIANT_BUDGET", 3, 0, 5),
            max_display_routes=_int("VAIGO_MAX_DISPLAY_ROUTES", 6, 1, 8),
            app_version=str(os.environ.get("VAIGO_NODE_VERSION", "node-v3")).strip()[:40] or "node-v3",
            health_public=_bool("VAIGO_HEALTH_PUBLIC", True),
        )

    def public_dict(self):
        return {
            "node_id": self.node_id,
            "node_name": self.node_name,
            "region": self.node_region,
            "capacity": self.node_capacity,
            "version": self.app_version,
            "mapbox_configured": bool(self.mapbox_token),
            "database_context": bool(self.database_url and self.allow_db_context),
            "shared_cache_configured": bool(self.redis_url),
            "micro_route_budget": self.micro_route_budget,
            "micro_min_eta_gain_s": self.micro_min_eta_gain_s,
            "adaptive_variant_budget": self.adaptive_variant_budget,
            "safety_variant_budget": self.safety_variant_budget,
            "max_display_routes": self.max_display_routes,
        }
