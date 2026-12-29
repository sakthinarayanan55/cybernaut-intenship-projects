"""Dashboard aggregate caching utilities with targeted invalidation."""
from django.core.cache import cache

DASHBOARD_CACHE_TTL = 60  # seconds


def dashboard_cache_key(role: str, user_id: int | str) -> str:
    return f"uu:dash:{role}:{user_id}"


def get_cached_dashboard_stats(role: str, user_id: int | str, builder):
    """Return cached aggregate dict (60s TTL), computing via builder() on cache miss."""
    key = dashboard_cache_key(role, user_id)
    data = cache.get(key)
    if data is None:
        data = builder()
        cache.set(key, data, timeout=DASHBOARD_CACHE_TTL)
    return data


def invalidate_dashboard_cache(*user_ids: int | None, include_admin: bool = True) -> None:
    """Invalidate cached dashboard metrics for affected users and admin."""
    keys = []
    if include_admin:
        # Clear common admin key pattern; fallback delete_many handles missing keys gracefully
        keys.append("uu:dash:admin:global")
    for uid in user_ids:
        if not uid:
            continue
        for role in ("farmer", "buyer", "transporter", "waste_manager", "farm_owner", "admin"):
            keys.append(dashboard_cache_key(role, uid))
    if keys:
        cache.delete_many(keys)
