"""Погода Open-Meteo. Если даты дальше горизонта прогноза — климат прошлого года."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from typing import Any


def _get(url: str, timeout: int = 20) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": "stykovka-hackathon/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def geocode(city: str) -> dict[str, Any] | None:
    q = urllib.parse.urlencode({"name": city, "count": 1, "language": "ru", "format": "json"})
    data = _get(f"https://geocoding-api.open-meteo.com/v1/search?{q}")
    results = data.get("results") or []
    return results[0] if results else None


def _daily(url: str) -> list[dict[str, Any]]:
    data = _get(url)
    daily = data.get("daily") or {}
    days = []
    for i, day in enumerate(daily.get("time") or []):
        days.append(
            {
                "date": day,
                "tmax": (daily.get("temperature_2m_max") or [None])[i],
                "tmin": (daily.get("temperature_2m_min") or [None])[i],
                "precip": (daily.get("precipitation_sum") or [None])[i],
            }
        )
    return days


def weather_for_stay(city: str, check_in: str, check_out: str) -> dict[str, Any]:
    place = geocode(city)
    if not place:
        return {"ok": False, "source": "Open-Meteo", "note": "Город не нашёлся в геокодере."}

    lat, lon = place["latitude"], place["longitude"]
    start = date.fromisoformat(check_in)
    end = date.fromisoformat(check_out)
    today = date.today()
    horizon = today + timedelta(days=14)
    params = {
        "latitude": lat,
        "longitude": lon,
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum",
        "timezone": "auto",
        "start_date": check_in,
        "end_date": check_out,
    }
    qs = urllib.parse.urlencode(params)

    forecast_failed = False
    if end <= horizon:
        try:
            days = _daily(f"https://api.open-meteo.com/v1/forecast?{qs}")
            if days and any(item.get("tmax") is not None for item in days):
                return {
                    "ok": True,
                    "mode": "forecast",
                    "source": "Open-Meteo",
                    "place": place.get("name") or city,
                    "days": days,
                    "note": "Прогноз Open-Meteo.",
                }
            forecast_failed = True
        except Exception:
            forecast_failed = True

    last_year_start = start.replace(year=start.year - 1)
    last_year_end = end.replace(year=end.year - 1)
    archive_params = dict(params)
    archive_params["start_date"] = last_year_start.isoformat()
    archive_params["end_date"] = last_year_end.isoformat()
    days = _daily(
        "https://archive-api.open-meteo.com/v1/archive?" + urllib.parse.urlencode(archive_params)
    )
    shifted = []
    for item in days:
        old = date.fromisoformat(item["date"])
        shifted.append({**item, "date": old.replace(year=old.year + 1).isoformat(), "climate_of": item["date"]})
    return {
        "ok": True,
        "mode": "climate",
        "source": "Open-Meteo Archive",
        "place": place.get("name") or city,
        "days": shifted,
        "fallback": "failed" if forecast_failed else "horizon",
        "note": (
            "Прогноз сейчас не загрузился. Показана погода тех же дат прошлого года."
            if forecast_failed
            else "Прогноз на эти даты ещё недоступен. Показана погода тех же дат прошлого года."
        ),
    }


def rain_risk(weather: dict[str, Any]) -> bool:
    for day in weather.get("days") or []:
        precip = day.get("precip") or 0
        if precip >= 3:
            return True
    return False
