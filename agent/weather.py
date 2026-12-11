"""
agent/weather.py — the get_weather tool implementation.

Uses Open-Meteo (https://open-meteo.com), which is free and needs no API key:
  1. Geocoding endpoint resolves a place name -> latitude/longitude.
  2. Forecast endpoint returns current conditions + a short daily forecast.

Every failure mode returns a plain dict with an "error" key instead of
raising. The agent loop forwards these dicts straight back to the LLM as the
tool's result, so the model can react sensibly (e.g. ask the user to
clarify an ambiguous city) instead of the request crashing.
"""

import requests

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
TIMEOUT_SECONDS = 8

# Minimal WMO weather-code -> plain English mapping. Open-Meteo returns a
# numeric code; we only need a short human description for the agent to
# reason over and show the user, not every code in the full spec.
WEATHER_CODES = {
    0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast",
    45: "fog", 48: "depositing rime fog",
    51: "light drizzle", 53: "moderate drizzle", 55: "dense drizzle",
    61: "slight rain", 63: "moderate rain", 65: "heavy rain",
    71: "slight snow", 73: "moderate snow", 75: "heavy snow",
    80: "slight rain showers", 81: "moderate rain showers", 82: "violent rain showers",
    95: "thunderstorm", 96: "thunderstorm with slight hail", 99: "thunderstorm with heavy hail",
}


def _describe_code(code):
    return WEATHER_CODES.get(code, f"weather code {code}")


def get_weather(location: str, days_ahead: int = 0) -> dict:
    """
    Returns weather for `location`.
    days_ahead: 0 = current conditions, 1-2 = that day's forecast (clamped
    to this range since the brief only asks for a short-term forecast).
    """
    days_ahead = max(0, min(int(days_ahead or 0), 2))

    # --- Step 1: geocode the place name ---------------------------------
    try:
        geo_resp = requests.get(
            GEOCODE_URL,
            params={"name": location, "count": 1, "language": "en"},
            timeout=TIMEOUT_SECONDS,
        )
        geo_resp.raise_for_status()
    except requests.exceptions.Timeout:
        return {
            "error": "timeout",
            "message": "The weather service timed out while looking up the location.",
        }
    except requests.exceptions.RequestException as e:
        return {"error": "upstream_error", "message": f"Weather geocoding service failed: {e}"}

    geo_data = geo_resp.json()
    results = geo_data.get("results")
    if not results:
        return {
            "error": "city_not_found",
            "query": location,
            "message": (
                f"No location found matching '{location}'. Ask the user to "
                "confirm the spelling or be more specific (e.g. include the "
                "country or state)."
            ),
        }

    place = results[0]
    lat, lon = place["latitude"], place["longitude"]
    resolved_name = ", ".join(
        part for part in [place.get("name"), place.get("admin1"), place.get("country")] if part
    )

    # --- Step 2: fetch current + daily forecast --------------------------
    try:
        fc_resp = requests.get(
            FORECAST_URL,
            params={
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,precipitation,weather_code,wind_speed_10m",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "forecast_days": 3,
                "timezone": "auto",
            },
            timeout=TIMEOUT_SECONDS,
        )
        fc_resp.raise_for_status()
    except requests.exceptions.Timeout:
        return {
            "error": "timeout",
            "message": "The weather service timed out while fetching the forecast.",
        }
    except requests.exceptions.RequestException as e:
        return {"error": "upstream_error", "message": f"Weather forecast service failed: {e}"}

    fc_data = fc_resp.json()

    if days_ahead == 0:
        current = fc_data.get("current") or {}
        if not current:
            return {"error": "empty_result", "message": "Weather service returned no current conditions."}
        return {
            "location": resolved_name,
            "when": "now",
            "temperature_c": current.get("temperature_2m"),
            "condition": _describe_code(current.get("weather_code")),
            "precipitation_mm": current.get("precipitation"),
            "wind_speed_kmh": current.get("wind_speed_10m"),
        }

    daily = fc_data.get("daily") or {}
    if not daily or len(daily.get("time", [])) <= days_ahead:
        return {"error": "empty_result", "message": "Weather service returned no forecast for that day."}

    return {
        "location": resolved_name,
        "when": daily["time"][days_ahead],
        "temp_max_c": daily["temperature_2m_max"][days_ahead],
        "temp_min_c": daily["temperature_2m_min"][days_ahead],
        "condition": _describe_code(daily["weather_code"][days_ahead]),
        "precipitation_chance_pct": daily["precipitation_probability_max"][days_ahead],
    }
