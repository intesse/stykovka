#!/usr/bin/env python3
"""Стыковка: локальный сервер прототипа."""

from __future__ import annotations

import json
import os
import time
import traceback
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from agent import ask, build_facts, discuss_hotel, grounded, sense_ok
from llm import explain_stitch, parse_query
from planner import assemble, attach_checkout, attach_crash, build_twin, choose_hotel, choose_leg, crash_test, list_legs, list_stay_hotels, price_broken_stay, rescue
from store import ALLOWED_EVENTS, dashboard, get_trip, log_event, save_trip, update_trip

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8777"))

MISSING_RU = {
    "destination": "город назначения",
    "date_from": "дата выезда",
    "date_to": "дата возвращения",
    "origin": "город выезда",
}


def _view(payload: dict, using_twin: bool) -> dict:
    if using_twin:
        twin = payload.get("twin") or {}
        if twin.get("options"):
            view = dict(twin)
            view.setdefault("brief", payload.get("brief"))
            view.setdefault("weather", payload.get("weather"))
            return view
    return payload


def _ensure_crash(payload: dict) -> None:
    brief = payload.get("brief") or {}
    for option in payload.get("options") or []:
        price = ((option.get("crash") or {}).get("broken_price"))
        option["crash"] = crash_test(option, brief)
        if price and not option["crash"].get("no_stay"):
            option["crash"]["broken_price"] = price
    twin = payload.get("twin") or {}
    if twin.get("options"):
        twin.setdefault("brief", brief)
        _ensure_crash(twin)


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC), **kwargs)

    def log_message(self, fmt: str, *args) -> None:
        print("[%s] %s" % (self.log_date_time_string(), fmt % args))

    def end_headers(self) -> None:  # noqa: N802
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Pragma", "no-cache")
        super().end_headers()

    def _json(self, code: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/health":
            self._json(200, {"status": "ok", "product": "stykovka"})
            return
        if path == "/api/dashboard":
            self._json(200, dashboard())
            return
        if path.startswith("/api/trip/"):
            trip = get_trip(path.rsplit("/", 1)[-1])
            if not trip:
                self._json(404, {"error": "Поездка не найдена"})
                return
            payload = dict(trip["payload"])
            payload["trip_id"] = trip["id"]
            payload["brief"] = payload.get("brief") or trip["brief"]
            _ensure_crash(payload)
            self._json(200, payload)
            return
        if path == "/dashboard":
            self.path = "/dashboard.html"
        if path == "/future":
            self.path = "/future.html"
        super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        try:
            body = self._read_json()
        except json.JSONDecodeError:
            self._json(400, {"error": "Некорректный JSON"})
            return
        session_id = body.get("session_id") or "anon"
        try:
            if path == "/api/event":
                name = body.get("name") or ""
                if name not in ALLOWED_EVENTS:
                    self._json(400, {"error": "Неизвестное событие"})
                    return
                log_event(session_id, name, body.get("props") or {}, body.get("trip_id"))
                self._json(200, {"ok": True})
                return
            if path == "/api/plan":
                query = (body.get("query") or "").strip()
                if not query:
                    self._json(400, {"error": "Напишите запрос"})
                    return
                log_event(session_id, "query_submitted", {})
                brief = parse_query(query)
                log_event(
                    session_id,
                    "brief_parsed",
                    {
                        "destination": brief.get("destination"),
                        "date_from": brief.get("date_from"),
                        "date_to": brief.get("date_to"),
                        "adults": brief.get("adults"),
                        "budget_rub": brief.get("budget_rub"),
                        "parser": brief.get("parser"),
                        "missing": brief.get("missing"),
                    },
                )
                if brief.get("missing"):
                    brief["missing_ru"] = [MISSING_RU.get(item, item) for item in brief["missing"]]
                    self._json(200, {"need_clarification": True, "brief": brief})
                    return
                started = time.monotonic()
                payload = assemble(brief)
                if not payload.get("options"):
                    self._json(200, {"error": "Туту не вернул варианты на эти даты", "brief": brief, "payload": payload})
                    return
                trip_id = save_trip(query, brief, payload)
                payload["trip_id"] = trip_id
                first = payload["options"][0]
                extra = first.get("extra_night") or {}
                delta = extra.get("delta") if extra.get("available") and extra.get("same_room") else None
                saved = isinstance(delta, (int, float)) and delta > 0
                log_event(session_id, "trip_assembled", {
                    "options": len(payload["options"]),
                    "seconds": round(time.monotonic() - started, 1),
                    "over_budget": all((o.get("budget_left") or 0) < 0 for o in payload["options"]),
                    "extra_night_delta": int(delta) if saved else None,
                    "extra_night_saved": saved,
                }, trip_id)
                self._json(200, payload)
                return
            if path == "/api/select":
                trip = get_trip(body.get("trip_id") or "")
                if not trip:
                    self._json(404, {"error": "Поездка не найдена"})
                    return
                option_id = body.get("option_id")
                view = _view(trip["payload"], bool(body.get("using_twin")))
                option = next((o for o in view.get("options") or [] if o["id"] == option_id), None)
                if not option:
                    self._json(404, {"error": "Вариант не найден"})
                    return
                option = attach_checkout(option)
                if (body.get("source") or "user") == "user":
                    log_event(session_id, "option_selected", {"option_id": option_id, "source": "user"}, trip["id"])
                self._json(200, {"option": option, "trip_id": trip["id"]})
                return
            if path == "/api/note":
                # Отдельно от ссылок: ответ модели не должен задерживать переход к билетам.
                trip = get_trip(body.get("trip_id") or "")
                option_id = body.get("option_id")
                view = _view(trip["payload"], bool(body.get("using_twin"))) if trip else None
                option = next((o for o in (view or {}).get("options") or [] if o["id"] == option_id), None) if trip else None
                if not option:
                    self._json(404, {"error": "Вариант не найден"})
                    return
                if not option.get("agent_note"):
                    note = explain_stitch(
                        view.get("brief") or trip["brief"],
                        option,
                        view.get("weather") or {},
                        view.get("rescue"),
                    )
                    facts = build_facts(view, option)
                    if note and grounded(note, facts) and sense_ok(note, facts):
                        option["agent_note"] = note
                        for item in view.get("options") or []:
                            if item.get("id") == option_id:
                                item["agent_note"] = note
                        update_trip(trip["id"], trip["payload"])
                self._json(200, {"note": option.get("agent_note")})
                return
            if path == "/api/ask":
                trip = get_trip(body.get("trip_id") or "")
                question = str(body.get("question") or "").strip()[:400]
                if not trip or not question:
                    self._json(400, {"error": "Нет поездки или вопроса"})
                    return
                result = ask(_view(trip["payload"], bool(body.get("using_twin"))), body.get("option_id") or "", question, body.get("topic"), body.get("history"))
                log_event(
                    session_id,
                    "agent_asked",
                    {"topic": result["topic"], "by": result["by"], "action": (result["action"] or {}).get("type")},
                    trip["id"],
                )
                self._json(200, result)
                return
            if path == "/api/rescue":
                trip = get_trip(body.get("trip_id") or "")
                if not trip:
                    self._json(404, {"error": "Поездка не найдена"})
                    return
                hours = max(0.0, min(24.0, float(body.get("hours", 4))))
                if body.get("kind") == "cancel" or hours:
                    log_event(session_id, "rescue_requested", {"kind": body.get("kind"), "hours": hours}, trip["id"])
                using_twin = bool(body.get("using_twin"))
                source = _view(trip["payload"], using_twin)
                payload = rescue(source, body.get("option_id") or "calm", body.get("kind") or "delay", hours)
                payload["trip_id"] = trip["id"]
                if using_twin:
                    twin_text = (trip["payload"].get("twin") or {}).get("text")
                    trip["payload"]["twin"] = {**payload, "text": twin_text or payload.get("text")}
                    update_trip(trip["id"], trip["payload"])
                else:
                    if trip["payload"].get("twin") and not payload.get("twin"):
                        payload["twin"] = trip["payload"]["twin"]
                    update_trip(trip["id"], payload)
                self._json(200, payload)
                return
            if path == "/api/twin":
                trip = get_trip(body.get("trip_id") or "")
                if not trip:
                    self._json(404, {"error": "Поездка не найдена"})
                    return
                if trip["payload"].get("twin"):
                    self._json(200, trip["payload"]["twin"])
                    return
                try:
                    twin = build_twin(trip["payload"])
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
                    twin = {"options": [], "text": "Запасной план сейчас не собрался: живой поиск Туту не ответил."}
                trip["payload"]["twin"] = twin
                update_trip(trip["id"], trip["payload"])
                log_event(session_id, "twin_built", {"options": len(twin.get("options") or [])}, trip["id"])
                self._json(200, twin)
                return
            if path == "/api/crash-price":
                trip = get_trip(body.get("trip_id") or "")
                if not trip:
                    self._json(404, {"error": "Поездка не найдена"})
                    return
                option_id = body.get("option_id") or ""
                view = _view(trip["payload"], bool(body.get("using_twin")))
                _ensure_crash(trip["payload"])
                option = next((item for item in view.get("options") or [] if item["id"] == option_id), None)
                crash = (option or {}).get("crash") or {}
                if crash.get("broken_price"):
                    self._json(200, crash["broken_price"])
                    return
                try:
                    price = price_broken_stay(view, option_id)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
                    price = {"available": False, "text": "Живой поиск Туту сейчас не ответил, цену на новые даты не называю."}
                if option is not None:
                    option.setdefault("crash", crash)["broken_price"] = price
                    update_trip(trip["id"], trip["payload"])
                self._json(200, price)
                return
            if path == "/api/hotels":
                trip = get_trip(body.get("trip_id") or "")
                if not trip:
                    self._json(404, {"error": "Поездка не найдена"})
                    return
                view = _view(trip["payload"], bool(body.get("using_twin")))
                option = next((item for item in view.get("options") or [] if item["id"] == (body.get("option_id") or "")), None)
                if not option:
                    self._json(404, {"error": "Вариант не найден"})
                    return
                try:
                    listing = list_stay_hotels(view, option)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
                    listing = {"hotels": [], "text": "Живой поиск отелей Туту сейчас не ответил."}
                update_trip(trip["id"], trip["payload"])
                self._json(200, listing)
                return
            if path == "/api/hotel-ask":
                trip = get_trip(body.get("trip_id") or "")
                question = str(body.get("question") or "").strip()[:400]
                if not trip or not question:
                    self._json(400, {"error": "Нет поездки или вопроса"})
                    return
                view = _view(trip["payload"], bool(body.get("using_twin")))
                option = next((item for item in view.get("options") or [] if item["id"] == (body.get("option_id") or "")), None)
                if not option:
                    self._json(404, {"error": "Вариант не найден"})
                    return
                try:
                    listing = list_stay_hotels(view, option)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
                    listing = {"hotels": [], "text": "Живой поиск отелей Туту сейчас не ответил."}
                result = discuss_hotel(view, option["id"], question, listing.get("hotels") or [], body.get("history"))
                result["hotels"] = listing.get("hotels") or []
                update_trip(trip["id"], trip["payload"])
                log_event(session_id, "agent_asked", {"topic": "hotel", "by": result["by"], "action": "hotel"}, trip["id"])
                self._json(200, result)
                return
            if path == "/api/hotel-choose":
                trip = get_trip(body.get("trip_id") or "")
                if not trip:
                    self._json(404, {"error": "Поездка не найдена"})
                    return
                using_twin = bool(body.get("using_twin"))
                view = _view(trip["payload"], using_twin)
                try:
                    updated = choose_hotel(view, body.get("option_id") or "", str(body.get("hotel_name") or ""))
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                    return
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
                    self._json(200, {"error": "Не удалось поставить отель: живой поиск Туту не ответил."})
                    return
                if using_twin:
                    twin_text = (trip["payload"].get("twin") or {}).get("text")
                    trip["payload"]["twin"] = {**updated, "text": twin_text or updated.get("text")}
                    update_trip(trip["id"], trip["payload"])
                    updated = trip["payload"]["twin"]
                else:
                    if trip["payload"].get("twin") and not updated.get("twin"):
                        updated["twin"] = trip["payload"]["twin"]
                    update_trip(trip["id"], updated)
                updated["trip_id"] = trip["id"]
                self._json(200, updated)
                return
            if path == "/api/legs":
                trip = get_trip(body.get("trip_id") or "")
                if not trip:
                    self._json(404, {"error": "Поездка не найдена"})
                    return
                using_twin = bool(body.get("using_twin"))
                view = _view(trip["payload"], using_twin)
                option = next((item for item in view.get("options") or [] if item["id"] == (body.get("option_id") or "")), None)
                if not option:
                    self._json(404, {"error": "Вариант не найден"})
                    return
                exclude = None
                if using_twin:
                    main = (trip["payload"].get("options") or [None])[0] or {}
                    exclude = {"outbound": main.get("outbound"), "inbound": main.get("inbound")}
                try:
                    listing = list_legs(view, option, exclude)
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
                    listing = {"outbound": [], "inbound": [], "text": "Живой поиск дороги Туту сейчас не ответил."}
                if using_twin:
                    trip["payload"]["twin"] = {**view, "text": (trip["payload"].get("twin") or {}).get("text")}
                update_trip(trip["id"], trip["payload"])
                self._json(200, listing)
                return
            if path == "/api/leg-choose":
                trip = get_trip(body.get("trip_id") or "")
                if not trip:
                    self._json(404, {"error": "Поездка не найдена"})
                    return
                using_twin = bool(body.get("using_twin"))
                view = _view(trip["payload"], using_twin)
                exclude = None
                if using_twin:
                    main = (trip["payload"].get("options") or [None])[0] or {}
                    exclude = {"outbound": main.get("outbound"), "inbound": main.get("inbound")}
                try:
                    updated = choose_leg(
                        view,
                        body.get("option_id") or "",
                        str(body.get("side") or ""),
                        str(body.get("leg_id") or ""),
                        exclude,
                    )
                except ValueError as exc:
                    self._json(400, {"error": str(exc)})
                    return
                except Exception:  # noqa: BLE001
                    traceback.print_exc()
                    self._json(200, {"error": "Не удалось поставить рейс: живой поиск Туту не ответил."})
                    return
                if using_twin:
                    twin_text = (trip["payload"].get("twin") or {}).get("text")
                    trip["payload"]["twin"] = {**updated, "text": twin_text or updated.get("text")}
                    update_trip(trip["id"], trip["payload"])
                    updated = trip["payload"]["twin"]
                else:
                    if trip["payload"].get("twin") and not updated.get("twin"):
                        updated["twin"] = trip["payload"]["twin"]
                    update_trip(trip["id"], updated)
                updated["trip_id"] = trip["id"]
                self._json(200, updated)
                return
            if path == "/api/checkout":
                log_event(
                    session_id,
                    "checkout_clicked",
                    {"target": body.get("target"), "option_id": body.get("option_id")},
                    body.get("trip_id"),
                )
                self._json(200, {"ok": True})
                return
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            self._json(500, {"error": "Не удалось выполнить запрос. Попробуйте ещё раз."})
            return
        self._json(404, {"error": "Нет такого метода"})


def main() -> None:
    STATIC.mkdir(exist_ok=True)
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Стыковка: http://{HOST}:{PORT}")
    print(f"Дашборд:  http://{HOST}:{PORT}/dashboard")
    httpd.serve_forever()


if __name__ == "__main__":
    main()
