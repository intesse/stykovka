"""Разбор свободной фразы в бриф поездки. Ключ только из окружения / .env."""

from __future__ import annotations

import json
import os
import re
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
REPO_ENV = ROOT.parent / ".env"


def load_env() -> dict[str, str]:
    env = dict(os.environ)
    for path in (REPO_ENV, ROOT / ".env"):
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            env.setdefault(key.strip(), value.strip())
    return env


SYSTEM = """Ты разбираешь запрос туриста в JSON. Верни ТОЛЬКО JSON без markdown.
Поля:
- origin: город выезда, по умолчанию Москва
- destination: город назначения или null
- date_from: YYYY-MM-DD или null
- date_to: YYYY-MM-DD или null
- adults: целое, по умолчанию 2
- budget_rub: число или null
- notes: коротко особые пожелания
Сегодняшняя дата: {today}.
Если сказано «выходные» без дат — ближайшая суббота–воскресенье.
Если назван один день, date_to = date_from + 2 дня.
Города пиши по-русски в именительном падеже.
"""


def _extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text).strip()
        text = re.sub(r"```$", "", text).strip()
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError("no json")
    return json.loads(match.group(0))


EXPLAIN_SYSTEM = """Ты голос турагента. Объясни одним коротким абзацем, почему поездка стыкуется именно так.
Пиши по-русски, 4–6 предложений, без markdown и без списков.
Опирайся только на факты из JSON. Не добавляй цены, класс вагона, багаж, сроки отмены, адреса, кафе и достопримечательности, если их нет во входных данных.
Не пиши, что отель уведомлён, и не пиши, что билеты куплены.
Назови время прибытия точно как в фактах. Не пиши «ранним утром», если прибытие в 09:00 или позже. Не пиши «утром», если прибытие в 12:00 или позже.
Если прибытие раньше 14:00, скажи, что номер может быть ещё не готов и багаж можно оставить на ресепшене. Не пиши, что разместиться можно после стандартного заезда, если прибытие раньше 14:00.
Если выезд и приезд в разные дни, скажи, что ночь проходит в дороге и отель начинается с дня приезда.
Бесплатную отмену и завтрак называй только если в фактах это true. Если false, не пиши, что они есть.
"""


def _llm_chat(system: str, user: str, timeout: int = 20, fast: bool = False) -> str | None:
    env = load_env()
    key = env.get("ZHIPUAI_API_KEY")
    if not key:
        return None
    base = env.get("ZHIPU_BASE_URL", "https://api.z.ai/api/paas/v4").rstrip("/")
    model = env.get("ZHIPU_MODEL", "glm-4.5-air")
    payload = {
        "model": model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    if fast and model.startswith("glm-4") and any(host in base for host in ("z.ai", "bigmodel.cn")):
        payload["thinking"] = {"type": "disabled"}  # параметр GLM: ответ без долгих рассуждений
    req = urllib.request.Request(
        base + "/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode())
    content = ((body.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    text = content.strip()
    return text or None


def parse_with_llm(query: str) -> dict[str, Any] | None:
    content = _llm_chat(SYSTEM.format(today=date.today().isoformat()), query, timeout=40)
    if not content:
        return None
    return _extract_json(content)


def stitch_facts(brief: dict[str, Any], option: dict[str, Any], weather: dict[str, Any], rescue: dict[str, Any] | None = None) -> dict[str, Any]:
    outbound = option.get("outbound") or {}
    inbound = option.get("inbound") or {}
    hotel = option.get("hotel") or {}
    extra = option.get("extra_night") or {}
    return {
        "origin": brief.get("origin"),
        "destination": brief.get("destination"),
        "date_from": brief.get("date_from"),
        "date_to": brief.get("date_to"),
        "adults": brief.get("adults"),
        "budget_rub": brief.get("budget_rub"),
        "package": option.get("title"),
        "outbound": {
            "transport": outbound.get("transport"),
            "carriers": outbound.get("carriers") or [],
            "train_number": outbound.get("train_number"),
            "flight_number": outbound.get("flight_number"),
            "departure_at": outbound.get("departure_at"),
            "arrival_at": outbound.get("arrival_at"),
            "price_party": outbound.get("price_party"),
        },
        "inbound": {
            "transport": inbound.get("transport"),
            "carriers": inbound.get("carriers") or [],
            "train_number": inbound.get("train_number"),
            "flight_number": inbound.get("flight_number"),
            "departure_at": inbound.get("departure_at"),
            "arrival_at": inbound.get("arrival_at"),
            "price_party": inbound.get("price_party"),
        },
        "hotel": {
            "name": hotel.get("name"),
            "room_name": hotel.get("room_name"),
            "price": hotel.get("price"),
            "meal_name": hotel.get("meal_name"),
            "breakfast": hotel.get("breakfast"),
            "free_cancellation": hotel.get("free_cancellation"),
        },
        "check_in": option.get("check_in"),
        "check_out": option.get("check_out"),
        "nights": option.get("nights"),
        "stay_notes": option.get("stay_notes") or [],
        "extra_night": extra.get("text"),
        "total": option.get("total"),
        "budget_left": option.get("budget_left"),
        "food_buffer": option.get("food_buffer"),
        "weather_note": weather.get("note"),
        "rescue": (rescue or {}).get("text"),
        "checks": [item.get("text") for item in (option.get("checks") or [])],
    }


def explain_stitch(
    brief: dict[str, Any],
    option: dict[str, Any],
    weather: dict[str, Any] | None = None,
    rescue: dict[str, Any] | None = None,
) -> str | None:
    facts = stitch_facts(brief, option, weather or {}, rescue)
    try:
        text = _llm_chat(EXPLAIN_SYSTEM, json.dumps(facts, ensure_ascii=False), timeout=20)
    except Exception:
        return None
    if not text:
        return None
    cleaned = re.sub(r"[#*_`]+", "", text).strip()
    if len(cleaned) < 40:
        return None
    return cleaned[:900]


MONTHS = {
    "январ": 1,
    "феврал": 2,
    "март": 3,
    "апрел": 4,
    "мая": 5,
    "май": 5,
    "июн": 6,
    "июл": 7,
    "август": 8,
    "сентябр": 9,
    "октябр": 10,
    "ноябр": 11,
    "декабр": 12,
}

# Основы слов, чтобы узнавать город в любом падеже. Длинные идут раньше коротких.
CITIES = [
    ("санкт-петербург", "Санкт-Петербург"), ("петербург", "Санкт-Петербург"), ("питер", "Санкт-Петербург"),
    ("нижний новгород", "Нижний Новгород"), ("нижнего новгород", "Нижний Новгород"), ("нижнем новгород", "Нижний Новгород"),
    ("великий новгород", "Великий Новгород"), ("великого новгород", "Великий Новгород"),
    ("минеральные воды", "Минеральные Воды"), ("ростов-на-дону", "Ростов-на-Дону"), ("ростов", "Ростов-на-Дону"),
    ("калининград", "Калининград"), ("екатеринбург", "Екатеринбург"), ("владивосток", "Владивосток"),
    ("новосибирск", "Новосибирск"), ("петрозаводск", "Петрозаводск"), ("архангельск", "Архангельск"),
    ("красноярск", "Красноярск"), ("волгоград", "Волгоград"), ("краснодар", "Краснодар"), ("челябинск", "Челябинск"),
    ("ярославл", "Ярославль"), ("мурманск", "Мурманск"), ("смоленск", "Смоленск"), ("кисловодск", "Кисловодск"),
    ("владимир", "Владимир"), ("астрахан", "Астрахань"), ("саратов", "Саратов"), ("воронеж", "Воронеж"),
    ("иркутск", "Иркутск"), ("москв", "Москва"), ("казан", "Казань"), ("самар", "Самара"), ("вологд", "Вологда"),
    ("тюмен", "Тюмень"), ("псков", "Псков"), ("сочи", "Сочи"), ("минск", "Минск"), ("перм", "Пермь"),
    ("томск", "Томск"), ("омск", "Омск"), ("уфа", "Уфа"), ("уфу", "Уфа"), ("уфы", "Уфа"), ("тул", "Тула"),
]


def _find_city(text: str, skip: str | None = None) -> str | None:
    for needle, title in CITIES:
        if title != skip and re.search(r"(?<![а-я])" + needle, text):
            return title
    return None


def _next_weekend(today: date) -> tuple[date, date]:
    # ближайшая суббота; если сегодня суббота — эти выходные
    delta = (5 - today.weekday()) % 7
    saturday = today + timedelta(days=delta)
    return saturday, saturday + timedelta(days=1)


def parse_fallback(query: str) -> dict[str, Any]:
    q = query.lower().replace("ё", "е")
    today = date.today()
    origin = "Москва"
    destination = None
    from_match = re.search(r"из\s+([а-я\-]+(?:\s+[а-я\-]+)?)", q)
    to_match = re.search(r"(?:^|\s)в\s+([а-я\-]+(?:\s+[а-я\-]+)?)", q)
    if from_match:
        origin = _find_city(from_match.group(1)) or origin
    if to_match:
        destination = _find_city(to_match.group(1))
    if not destination:
        destination = _find_city(q, skip=origin)
    adults = 2
    counted = re.search(r"(\d+)\s*(?:взросл|человек|чел\b)", q)
    if counted:
        adults = max(1, int(counted.group(1)))
    elif re.search(r"\b(один|одна|соло|1 взрослый)\b", q):
        adults = 1
    elif re.search(r"\b(вдвоем|двое|двоих)\b", q):
        adults = 2
    elif re.search(r"\b(втроем|трое|троих)\b", q):
        adults = 3
    elif re.search(r"\b(вчетвером|четверо|четверых)\b", q):
        adults = 4
    budget = None
    money = re.search(r"до\s*(\d[\d\s]*)\s*(к|тыс|тысяч)?", q)
    if money:
        budget = int(re.sub(r"\s+", "", money.group(1)))
        if money.group(2) or budget < 1000:
            budget *= 1000
    date_from = date_to = None
    dm = re.search(r"(?:с\s*)?(\d{1,2})\s*(?:[–—\-]|по)\s*(\d{1,2})\s+([а-я]+)", q)
    across = re.search(r"(\d{1,2})\s+([а-я]+)\s*(?:[–—\-]|по|до)\s*(\d{1,2})\s+([а-я]+)", q)
    if across:
        months = [next((v for k, v in MONTHS.items() if across.group(i).startswith(k)), None) for i in (2, 4)]
        if all(months):
            year = today.year if months[0] >= today.month else today.year + 1
            last = year + (1 if months[1] < months[0] else 0)
            date_from = date(year, months[0], int(across.group(1))).isoformat()
            date_to = date(last, months[1], int(across.group(3))).isoformat()
    elif dm:
        month = next((v for k, v in MONTHS.items() if dm.group(3).startswith(k)), None)
        if month:
            year = today.year if month >= today.month else today.year + 1
            date_from = date(year, month, int(dm.group(1))).isoformat()
            date_to = date(year, month, int(dm.group(2))).isoformat()
    elif "выходн" in q:
        a, b = _next_weekend(today)
        date_from, date_to = a.isoformat(), b.isoformat()
    return {
        "origin": origin,
        "destination": destination,
        "date_from": date_from,
        "date_to": date_to,
        "adults": adults,
        "budget_rub": budget,
        "notes": "",
        "parser": "fallback",
    }


def lift_past_dates(brief: dict[str, Any]) -> dict[str, Any]:
    today = date.today()
    for key in ("date_from", "date_to"):
        value = brief.get(key)
        if not value:
            continue
        try:
            parsed = datetime.fromisoformat(str(value)[:10]).date()
        except ValueError:
            continue
        while parsed < today:
            parsed = parsed.replace(year=parsed.year + 1)
        brief[key] = parsed.isoformat()
    if brief.get("date_from") and brief.get("date_to") and brief["date_to"] < brief["date_from"]:
        end = datetime.fromisoformat(brief["date_to"]).date().replace(
            year=datetime.fromisoformat(brief["date_from"]).date().year
        )
        if end < datetime.fromisoformat(brief["date_from"]).date():
            end = end.replace(year=end.year + 1)
        brief["date_to"] = end.isoformat()
    return brief


def parse_query(query: str) -> dict[str, Any]:
    brief = None
    try:
        brief = parse_with_llm(query)
        if brief:
            brief["parser"] = "llm"
    except Exception:
        brief = None
    if not brief:
        brief = parse_fallback(query)
    brief.setdefault("origin", "Москва")
    brief.setdefault("adults", 2)
    brief["adults"] = int(brief.get("adults") or 2)
    if brief.get("budget_rub"):
        brief["budget_rub"] = int(brief["budget_rub"])
    brief = lift_past_dates(brief)
    missing = [k for k in ("destination", "date_from", "date_to") if not brief.get(k)]
    brief["missing"] = missing
    brief["query"] = query
    return brief
