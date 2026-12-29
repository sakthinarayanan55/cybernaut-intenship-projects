"""Live weather helper for the Farmer-only Irrigation tab using free Open-Meteo API (no API key)."""
import json
from urllib.error import URLError
from urllib.request import urlopen

from django.core.cache import cache
from django.utils.translation import gettext as _


def get_farm_weather(lat: float = 11.0168, lng: float = 76.9558) -> dict:
    """
    Fetch current weather & today's rain probability from Open-Meteo with 15-minute caching
    and graceful offline fallback so the Irrigation page always loads reliably.
    """
    lat_r = round(float(lat or 11.0168), 3)
    lng_r = round(float(lng or 76.9558), 3)
    cache_key = f"uu_weather_{lat_r}_{lng_r}"
    cached = cache.get(cache_key)
    if cached:
        return _with_hint(cached)

    url = (
        f"https://api.open-meteo.com/v1/forecast?latitude={lat_r}&longitude={lng_r}"
        "&current=temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m"
        "&daily=precipitation_probability_max&forecast_days=1&timezone=Asia%2FKolkata"
    )
    try:
        with urlopen(url, timeout=4) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        cur = raw.get("current", {})
        daily = raw.get("daily", {})
        rain_probs = daily.get("precipitation_probability_max") or [0]
        data = {
            "available": True,
            "temp_c": round(float(cur.get("temperature_2m", 0)), 1),
            "humidity": int(cur.get("relative_humidity_2m", 0)),
            "wind_kmh": round(float(cur.get("wind_speed_10m", 0)), 1),
            "precip_mm": round(float(cur.get("precipitation", 0)), 1),
            "rain_chance": int(rain_probs[0] or 0),
        }
        cache.set(cache_key, data, 900)  # 15 minutes
        return _with_hint(data)
    except (URLError, TimeoutError, ValueError, OSError):
        return {
            "available": False,
            "temp_c": None,
            "humidity": None,
            "wind_kmh": None,
            "precip_mm": None,
            "rain_chance": None,
            "hint_level": "neutral",
            "hint_text": _("Live weather is temporarily unavailable offline. Check local forecast before turning motors ON."),
        }


def _with_hint(data: dict) -> dict:
    """Attach translated irrigation recommendation dynamically for active EN/TA language."""
    out = dict(data)
    rain = int(out.get("rain_chance") or 0)
    precip = float(out.get("precip_mm") or 0)
    temp = float(out.get("temp_c") or 0)
    if precip > 0.5 or rain >= 60:
        out["hint_level"] = "rain"
        out["hint_text"] = _("Rain expected today — you can keep motors OFF to save water and electricity.")
    elif temp >= 34:
        out["hint_level"] = "hot"
        out["hint_text"] = _("Hot weather today — early morning or evening drip irrigation is recommended.")
    else:
        out["hint_level"] = "clear"
        out["hint_text"] = _("Clear weather — good conditions for scheduled irrigation.")
    return out
