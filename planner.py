"""Сборка поездки как у агента: ночи от прибытия, стыковки, бюджет, запасной план."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any

from tutu import checkout_link, search_hotels, search_multitransport
from weather import rain_risk, weather_for_stay

FOOD_PER_PERSON_DAY = 2500


def _dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value)


def _money(value: Any) -> float:
    if isinstance(value, dict):
        return float(value.get("amount") or 0)
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _party_price(variant: dict[str, Any]) -> float:
    if variant.get("price_party"):
        return _money(variant["price_party"])
    return _money(variant.get("price"))


def stay_from_legs(
    outbound: dict[str, Any], inbound: dict[str, Any], date_from: str, date_to: str
) -> tuple[str | None, str | None, list[str]]:
    notes: list[str] = []
    arr = _dt(outbound.get("arrival_at"))
    dep_back = _dt(inbound.get("departure_at"))
    check_in = date_from
    check_out = date_to
    if arr and dep_back and arr.date() == dep_back.date() and arr < dep_back:
        notes.append("Приезд и обратный путь в один день, ночевать не нужно.")
        return None, None, notes
    if arr:
        check_in = arr.date().isoformat()
        if arr.hour < 6:
            check_in = (arr.date() - timedelta(days=1)).isoformat()
            notes.append("Приезд до 6 утра: чтобы сразу лечь спать, отель взят с предыдущей даты. Если готовы подождать до заезда, эту ночь можно не брать.")
        elif arr.hour < 14:
            notes.append("Прибытие до стандартного заезда в 14:00: номер может быть ещё не готов, багаж можно оставить на ресепшене.")
        elif arr.hour >= 22:
            notes.append("Прибытие после 22:00: отелю нужен поздний заезд, иначе стойка может закрыться.")
        elif arr.hour >= 14:
            notes.append("Приезд после 14:00: номер уже должен быть готов, но время приезда лучше сообщить отелю.")
        if arr.date().isoformat() > date_from and check_in == arr.date().isoformat():
            notes.append(
                f"Ночной путь: выезд {date_from}, в городе только с {arr.date().isoformat()}. "
                "Отель начинается с дня приезда, а не с дня выезда."
            )
    if dep_back:
        check_out = dep_back.date().isoformat()
        if dep_back.hour < 12:
            notes.append("Обратный путь до полудня: выезд из отеля ранний, багаж лучше оставить на ресепшене.")
    if check_out <= check_in:
        check_out = (datetime.fromisoformat(check_in) + timedelta(days=1)).date().isoformat()
        notes.append("Стыковка дат получилась короткой: отель взят минимум на одну ночь.")
    return check_in, check_out, notes


def _nights(check_in: str | None, check_out: str | None) -> int:
    if not check_in or not check_out:
        return 0
    return max(0, (datetime.fromisoformat(check_out) - datetime.fromisoformat(check_in)).days)


def crash_test(option: dict[str, Any], brief: dict[str, Any]) -> dict[str, Any] | None:
    """Считает, сколько часов поездка держит сдвиг приезда. Цену новой ночи не выдумывает."""
    outbound = option.get("outbound") or {}
    inbound = option.get("inbound") or {}
    orig = _dt(option.get("original_arrival_at") or outbound.get("arrival_at"))
    back = _dt(inbound.get("departure_at"))
    if not orig or not back:
        return None
    base_leg = dict(outbound)
    base_leg["arrival_at"] = orig.isoformat()
    base_in, base_out, _ = stay_from_legs(base_leg, inbound, brief["date_from"], brief["date_to"])
    until_back = max(0.0, (back - orig).total_seconds() / 3600)
    horizon = min(36.0, until_back)
    hold = 0.0
    late_at = None
    dates_at = None
    miss_at = None
    no_stay_at = None
    broken_in = broken_out = None
    steps = int(round(horizon * 2))
    for step in range(0, steps + 1):
        hours = step / 2
        moment = orig + timedelta(hours=hours)
        delayed = dict(outbound)
        delayed["arrival_at"] = moment.isoformat()
        check_in, check_out, _ = stay_from_legs(delayed, inbound, brief["date_from"], brief["date_to"])
        if late_at is None and moment.hour >= 22:
            late_at = hours
        if dates_at is None and (check_in, check_out) != (base_in, base_out):
            dates_at = hours
            broken_in, broken_out = check_in, check_out
            if check_in is None:
                no_stay_at = hours
        if moment >= back:
            miss_at = hours
            break
        if (check_in, check_out) == (base_in, base_out):
            hold = hours
    if miss_at is None and until_back <= 36:
        miss_at = round(until_back * 2) / 2
    parts = [f"Даты отеля держатся {_hours_text(hold)}."]
    if late_at == 0:
        parts.append("Приезд уже после 22:00, отелю понадобится поздний заезд.")
    elif late_at is not None and (dates_at is None or late_at < dates_at):
        parts.append(f"Через {_hours_text(late_at)} приезд будет после 22:00, отелю понадобится поздний заезд.")
    if no_stay_at is not None:
        parts.append(
            f"Через {_hours_text(no_stay_at)} приезд и обратный путь окажутся в один день. "
            "Ночевать уже не нужно, новый отель не предлагаю."
        )
    elif dates_at is not None:
        parts.append(f"Через {_hours_text(dates_at)} заезд сдвинется на {broken_in}. Текущая ночь уже не подойдёт.")
    if miss_at is not None:
        parts.append(f"Через {_hours_text(miss_at)} можно не успеть на обратный путь.")
    parts.append("Это проверка «что если приедете позже», не прогноз задержки.")
    return {
        "hold_hours": hold,
        "late_checkin_hours": late_at,
        "dates_break_hours": dates_at,
        "miss_return_hours": miss_at,
        "no_stay": no_stay_at is not None,
        "no_stay_hours": no_stay_at,
        "broken_check_in": broken_in,
        "broken_check_out": broken_out,
        "base_check_in": base_in,
        "base_check_out": base_out,
        "text": " ".join(parts),
    }


def attach_crash(payload: dict[str, Any]) -> dict[str, Any]:
    brief = payload.get("brief") or {}
    for option in payload.get("options") or []:
        option["crash"] = crash_test(option, brief)
    return payload


def pick_hotel(hotels: list[dict[str, Any]], prefer: str) -> dict[str, Any] | None:
    scored = []
    for hotel in hotels:
        offer = hotel.get("best_offer") or {}
        price = _money(offer.get("price"))
        rating = float(hotel.get("rating") or 0)
        breakfast = 1 if offer.get("breakfast_included") else 0
        cancel = 1 if offer.get("free_cancellation") else 0
        if prefer == "cheap":
            score = -price + rating * 200
        elif prefer == "fast":
            score = rating * 1000 + breakfast * 400 + cancel * 200 - price * 0.05
        else:
            score = rating * 1200 + breakfast * 800 + cancel * 500 - price * 0.08
        scored.append((score, hotel))
    if not scored:
        return None
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[0][1]


def _variant_ok(variant: dict[str, Any]) -> bool:
    return bool(variant.get("departure_at") and variant.get("arrival_at") and _party_price(variant) > 0)


def choose_outbound(variants: list[dict[str, Any]], prefer: str) -> dict[str, Any] | None:
    pool = [v for v in variants if _variant_ok(v)]
    if not pool:
        return None
    if prefer == "cheap":
        pool.sort(key=_party_price)
        return pool[0]
    if prefer == "fast":
        pool.sort(key=lambda v: (v.get("duration_min") or 10**6, _party_price(v)))
        return pool[0]

    def calm_score(v: dict[str, Any]) -> tuple:
        arr = _dt(v.get("arrival_at"))
        hour = arr.hour if arr else 12
        day_arrival = 0 if 10 <= hour <= 18 else 1
        overnight = 1 if (v.get("duration_min") or 0) >= 600 else 0
        return (day_arrival, overnight, v.get("duration_min") or 10**6, _party_price(v))

    pool.sort(key=calm_score)
    return pool[0]


def choose_inbound(variants: list[dict[str, Any]], prefer: str) -> dict[str, Any] | None:
    pool = [v for v in variants if _variant_ok(v)]
    if not pool:
        return None
    if prefer == "cheap":
        pool.sort(key=_party_price)
        return pool[0]
    if prefer == "fast":
        pool.sort(key=lambda v: (v.get("duration_min") or 10**6, _party_price(v)))
        return pool[0]

    def calm_score(v: dict[str, Any]) -> tuple:
        dep = _dt(v.get("departure_at"))
        hour = dep.hour if dep else 12
        evening = 0 if 15 <= hour <= 21 else 1
        return (evening, v.get("duration_min") or 10**6, _party_price(v))

    pool.sort(key=calm_score)
    return pool[0]


def _ref_field(variant: dict[str, Any], *keys: str) -> Any:
    ref = variant.get("checkout_ref") or {}
    for key in keys:
        value = variant.get(key) or ref.get(key)
        if value:
            return value
    return None


def slim_leg(variant: dict[str, Any] | None) -> dict[str, Any] | None:
    if not variant:
        return None
    return {
        "transport": variant.get("transport"),
        "price_party": _party_price(variant),
        "duration_min": variant.get("duration_min"),
        "carriers": variant.get("carriers") or [],
        "train_number": _ref_field(variant, "train_number"),
        "flight_number": _ref_field(variant, "flight_number", "flight_no"),
        "service_class": _ref_field(variant, "service_class", "car_type", "cabin"),
        "departure_at": variant.get("departure_at"),
        "arrival_at": variant.get("arrival_at"),
        "from": ((variant.get("legs") or [{}])[0]).get("from"),
        "to": ((variant.get("legs") or [{}])[-1]).get("to"),
        "search_results_url": variant.get("search_results_url"),
        "checkout_ref": variant.get("checkout_ref") or {},
        "offer_id": variant.get("offer_id"),
    }


def slim_hotel(hotel: dict[str, Any] | None) -> dict[str, Any] | None:
    if not hotel:
        return None
    offer = hotel.get("best_offer") or {}
    return {
        "name": hotel.get("name"),
        "stars": hotel.get("stars"),
        "rating": hotel.get("rating"),
        "review_count": hotel.get("review_count"),
        "address": hotel.get("address"),
        "photo": (hotel.get("photos") or [None])[0],
        "price": _money(offer.get("price")),
        "room_name": offer.get("room_name"),
        "breakfast": bool(offer.get("breakfast_included")),
        "meal_name": offer.get("meal_name"),
        "free_cancellation": bool(offer.get("free_cancellation")),
        "checkout_url": offer.get("checkout_url") or hotel.get("checkout_url"),
        "checkout_ref": hotel.get("checkout_ref") or {},
    }


def _same_hotel_name(left: str | None, right: str | None) -> bool:
    return bool(left and right and left.strip().lower() == right.strip().lower())


def extra_night_compare(
    hotel: dict[str, Any] | None,
    hotels_from_departure: list[dict[str, Any]],
    date_from: str,
    date_to: str,
    check_in: str,
    check_out: str,
) -> dict[str, Any] | None:
    if not hotel or not hotel.get("name"):
        return None
    if check_in == date_from and check_out == date_to:
        return None
    match = next((item for item in hotels_from_departure if _same_hotel_name(item.get("name"), hotel.get("name"))), None)
    if not match:
        return {
            "available": False,
            "hotel_name": hotel.get("name"),
            "text": "Отель начинается с даты приезда. Тот же отель на даты от дня выезда в живой выдаче не нашёлся, поэтому разницу в цене не показываю.",
        }
    offer = match.get("best_offer") or {}
    from_departure = _money(offer.get("price"))
    from_arrival = float(hotel.get("price") or 0)
    same_room = (offer.get("room_name") or "") == (hotel.get("room_name") or "")
    delta = round(from_departure - from_arrival)
    name = hotel.get("name") or "отель"
    if not same_room:
        text = (
            f"Отель «{name}» начинается {check_in}: с дня приезда {int(from_arrival)} ₽, номер «{hotel.get('room_name') or 'без названия'}». "
            f"На даты выезда {date_from}–{date_to} Туту показывает другой номер этого отеля за {int(from_departure)} ₽. "
            "Сумму «не платите» не называю: это не одна и та же ночь."
        )
    elif delta > 0:
        text = (
            f"Тот же номер с даты выезда {date_from}–{date_to} стоит {int(from_departure)} ₽. "
            f"С дня приезда — {int(from_arrival)} ₽. Ночь в дороге, которую отелю не платите: {delta} ₽."
        )
    elif delta < 0:
        text = (
            f"Тот же номер на даты от выезда сейчас {int(from_departure)} ₽, с дня приезда — {int(from_arrival)} ₽."
        )
    else:
        text = f"Тот же номер на даты от выезда и с дня приезда сейчас стоит одинаково: {int(from_arrival)} ₽."
    return {
        "available": True,
        "same_room": same_room,
        "hotel_name": hotel.get("name"),
        "from_departure_price": from_departure,
        "from_arrival_price": from_arrival,
        "delta": delta,
        "text": text,
    }


def agent_checks(option: dict[str, Any], brief: dict[str, Any], weather: dict[str, Any]) -> list[dict[str, str]]:
    checks = []
    outbound = option["outbound"]
    inbound = option["inbound"]
    hotel = option["hotel"]
    for note in option.get("stay_notes") or []:
        level = "warn" if any(word in note.lower() for word in ["ноч", "поздн", "теря", "14:00", "багаж"]) else "ok"
        checks.append({"level": level, "text": note})
    extra = option.get("extra_night") or {}
    if extra.get("text"):
        checks.append({"level": "warn" if extra.get("available") and (extra.get("delta") or 0) > 0 else "ok", "text": extra["text"]})
    if option.get("nights") == 0:
        checks.append({"level": "ok", "text": "Приезд и обратный путь в один день, ночевать не нужно."})
    elif hotel and hotel.get("breakfast"):
        checks.append({"level": "ok", "text": "Завтрак входит в цену номера."})
    if hotel and hotel.get("free_cancellation"):
        checks.append({"level": "ok", "text": "У отеля бесплатная отмена: план можно пересобрать без штрафа. Срок отмены смотрите на Туту."})
    elif hotel:
        checks.append({"level": "warn", "text": "Бесплатная отмена у этого тарифа не указана. Условия возврата проверяйте на Туту."})
    if rain_risk(weather):
        checks.append({"level": "warn", "text": "По прогнозу/климату есть осадки. День лучше держать с запасным крытым планом."})
    total = option["total"]
    budget = brief.get("budget_rub")
    if budget:
        rest = budget - total
        if rest < 0:
            checks.append({"level": "bad", "text": f"Дорога и отель уже выше бюджета на {abs(int(rest))} ₽."})
        elif rest < option["food_buffer"]:
            checks.append({"level": "warn", "text": f"После дороги и отеля останется {int(rest)} ₽ — на еду и город впритык."})
        else:
            checks.append({"level": "ok", "text": f"После дороги и отеля останется {int(rest)} ₽, буфер на еду закрыт."})
    arrives, leaves = _dt((outbound or {}).get("arrival_at")), _dt((inbound or {}).get("departure_at"))
    if arrives and leaves and arrives.replace(tzinfo=None) >= leaves.replace(tzinfo=None):
        checks.insert(0, {"level": "bad", "text": "Приезд позже обратного выезда: обратный билет нужно менять."})
    if outbound and inbound:
        checks.append(
            {
                "level": "ok",
                "text": f"Туда {outbound['transport']}, обратно {inbound['transport']}. Цены Туту на всю компанию, без скрытого умножения.",
            }
        )
    checks.append({"level": "ok", "text": "Оплата только на стороне Туту. Паспортные данные в прототип не вводятся."})
    return checks


def _reprice(option: dict[str, Any], brief: dict[str, Any]) -> None:
    hotel = option.get("hotel") or {}
    outbound = option.get("outbound") or {}
    inbound = option.get("inbound") or {}
    nights = 1 if option.get("nights") is None else int(option.get("nights") or 0)
    option["food_buffer"] = FOOD_PER_PERSON_DAY * int(brief["adults"]) * max(nights, 1)
    option["total"] = round((outbound.get("price_party") or 0) + (inbound.get("price_party") or 0) + (hotel.get("price") or 0))
    option["budget_left"] = None if not brief.get("budget_rub") else round(brief["budget_rub"] - option["total"])


def build_option(
    key: str,
    title: str,
    outbound: dict[str, Any],
    inbound: dict[str, Any],
    hotels: list[dict[str, Any]],
    brief: dict[str, Any],
    weather: dict[str, Any],
    hotels_from_departure: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    if not outbound or not inbound:
        return None
    check_in, check_out, notes = stay_from_legs(outbound, inbound, brief["date_from"], brief["date_to"])
    nights = _nights(check_in, check_out)
    hotel = None if nights == 0 else pick_hotel(hotels, "cheap" if key == "cheap" else "calm")
    slim_out = slim_leg(outbound)
    slim_in = slim_leg(inbound)
    slim_h = slim_hotel(hotel) if hotel else None
    option = {
        "id": key,
        "title": title,
        "outbound": slim_out,
        "inbound": slim_in,
        "hotel": slim_h,
        "check_in": check_in,
        "check_out": check_out,
        "nights": nights,
        "stay_notes": notes,
        "original_arrival_at": slim_out["arrival_at"] if slim_out else None,
        "original_check_in": check_in,
        "original_check_out": check_out,
        "original_hotel": slim_h,
    }
    option["extra_night"] = extra_night_compare(
        slim_h,
        hotels_from_departure or [],
        brief["date_from"],
        brief["date_to"],
        check_in,
        check_out,
    )
    _reprice(option, brief)
    option["checks"] = agent_checks(option, brief, weather)
    return option


def _leg_pick(variants: list[dict[str, Any]], key: str, side: str) -> dict[str, Any] | None:
    pool = [v for v in variants if _variant_ok(v)]
    if not pool:
        return None
    rules = {
        "fast": "самая короткая дорога",
        "cheap": "самая низкая цена",
        "calm": "приезд днём, без долгой дороги" if side == "outbound" else "выезд ближе к вечеру, меньше времени в пути",
    }
    return {"considered": len(pool), "cheapest": round(min(map(_party_price, pool))), "rule": rules[key]}


def _hotel_pick(hotels: list[dict[str, Any]], key: str) -> dict[str, Any] | None:
    prices = [p for p in (_money((h.get("best_offer") or {}).get("price")) for h in hotels) if p > 0]
    if not prices:
        return None
    rule = (
        "низкая цена с поправкой на оценку"
        if key == "cheap"
        else "сначала оценка и завтрак, цена тоже учитывается"
    )
    return {"considered": len(hotels), "cheapest": round(min(prices)), "rule": rule}


def _same_offer(variant: dict[str, Any], original: dict[str, Any] | None) -> bool:
    if not original:
        return False
    slim = slim_leg(variant) or {}
    if original.get("offer_id") and slim.get("offer_id") and slim.get("offer_id") == original.get("offer_id"):
        return True
    return (
        slim.get("transport") == original.get("transport")
        and slim.get("departure_at") == original.get("departure_at")
    )


def assemble(brief: dict[str, Any], exclude: dict[str, Any] | None = None) -> dict[str, Any]:
    origin = brief["origin"]
    dest = brief["destination"]
    date_from = brief["date_from"]
    date_to = brief["date_to"]
    adults = int(brief["adults"])

    with ThreadPoolExecutor(max_workers=4) as pool:
        fut_out = pool.submit(search_multitransport, origin, dest, date_from, adults)
        fut_in = pool.submit(search_multitransport, dest, origin, date_to, adults)
        fut_hotels = pool.submit(search_hotels, dest, date_from, date_to, adults)
        outbound_raw = fut_out.result()
        inbound_raw = fut_in.result()
        hotels_guess = fut_hotels.result()

    outbound_vars = outbound_raw.get("variants") or []
    inbound_vars = inbound_raw.get("variants") or []
    if exclude:
        outbound_vars = [item for item in outbound_vars if not _same_offer(item, exclude.get("outbound"))]
        inbound_vars = [item for item in inbound_vars if not _same_offer(item, exclude.get("inbound"))]

    # Пересчёт отеля по фактическому прибытию спокойного варианта — ядро продукта.
    calm_out = choose_outbound(outbound_vars, "calm")
    calm_in = choose_inbound(inbound_vars, "calm")
    stay_in, stay_out = date_from, date_to
    if calm_out and calm_in:
        stay_in, stay_out, _ = stay_from_legs(calm_out, calm_in, date_from, date_to)
        if not stay_in or not stay_out:
            stay_in, stay_out = date_from, date_to

    hotel_cache: dict[tuple[str, str], list[dict[str, Any]]] = {
        (date_from, date_to): hotels_guess.get("hotels") or []
    }

    def hotels_for(check_in: str | None, check_out: str | None) -> list[dict[str, Any]]:
        if not check_in or not check_out:
            return []
        key = (check_in, check_out)
        if key not in hotel_cache:
            hotel_cache[key] = search_hotels(dest, check_in, check_out, adults).get("hotels") or []
        return hotel_cache[key]

    try:
        weather = weather_for_stay(dest, stay_in, stay_out)
    except Exception as exc:  # noqa: BLE001
        weather = {"ok": False, "source": "Open-Meteo", "days": [], "note": f"Погоду сейчас не получили: {exc}"}

    options = []
    mapping = [
        ("calm", "Спокойно", choose_outbound(outbound_vars, "calm"), choose_inbound(inbound_vars, "calm")),
        ("fast", "Быстро", choose_outbound(outbound_vars, "fast"), choose_inbound(inbound_vars, "fast")),
        ("cheap", "Эконом", choose_outbound(outbound_vars, "cheap"), choose_inbound(inbound_vars, "cheap")),
    ]
    seen = set()
    hotel_counts: list[int] = []
    departure_hotels = hotels_for(date_from, date_to)
    for key, title, out, inn in mapping:
        hotels: list[dict[str, Any]] = []
        if out and inn:
            cin, cout, _ = stay_from_legs(out, inn, date_from, date_to)
            hotels = hotels_for(cin, cout)
            hotel_counts.append(len(hotels))
        option = build_option(key, title, out, inn, hotels, brief, weather, departure_hotels)
        if not option:
            continue
        option["pick"] = {
            "outbound": _leg_pick(outbound_vars, key, "outbound"),
            "inbound": _leg_pick(inbound_vars, key, "inbound"),
            "hotel": _hotel_pick(hotels, key),
        }
        option["original_hotel_pick"] = option["pick"]["hotel"]
        stamp = (
            option["outbound"]["departure_at"],
            option["inbound"]["departure_at"],
            (option["hotel"] or {}).get("name"),
        )
        if stamp in seen:
            continue
        seen.add(stamp)
        option["crash"] = crash_test(option, brief)
        options.append(option)

    return {
        "brief": brief,
        "options": options,
        "weather": weather,
        "sources": {
            "transport": "Туту MCP search_multitransport",
            "hotels": "Туту MCP search_hotels",
            "weather": weather.get("source"),
            "parser": brief.get("parser"),
        },
        "inventory": {
            "outbound_offers": len(outbound_vars),
            "inbound_offers": len(inbound_vars),
            "hotels": max(hotel_counts) if hotel_counts else 0,
        },
        "honesty": {
            "live": ["разбор запроса", "поиск Туту", "погода", "расчёт ночей и стыковок", "сохранение поездки", "события"],
            "stub": ["трансфер аэропорт–отель", "экскурсии", "визы", "совместная оплата компанией"],
        },
    }


def attach_checkout(option: dict[str, Any]) -> dict[str, Any]:
    links = {}
    if option.get("outbound"):
        links["outbound"] = checkout_link(option["outbound"].get("checkout_ref") or {}) or option["outbound"].get(
            "search_results_url"
        )
    if option.get("inbound"):
        links["inbound"] = checkout_link(option["inbound"].get("checkout_ref") or {}) or option["inbound"].get(
            "search_results_url"
        )
    if option.get("hotel"):
        links["hotel"] = option["hotel"].get("checkout_url")
    option["checkout"] = links
    return option


def _hours_text(hours: float) -> str:
    minutes = round(hours * 60)
    if minutes <= 0:
        return "0 ч"
    whole, rest = divmod(minutes, 60)
    return " ".join(part for part in (f"{whole} ч" if whole else "", f"{rest} мин" if rest else "") if part)


def rescue(payload: dict[str, Any], option_id: str, kind: str, hours: float = 4) -> dict[str, Any]:
    brief = payload["brief"]
    options = payload.get("options") or []
    current = next((o for o in options if o["id"] == option_id), options[0] if options else None)
    if not current:
        raise RuntimeError("Нет собранной поездки")

    if kind == "cancel":
        rebuilt = assemble(
            brief,
            exclude={"outbound": current.get("outbound"), "inbound": current.get("inbound")},
        )
        if not rebuilt.get("options"):
            kept = json_clone(payload)
            kept["rescue"] = {
                "kind": kind,
                "text": "Замену в живом поиске не нашёл. Текущая поездка оставлена без изменений.",
            }
            return kept
        rebuilt["rescue"] = {
            "kind": kind,
            "text": "Исходный рейс или поезд исключён из выдачи. Подобрал замену из живого поиска Туту.",
        }
        return attach_crash(rebuilt)

    delayed = json_clone(current)
    original_arrival = delayed.get("original_arrival_at") or delayed["outbound"]["arrival_at"]
    delayed["original_arrival_at"] = original_arrival
    delayed.setdefault("original_check_in", delayed.get("check_in"))
    delayed.setdefault("original_check_out", delayed.get("check_out"))
    delayed.setdefault("original_hotel", delayed.get("hotel"))
    arr = _dt(original_arrival)
    stay_changed = False
    hotel_changed = False
    if arr:
        new_arr = arr + timedelta(hours=hours)
        delayed["outbound"]["arrival_at"] = new_arr.isoformat()
        check_in, check_out, notes = stay_from_legs(
            delayed["outbound"], delayed["inbound"], brief["date_from"], brief["date_to"]
        )
        stay_changed = check_in != delayed.get("original_check_in") or check_out != delayed.get("original_check_out")
        nights = _nights(check_in, check_out)
        if not stay_changed:
            # Вернулись к исходным датам: возвращаем исходный отель и его цену.
            delayed["hotel"] = delayed.get("original_hotel")
            delayed.setdefault("pick", {})["hotel"] = delayed.get("original_hotel_pick")
            if "original_extra_night" in delayed:
                delayed["extra_night"] = delayed["original_extra_night"]
        else:
            delayed.setdefault("original_extra_night", delayed.get("extra_night"))
        delayed["delay_hours"] = hours
        delayed["check_in"] = check_in
        delayed["check_out"] = check_out
        delayed["stay_notes"] = notes
        delayed["nights"] = nights
        if stay_changed and nights == 0:
            delayed["hotel"] = None
            delayed["extra_night"] = None
            delayed["checkout"] = {}
            hotel_changed = True
        elif stay_changed:
            hotels = search_hotels(brief["destination"], check_in, check_out, int(brief["adults"])).get("hotels") or []
            prefer = "cheap" if delayed.get("id") == "cheap" else "calm"
            hotel = slim_hotel(pick_hotel(hotels, prefer))
            if hotel:
                delayed["hotel"] = hotel
                delayed.setdefault("pick", {})["hotel"] = _hotel_pick(hotels, delayed.get("id") or "calm")
                hotel_changed = True
                delayed["checkout"] = {}
            departure_hotels = search_hotels(
                brief["destination"], brief["date_from"], brief["date_to"], int(brief["adults"])
            ).get("hotels") or []
            delayed["extra_night"] = extra_night_compare(
                delayed.get("hotel"),
                departure_hotels,
                brief["date_from"],
                brief["date_to"],
                check_in,
                check_out,
            )
        _reprice(delayed, brief)
        delayed["checks"] = agent_checks(delayed, brief, payload.get("weather") or {})
        if not hours:
            pass
        elif stay_changed and nights == 0:
            delayed["checks"].insert(
                0,
                {"level": "warn", "text": "Приезд и обратный путь в один день. Ночевать уже не нужно, отель из поездки убран."},
            )
        elif stay_changed and hotel_changed:
            delayed["checks"].insert(
                0,
                {"level": "warn", "text": "Даты отеля изменились, цена и ссылка взяты из нового поиска. Если прежний отель уже куплен, сначала проверьте условия отмены."},
            )
        elif stay_changed:
            delayed["checks"].insert(
                0,
                {"level": "warn", "text": "Даты отеля изменились, но новый вариант не нашёлся. Показан прежний отель, его цена относится к старым датам."},
            )
        else:
            delayed["checks"].insert(
                0,
                {
                    "level": "warn",
                    "text": "Даты и цена отеля не изменились. Предупредите отель о новом времени приезда: Стыковка ему не пишет.",
                },
            )
        delayed.pop("agent_note", None)
        previous_price = ((current.get("crash") or {}).get("broken_price"))
        delayed["crash"] = crash_test(delayed, brief)
        if previous_price and delayed["crash"] and delayed["crash"].get("broken_check_in") == (current.get("crash") or {}).get("broken_check_in"):
            delayed["crash"]["broken_price"] = previous_price
    payload = json_clone(payload)
    payload["options"] = [delayed if o["id"] == option_id else o for o in options]
    if not hours:
        payload.pop("rescue", None)
        return payload
    late = f"Приезд позже на {_hours_text(hours)}."
    if stay_changed and delayed.get("nights") == 0:
        text = f"{late} Ночевать уже не нужно: обратный путь в тот же день, отель из поездки убран."
    elif stay_changed and hotel_changed:
        text = f"{late} Отель перенесён на {delayed['check_in']} и пересчитан."
    elif stay_changed:
        text = f"{late} Даты отеля изменились, но замена не нашлась."
    else:
        text = f"{late} Отель и цена остаются прежними."
    payload["rescue"] = {"kind": kind, "text": text}
    return payload


def build_twin(payload: dict[str, Any]) -> dict[str, Any]:
    options = payload.get("options") or []
    current = options[0] if options else None
    if not current:
        return {"options": [], "text": "Запасной план собрать не из чего."}
    twin = assemble(
        payload["brief"],
        exclude={"outbound": current.get("outbound"), "inbound": current.get("inbound")},
    )
    if not twin.get("options"):
        return {"options": [], "text": "Другой живой вариант на эти даты не нашёлся."}
    twin["text"] = "Запасной план собран из живого поиска Туту без исходных рейсов основного варианта."
    return twin


def price_broken_stay(payload: dict[str, Any], option_id: str) -> dict[str, Any]:
    brief = payload["brief"]
    option = next((item for item in payload.get("options") or [] if item["id"] == option_id), None)
    crash = (option or {}).get("crash") or {}
    if crash.get("no_stay"):
        return {
            "available": False,
            "no_stay": True,
            "text": "При таком опоздании ночевать уже не нужно: обратный путь в тот же день. Новый отель не предлагаю.",
        }
    if not option or not crash.get("broken_check_in") or not crash.get("broken_check_out"):
        return {"available": False, "text": "Даты отеля в пределах проверки не меняются."}
    hotels = search_hotels(
        brief["destination"],
        crash["broken_check_in"],
        crash["broken_check_out"],
        int(brief["adults"]),
    ).get("hotels") or []
    prefer = "cheap" if option.get("id") == "cheap" else "calm"
    hotel = slim_hotel(pick_hotel(hotels, prefer))
    if not hotel:
        return {"available": False, "text": "На новые даты отель в живой выдаче не нашёлся, цену не называю."}
    current = float((option.get("hotel") or {}).get("price") or 0)
    return {
        "available": True,
        "hotel_name": hotel.get("name"),
        "price": hotel.get("price"),
        "delta": round(float(hotel.get("price") or 0) - current),
        "text": (
            f"На даты с {crash['broken_check_in']} живой поиск даёт «{hotel['name']}» за {int(hotel['price'])} ₽."
        ),
    }


def _public_hotel(hotel: dict[str, Any], current_name: str | None = None) -> dict[str, Any]:
    return {
        "name": hotel.get("name"),
        "stars": hotel.get("stars"),
        "rating": hotel.get("rating"),
        "address": hotel.get("address"),
        "price": hotel.get("price"),
        "room_name": hotel.get("room_name"),
        "breakfast": bool(hotel.get("breakfast")),
        "free_cancellation": bool(hotel.get("free_cancellation")),
        "current": _same_hotel_name(hotel.get("name"), current_name),
    }


def list_stay_hotels(payload: dict[str, Any], option: dict[str, Any]) -> dict[str, Any]:
    brief = payload.get("brief") or {}
    check_in, check_out = option.get("check_in"), option.get("check_out")
    cached = option.get("hotel_choices") or {}
    if cached.get("check_in") == check_in and cached.get("check_out") == check_out and cached.get("hotels"):
        hotels = cached["hotels"]
    else:
        raw = search_hotels(brief["destination"], check_in, check_out, int(brief["adults"])).get("hotels") or []
        hotels = [slim_hotel(item) for item in raw if slim_hotel(item) and slim_hotel(item).get("name")]
        option["hotel_choices"] = {"check_in": check_in, "check_out": check_out, "hotels": hotels}
    current = (option.get("hotel") or {}).get("name")
    public = [_public_hotel(item, current) for item in hotels if item.get("price")]
    public.sort(key=lambda item: (not item["current"], -(float(item.get("rating") or 0)), float(item.get("price") or 0)))
    return {
        "check_in": check_in,
        "check_out": check_out,
        "current": current,
        "hotels": public,
        "text": (
            f"На {check_in}–{check_out} живой поиск Туту вернул {len(public)} отелей."
            if public
            else "На эти даты живой поиск Туту не вернул отели."
        ),
    }


def choose_hotel(payload: dict[str, Any], option_id: str, hotel_name: str) -> dict[str, Any]:
    brief = payload.get("brief") or {}
    option = next((item for item in payload.get("options") or [] if item.get("id") == option_id), None)
    if not option:
        raise ValueError("Вариант не найден")
    listing = list_stay_hotels(payload, option)
    raw = (option.get("hotel_choices") or {}).get("hotels") or []
    chosen = next((item for item in raw if _same_hotel_name(item.get("name"), hotel_name)), None)
    if not chosen:
        raise ValueError("Этого отеля нет в живой выдаче на даты поездки")
    option["hotel"] = chosen
    option.pop("agent_note", None)
    option.pop("links", None)
    departure = search_hotels(
        brief["destination"], brief["date_from"], brief["date_to"], int(brief["adults"])
    ).get("hotels") or []
    option["extra_night"] = extra_night_compare(
        chosen, departure, brief["date_from"], brief["date_to"], option["check_in"], option["check_out"]
    )
    _reprice(option, brief)
    option["checks"] = agent_checks(option, brief, payload.get("weather") or {})
    option["crash"] = crash_test(option, brief)
    option.setdefault("pick", {})["hotel"] = {
        "considered": len(listing.get("hotels") or []),
        "cheapest": min((item["price"] for item in listing.get("hotels") or []), default=chosen.get("price")),
        "rule": "отель выбран после обсуждения, из живой выдачи Туту",
    }
    attach_checkout(option)
    payload["hotel_choice"] = {
        "option_id": option_id,
        "name": chosen.get("name"),
        "price": chosen.get("price"),
        "text": f"В поездку поставлен «{chosen['name']}» за {int(chosen.get('price') or 0)} ₽. Это живая цена Туту, бронь не создавалась.",
    }
    return payload


def _leg_id(leg: dict[str, Any] | None) -> str:
    if not leg:
        return ""
    if leg.get("offer_id"):
        return str(leg["offer_id"])
    return "|".join(
        [
            str(leg.get("transport") or ""),
            str(leg.get("departure_at") or ""),
            str(leg.get("train_number") or leg.get("flight_number") or ""),
            str(int(leg.get("price_party") or 0)),
        ]
    )


def _same_leg(left: dict[str, Any] | None, right: dict[str, Any] | None) -> bool:
    if not left or not right:
        return False
    if left.get("offer_id") and right.get("offer_id") and left.get("offer_id") == right.get("offer_id"):
        return True
    return _leg_id(left) == _leg_id(right)


def _leg_title(leg: dict[str, Any]) -> str:
    vehicle = {"avia": "Самолёт", "railway": "Поезд", "rail": "Поезд", "bus": "Автобус", "etrain": "Электричка"}.get(
        leg.get("transport") or "", "Дорога"
    )
    number = leg.get("train_number") or leg.get("flight_number") or ""
    carrier = ", ".join(leg.get("carriers") or [])
    return " ".join(part for part in (vehicle, str(number), carrier) if part)


def _public_leg(leg: dict[str, Any], current: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "id": _leg_id(leg),
        "transport": leg.get("transport"),
        "title": _leg_title(leg),
        "departure_at": leg.get("departure_at"),
        "arrival_at": leg.get("arrival_at"),
        "duration_min": leg.get("duration_min"),
        "price": leg.get("price_party"),
        "service_class": leg.get("service_class"),
        "current": _same_leg(leg, current),
    }


def list_legs(payload: dict[str, Any], option: dict[str, Any], exclude: dict[str, Any] | None = None) -> dict[str, Any]:
    brief = payload.get("brief") or {}
    adults = int(brief["adults"])
    cache = payload.setdefault("leg_choices", {})

    def load(side: str, origin: str, dest: str, date: str) -> list[dict[str, Any]]:
        cached = cache.get(side) or {}
        if cached.get("date") == date and cached.get("legs"):
            legs = cached["legs"]
        else:
            raw = search_multitransport(origin, dest, date, adults).get("variants") or []
            legs = [slim_leg(item) for item in raw if slim_leg(item) and _variant_ok(item)]
            cache[side] = {"date": date, "legs": legs}
        if exclude and exclude.get(side):
            legs = [item for item in legs if not _same_leg(item, exclude.get(side))]
        return legs

    outbound = load("outbound", brief["origin"], brief["destination"], brief["date_from"])
    inbound = load("inbound", brief["destination"], brief["origin"], brief["date_to"])
    current_out, current_in = option.get("outbound"), option.get("inbound")
    public_out = [_public_leg(item, current_out) for item in outbound]
    public_in = [_public_leg(item, current_in) for item in inbound]
    public_out.sort(key=lambda item: (not item["current"], item.get("departure_at") or ""))
    public_in.sort(key=lambda item: (not item["current"], item.get("departure_at") or ""))
    return {
        "outbound": public_out[:12],
        "inbound": public_in[:12],
        "text": (
            f"Живой поиск Туту: туда {len(public_out)} вариантов, обратно {len(public_in)}. "
            "Цены на всю компанию. Можно поставить другой поезд или самолёт, бронь не создаётся."
        ),
    }


def choose_leg(
    payload: dict[str, Any],
    option_id: str,
    side: str,
    leg_id: str,
    exclude: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if side not in {"outbound", "inbound"}:
        raise ValueError("Можно сменить только дорогу туда или обратно")
    brief = payload.get("brief") or {}
    option = next((item for item in payload.get("options") or [] if item.get("id") == option_id), None)
    if not option:
        raise ValueError("Вариант не найден")
    listing = list_legs(payload, option, exclude)
    raw = ((payload.get("leg_choices") or {}).get(side) or {}).get("legs") or []
    if exclude and exclude.get(side):
        raw = [item for item in raw if not _same_leg(item, exclude.get(side))]
    chosen = next((item for item in raw if _leg_id(item) == str(leg_id)), None)
    if not chosen:
        raise ValueError("Этого рейса нет в живой выдаче Туту")
    option[side] = chosen
    option.pop("agent_note", None)
    option.pop("links", None)
    option.pop("hotel_choices", None)
    if side == "outbound":
        option.pop("delay_hours", None)
        option["original_arrival_at"] = chosen.get("arrival_at")
    check_in, check_out, notes = stay_from_legs(
        option["outbound"], option["inbound"], brief["date_from"], brief["date_to"]
    )
    option["check_in"] = check_in
    option["check_out"] = check_out
    option["nights"] = _nights(check_in, check_out)
    option["stay_notes"] = notes
    hotel_note = ""
    if option["nights"] == 0:
        option["hotel"] = None
        hotel_note = " После смены дороги ночевать уже не нужно."
    else:
        raw_hotels = search_hotels(brief["destination"], check_in, check_out, int(brief["adults"])).get("hotels") or []
        slimmed = [slim_hotel(item) for item in raw_hotels if slim_hotel(item)]
        current_name = (option.get("hotel") or {}).get("name")
        kept = next((item for item in slimmed if _same_hotel_name(item.get("name"), current_name)), None)
        prefer = "cheap" if option.get("id") == "cheap" else "calm"
        option["hotel"] = kept or slim_hotel(pick_hotel(raw_hotels, prefer))
        option["hotel_choices"] = {"check_in": check_in, "check_out": check_out, "hotels": slimmed}
        if kept:
            hotel_note = f" Отель «{kept['name']}» оставлен на новые даты, {int(kept.get('price') or 0)} ₽."
        elif option.get("hotel"):
            hotel_note = f" Даты отеля пересчитаны, поставлен «{option['hotel']['name']}»."
        else:
            hotel_note = " На новые даты отель в живой выдаче не нашёлся."
    departure = search_hotels(
        brief["destination"], brief["date_from"], brief["date_to"], int(brief["adults"])
    ).get("hotels") or []
    option["extra_night"] = extra_night_compare(
        option.get("hotel"), departure, brief["date_from"], brief["date_to"], option.get("check_in"), option.get("check_out")
    )
    _reprice(option, brief)
    try:
        weather = payload.get("weather") or {}
    except Exception:  # noqa: BLE001
        weather = {}
    option["checks"] = agent_checks(option, brief, weather)
    option["crash"] = crash_test(option, brief)
    option.setdefault("pick", {})[side] = {
        "considered": len(listing.get(side) or []),
        "cheapest": min((item["price"] for item in listing.get(side) or [] if item.get("price")), default=chosen.get("price_party")),
        "rule": "рейс выбран вручную из живой выдачи Туту",
    }
    attach_checkout(option)
    title = _leg_title(chosen)
    payload["leg_choice"] = {
        "option_id": option_id,
        "side": side,
        "id": _leg_id(chosen),
        "text": (
            f"В поездку поставлен {title} за {int(chosen.get('price_party') or 0)} ₽. "
            f"Это живая цена Туту, бронь не создавалась.{hotel_note}"
        ),
    }
    return payload


def json_clone(value: Any) -> Any:
    import json

    return json.loads(json.dumps(value, ensure_ascii=False))
