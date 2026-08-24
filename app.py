import hashlib
import hmac
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

from flask import Flask, jsonify, request

from cache_backend import SharedCache
from config import Settings
from context_store import ContextStore
from mapbox_provider import MapboxProvider
from route_engine import RouteEngine, normalize_job
from runtime import CapacityGate, Metrics, system_snapshot


settings = Settings.from_env()
app = Flask(__name__)
app.config["JSON_SORT_KEYS"] = False

provider = MapboxProvider(
    settings.mapbox_token,
    language=settings.mapbox_language,
    timeout_s=settings.request_timeout_s,
    provider_cache_ttl_s=settings.provider_cache_ttl_s,
)
context_store = ContextStore(settings.database_url, enabled=settings.allow_db_context)
cache = SharedCache(settings.redis_url, default_ttl=settings.route_cache_ttl_s)
engine = RouteEngine(
    provider,
    max_display_routes=settings.max_display_routes,
    micro_route_budget=settings.micro_route_budget,
    micro_min_eta_gain_s=settings.micro_min_eta_gain_s,
    adaptive_variant_budget=settings.adaptive_variant_budget,
    safety_variant_budget=settings.safety_variant_budget,
)
gate = CapacityGate(settings.node_capacity)
metrics = Metrics()


def _provided_secret():
    auth = str(request.headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return str(request.headers.get("X-VAIGO-Secret") or "").strip()


def _authorized():
    if not settings.central_api_secret:
        # Fail closed in production; only localhost may run without a secret for smoke tests.
        return request.remote_addr in {"127.0.0.1", "::1", None} and os.environ.get("VAIGO_ALLOW_INSECURE_LOCAL", "0") in {"1","true","yes","on"}
    supplied = _provided_secret()
    return bool(supplied and hmac.compare_digest(supplied, settings.central_api_secret))


def _require_auth():
    if not _authorized():
        return jsonify({"ok": False, "error": "unauthorized_node_request"}), 401
    return None


def _node_snapshot(include_system=True):
    mapbox_ready = provider.ready()
    ready_reason = "ready" if mapbox_ready else "MAPBOX_ACCESS_TOKEN não configurado"
    snap = {
        "node_id": settings.node_id,
        "node_name": settings.node_name,
        "region": settings.node_region,
        "version": settings.app_version,
        "status": "online" if mapbox_ready else "degraded",
        "healthy": mapbox_ready,
        "ready_reason": ready_reason,
        **gate.snapshot(),
        **metrics.snapshot(),
        "cache_mode": cache.mode,
        "database_context": context_store.ready(),
        "mapbox_ready": provider.ready(),
    }
    if include_system:
        snap.update(system_snapshot())
    return snap


def _context_for(job, raw_payload, lightweight=False):
    supplied = raw_payload.get("context")
    if isinstance(supplied, dict):
        return {
            "reports": list(supplied.get("reports") or [])[:500],
            "risk_zones": list(supplied.get("risk_zones") or [])[:400],
            "flow_samples": list(supplied.get("flow_samples") or [])[:400],
            "source": "central-payload",
        }
    return context_store.load(job["start"], job["end"], lightweight=lightweight)


def _cache_key(job, context):
    # Request ID is intentionally excluded so the same calculation can be reused.
    normalized = {
        "start": {"lat": round(job["start"]["lat"], 5), "lon": round(job["start"]["lon"], 5)},
        "end": {"lat": round(job["end"]["lat"], 5), "lon": round(job["end"]["lon"], 5)},
        "profile": job["profile"], "mode": job["mode"], "depart_at": job.get("depart_at"),
        "heading": None if job.get("heading") is None else round(float(job.get("heading")), -1),
        "speed_bucket": None if job.get("speed") is None else round(float(job.get("speed")), 0),
        "reroute": bool(job.get("reroute")), "preferences": job.get("preferences"),
        "professional_driver": bool(job.get("professional_driver")), "local_hour": job.get("local_hour"),
        "safety_bias": round(float(job.get("safety_bias") or 68), 0), "traffic_bias": round(float(job.get("traffic_bias") or 62), 0),
        "context_fingerprint": hashlib.sha256(json.dumps({
            "reports": [(x.get("id"), x.get("confirmations"), x.get("severity"), x.get("created_at")) for x in (context.get("reports") or [])[:120]],
            "zones": [(x.get("id"), x.get("updated_at"), x.get("active"), x.get("block_routes")) for x in (context.get("risk_zones") or [])[:120]],
        }, sort_keys=True, default=str).encode()).hexdigest()[:14],
    }
    raw = json.dumps(normalized, sort_keys=True, separators=(",", ":"), default=str)
    return "vaigo:route:" + hashlib.sha256(raw.encode()).hexdigest()


def _calculate_payload(raw_payload, kind="route"):
    started = time.perf_counter()
    try:
        job = normalize_job(raw_payload)
    except Exception as exc:
        metrics.record((time.perf_counter() - started) * 1000, False, kind)
        return {"ok": False, "error": "invalid_route_job", "detail": str(exc)[:220]}, 400

    context = _context_for(job, raw_payload, lightweight=(job.get("mode") == "fastest"))
    key = _cache_key(job, context)
    cached = cache.get(key)
    if cached is not None:
        metrics.cache_hit()
        cached = dict(cached)
        cached["cache"] = {"hit": True, "mode": cache.mode}
        cached["node"] = _node_snapshot(include_system=False)
        cached["request_id"] = job["request_id"]
        metrics.record((time.perf_counter() - started) * 1000, True, kind)
        return cached, 200
    metrics.cache_miss()

    if not gate.try_acquire():
        snap = _node_snapshot(include_system=False)
        metrics.record((time.perf_counter() - started) * 1000, False, kind)
        return {
            "ok": False,
            "error": "node_capacity_reached",
            "retryable": True,
            "node": snap,
            "request_id": job["request_id"],
        }, 429

    try:
        result = engine.calculate(job, context)
        result["cache"] = {"hit": False, "mode": cache.mode}
        result["node"] = _node_snapshot(include_system=False)
        cache.set(key, result, settings.route_cache_ttl_s)
        metrics.record((time.perf_counter() - started) * 1000, True, kind)
        return result, 200
    except Exception as exc:
        metrics.record((time.perf_counter() - started) * 1000, False, kind)
        return {
            "ok": False,
            "error": "route_calculation_failed",
            "detail": str(exc)[:320],
            "retryable": True,
            "request_id": job.get("request_id"),
            "node": _node_snapshot(include_system=False),
        }, 502
    finally:
        gate.release()


@app.get("/")
def root():
    return jsonify({
        "service": "VAIGO Route Node",
        "node": settings.node_name,
        "version": settings.app_version,
        "endpoints": ["/livez", "/healthz", "/readyz", "/v1/route/calculate", "/v1/route/precalculate", "/v1/metrics", "/v1/config"],
    })


@app.get("/livez")
def livez():
    """Process liveness for Render. Does not require Mapbox/PostgreSQL."""
    return jsonify({"ok": True, "alive": True, "node_id": settings.node_id, "version": settings.app_version}), 200


@app.get("/healthz")
def healthz():
    if not settings.health_public:
        denied = _require_auth()
        if denied: return denied
    snap = _node_snapshot()
    return jsonify(snap), 200


@app.get("/readyz")
def readyz():
    if not settings.health_public:
        denied = _require_auth()
        if denied: return denied
    ok = provider.ready()
    return jsonify({"ready": ok, "mapbox_ready": provider.ready(), "node_id": settings.node_id, "version": settings.app_version}), 200 if ok else 503


@app.get("/v1/metrics")
def node_metrics():
    denied = _require_auth()
    if denied: return denied
    return jsonify(_node_snapshot())


@app.get("/v1/config")
def node_config():
    denied = _require_auth()
    if denied: return denied
    return jsonify(settings.public_dict())


@app.post("/v1/route/calculate")
def calculate_route():
    denied = _require_auth()
    if denied: return denied
    payload = request.get_json(silent=True) or {}
    body, status = _calculate_payload(payload, "route")
    return jsonify(body), status


@app.post("/v1/route/precalculate")
def precalculate_routes():
    """Calculate multiple modes from one shared candidate pool.

    V2 performs the expensive Mapbox base + micro-route exploration once, then
    scores the same pool as Fastest/Safest/Smart. Cached modes are reused and do
    not consume another capacity slot.
    """
    denied = _require_auth()
    if denied: return denied
    payload = request.get_json(silent=True) or {}
    modes = payload.get("modes") or ["safest", "fastest"]
    modes = [str(x).lower() for x in modes if str(x).lower() in {"safest","fastest","smart","quietest"}][:4]
    modes = list(dict.fromkeys(modes))
    if not modes:
        return jsonify({"ok": False, "error": "no_valid_modes"}), 400
    started = time.perf_counter()
    try:
        seed = dict(payload); seed["mode"] = modes[0]
        job = normalize_job(seed)
    except Exception as exc:
        metrics.record((time.perf_counter()-started)*1000, False, "precalc-bundle")
        return jsonify({"ok":False,"error":"invalid_route_job","detail":str(exc)[:220]}),400

    context = _context_for(job, payload, lightweight=all(m == "fastest" for m in modes))
    results = {}
    missing = []
    for mode in modes:
        one = dict(job); one["mode"] = mode
        key = _cache_key(one, context)
        cached = cache.get(key)
        if cached is not None:
            metrics.cache_hit()
            body = dict(cached)
            body["request_id"] = job["request_id"]
            body["cache"] = {"hit": True, "mode": cache.mode, "bundle": True}
            body["node"] = _node_snapshot(include_system=False)
            results[mode] = body
        else:
            metrics.cache_miss(); missing.append(mode)

    if missing:
        if not gate.try_acquire():
            metrics.record((time.perf_counter()-started)*1000, False, "precalc-bundle")
            return jsonify({"ok":False,"error":"node_capacity_reached","retryable":True,"results":results,"node":_node_snapshot(include_system=False),"request_id":job["request_id"]}), 207 if results else 429
        try:
            computed = engine.calculate_bundle(job, context, missing)
            for mode, body in computed.items():
                body["cache"] = {"hit": False, "mode": cache.mode, "bundle": True}
                body["node"] = _node_snapshot(include_system=False)
                one = dict(job); one["mode"] = mode
                cache.set(_cache_key(one, context), body, settings.route_cache_ttl_s)
                results[mode] = body
        except Exception as exc:
            metrics.record((time.perf_counter()-started)*1000, False, "precalc-bundle")
            return jsonify({"ok":bool(results),"error":"route_calculation_failed","detail":str(exc)[:320],"retryable":True,"results":results,"node":_node_snapshot(include_system=False)}), 207 if results else 502
        finally:
            gate.release()
    metrics.record((time.perf_counter()-started)*1000, True, "precalc-bundle")
    ordered_results = {m: results[m] for m in modes if m in results}
    return jsonify({"ok":bool(ordered_results),"results":ordered_results,"shared_pool":True,"processing_ms":round((time.perf_counter()-started)*1000,1),"node":_node_snapshot(include_system=False)}), 200


@app.post("/v1/cache/invalidate")
def invalidate_route_cache():
    denied = _require_auth()
    if denied: return denied
    payload = request.get_json(silent=True) or {}
    key = str(payload.get("cache_key") or "")
    if key.startswith("vaigo:route:"):
        cache.delete(key)
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "invalid_cache_key"}), 400


@app.errorhandler(404)
def not_found(_):
    return jsonify({"ok": False, "error": "not_found"}), 404


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "10000"))
    app.run(host="0.0.0.0", port=port, threaded=True)
