import math
import hashlib


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def haversine_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1 = math.radians(float(lat1))
    p2 = math.radians(float(lat2))
    dp = math.radians(float(lat2) - float(lat1))
    dl = math.radians(float(lon2) - float(lon1))
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1 - a)))


def point_to_segment_distance_m(lat, lon, lon1, lat1, lon2, lat2):
    # Small-area equirectangular projection is sufficient for corridor proximity checks.
    lat0 = math.radians((float(lat1) + float(lat2) + float(lat)) / 3.0)
    sx = 111320.0 * max(0.15, math.cos(lat0))
    sy = 110540.0
    px, py = (float(lon) - float(lon1)) * sx, (float(lat) - float(lat1)) * sy
    bx, by = (float(lon2) - float(lon1)) * sx, (float(lat2) - float(lat1)) * sy
    denom = bx * bx + by * by
    if denom <= 1e-9:
        return math.hypot(px, py)
    t = clamp((px * bx + py * by) / denom, 0.0, 1.0)
    return math.hypot(px - bx * t, py - by * t)


def min_distance_to_geometry_m(lat, lon, coords):
    if not coords:
        return 10**9
    if len(coords) == 1:
        try:
            return haversine_m(lat, lon, coords[0][1], coords[0][0])
        except Exception:
            return 10**9
    stride = max(1, (len(coords) - 1) // 1600)
    best = 10**9
    for i in range(0, len(coords) - 1, stride):
        j = min(len(coords) - 1, i + stride)
        try:
            d = point_to_segment_distance_m(lat, lon, coords[i][0], coords[i][1], coords[j][0], coords[j][1])
            best = min(best, d)
        except Exception:
            pass
    return best


def sanitize_bearing(value):
    try:
        v = float(value)
    except Exception:
        return None
    if not math.isfinite(v):
        return None
    return round(v % 360.0, 1)


def sanitize_speed(value):
    try:
        v = float(value)
    except Exception:
        return None
    if not math.isfinite(v) or v < 0:
        return None
    return round(min(v, 70.0), 2)


def bearing_delta_deg(a, b):
    return abs(((float(a) - float(b) + 180.0) % 360.0) - 180.0)


def route_initial_bearing(route):
    coords = ((route or {}).get("geometry") or {}).get("coordinates") or []
    valid = []
    for c in coords[:100]:
        try:
            lon, lat = float(c[0]), float(c[1])
        except Exception:
            continue
        if -180 <= lon <= 180 and -90 <= lat <= 90:
            valid.append((lon, lat))
    if len(valid) < 2:
        return None
    a = valid[0]
    for b in valid[1:]:
        if haversine_m(a[1], a[0], b[1], b[0]) < 14:
            continue
        y = math.sin(math.radians(b[0] - a[0])) * math.cos(math.radians(b[1]))
        x = math.cos(math.radians(a[1])) * math.sin(math.radians(b[1])) - math.sin(math.radians(a[1])) * math.cos(math.radians(b[1])) * math.cos(math.radians(b[0] - a[0]))
        return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0
    return None


def apply_start_direction_guard(routes, bearing=None, speed=None, moving_threshold=1.2):
    routes = list(routes or [])
    b = sanitize_bearing(bearing)
    s = sanitize_speed(speed)
    if b is None or s is None or s < moving_threshold or not routes:
        return routes, {"active": False, "rejected": 0, "bearing": b, "speed_mps": s}
    accepted = []
    rejected = 0
    for route in routes:
        rb = route_initial_bearing(route)
        delta = bearing_delta_deg(rb, b) if rb is not None else None
        route["_start_direction_bearing"] = round(rb, 1) if rb is not None else None
        route["_start_direction_delta"] = round(delta, 1) if delta is not None else None
        ok = delta is None or delta <= 112.0
        route["_start_direction_ok"] = ok
        if ok:
            accepted.append(route)
        else:
            rejected += 1
    if not accepted:
        return routes, {"active": True, "rejected": 0, "bearing": b, "speed_mps": s, "fallback": "provider-set"}
    return accepted, {"active": True, "rejected": rejected, "bearing": b, "speed_mps": s}


def route_signature(route):
    coords = ((route or {}).get("geometry") or {}).get("coordinates") or []
    if not coords:
        return ""
    step = max(1, len(coords) // 18)
    sample = coords[::step][:20]
    raw = "|".join(f"{float(c[0]):.4f},{float(c[1]):.4f}" for c in sample if len(c) >= 2)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:18]


def route_spatial_cells(route, cell_m=72):
    coords = ((route or {}).get("geometry") or {}).get("coordinates") or []
    valid = []
    for c in coords:
        try:
            valid.append((float(c[0]), float(c[1])))
        except Exception:
            pass
    if len(valid) < 2:
        return set()
    avg_lat = sum(c[1] for c in valid) / len(valid)
    lat_step = max(.00012, float(cell_m) / 110540.0)
    lon_step = max(.00012, float(cell_m) / (111320.0 * max(.22, math.cos(math.radians(avg_lat)))))
    stride = max(1, len(valid) // 700)
    cells = {(int(round(lat / lat_step)), int(round(lon / lon_step))) for lon, lat in valid[::stride]}
    lon, lat = valid[-1]
    cells.add((int(round(lat / lat_step)), int(round(lon / lon_step))))
    return cells


def route_overlap_ratio(a, b):
    ca, cb = route_spatial_cells(a), route_spatial_cells(b)
    if not ca or not cb:
        return 1.0 if route_signature(a) == route_signature(b) else 0.0
    return len(ca & cb) / max(1, min(len(ca), len(cb)))


def select_diverse_routes(routes, max_routes=6, max_overlap=.93, sort_key=None):
    ordered = list(routes or [])
    if sort_key:
        ordered.sort(key=sort_key)
    out = []
    for route in ordered:
        if not ((route or {}).get("geometry") or {}).get("coordinates"):
            continue
        if any(route_overlap_ratio(route, other) >= max_overlap for other in out):
            continue
        out.append(route)
        if len(out) >= max_routes:
            break
    return out or ordered[:1]
