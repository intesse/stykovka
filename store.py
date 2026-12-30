from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
DB = DATA / "stykovka.db"

ALLOWED_EVENTS = {
    "session_started",
    "query_submitted",
    "brief_parsed",
    "trip_assembled",
    "option_selected",
    "rescue_requested",
    "checkout_clicked",
    "dashboard_opened",
    "agent_asked",
    "twin_built",
}

SAFE_PROP_KEYS = {
    "destination",
    "date_from",
    "date_to",
    "adults",
    "budget_rub",
    "parser",
    "missing",
    "options",
    "option_id",
    "source",
    "kind",
    "target",
    "hours",
    "seconds",
    "over_budget",
    "topic",
    "action",
    "by",
    "extra_night_delta",
    "extra_night_saved",
}


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    DATA.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB, timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS trips (
                id TEXT PRIMARY KEY,
                created_at REAL,
                query TEXT,
                brief TEXT,
                payload TEXT
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts REAL,
                session_id TEXT,
                trip_id TEXT,
                name TEXT,
                props TEXT
            )"""
        )
        conn.commit()
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def save_trip(query: str, brief: dict[str, Any], payload: dict[str, Any]) -> str:
    trip_id = uuid.uuid4().hex[:10]
    with connect() as conn:
        conn.execute(
            "INSERT INTO trips(id, created_at, query, brief, payload) VALUES (?,?,?,?,?)",
            (trip_id, time.time(), query, json.dumps(brief, ensure_ascii=False), json.dumps(payload, ensure_ascii=False)),
        )
    return trip_id


def update_trip(trip_id: str, payload: dict[str, Any]) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE trips SET payload=? WHERE id=?",
            (json.dumps(payload, ensure_ascii=False), trip_id),
        )


def get_trip(trip_id: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM trips WHERE id=?", (trip_id,)).fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "query": row["query"],
        "brief": json.loads(row["brief"]),
        "payload": json.loads(row["payload"]),
    }


def session_has_event(session_id: str, name: str) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM events WHERE session_id=? AND name=? LIMIT 1",
            (session_id, name),
        ).fetchone()
    return bool(row)


def _safe_props(props: dict[str, Any] | None) -> dict[str, Any]:
    clean = {}
    for key, value in (props or {}).items():
        if key in SAFE_PROP_KEYS:
            clean[key] = value
    return clean


def log_event(session_id: str, name: str, props: dict[str, Any] | None = None, trip_id: str | None = None) -> None:
    if name not in ALLOWED_EVENTS:
        raise ValueError("Неизвестное событие")
    if name == "session_started" and session_has_event(session_id, "session_started"):
        return
    with connect() as conn:
        conn.execute(
            "INSERT INTO events(ts, session_id, trip_id, name, props) VALUES (?,?,?,?,?)",
            (time.time(), session_id, trip_id, name, json.dumps(_safe_props(props), ensure_ascii=False)),
        )


def _sessions_with(events: list[dict[str, Any]], name: str, predicate=None) -> set[str]:
    found = set()
    for event in events:
        if event["name"] != name:
            continue
        if predicate and not predicate(event):
            continue
        found.add(event["session_id"])
    return found


LINKS = {"outbound", "hotel", "inbound"}


def dashboard() -> dict[str, Any]:
    with connect() as conn:
        events = [dict(r) for r in conn.execute("SELECT * FROM events ORDER BY id").fetchall()]
        trips = conn.execute("SELECT COUNT(*) AS n FROM trips").fetchone()["n"]
    counts: dict[str, int] = {}
    opened: dict[tuple[str, str, str], set[str]] = {}
    for event in events:
        counts[event["name"]] = counts.get(event["name"], 0) + 1
        event["props"] = _safe_props(json.loads(event["props"] or "{}"))
        if event["name"] == "checkout_clicked" and event["trip_id"]:
            key = (event["session_id"], event["trip_id"], event["props"].get("option_id") or "")
            opened.setdefault(key, set()).add(event["props"].get("target") or "")
    # Полная передача: в одном пакете открыты все три ссылки.
    full = [key for key, targets in opened.items() if LINKS <= targets]
    full_trips = {key[1] for key in full}
    # Выбор пакета в воронку не входит: первый пакет открывается сам, и шаг можно законно пропустить.
    steps = [("session_started", {e["session_id"] for e in events if e["name"] != "dashboard_opened"})]
    steps += [(name, _sessions_with(events, name)) for name in ("query_submitted", "trip_assembled", "checkout_clicked")]
    steps.append(("all_links_opened", {key[0] for key in full}))
    queries = counts.get("query_submitted", 0)
    assembled = [e for e in events if e["name"] == "trip_assembled"]
    seconds = sorted(e["props"]["seconds"] for e in assembled if e["props"].get("seconds") is not None)
    budget_known = [e for e in assembled if "over_budget" in e["props"]]
    asked = [e for e in events if e["name"] == "agent_asked"]
    rescued = {e["trip_id"] for e in events if e["name"] == "rescue_requested"}
    saved = [e for e in assembled if e["props"].get("extra_night_saved")]
    saved_rubles = sum(int(e["props"].get("extra_night_delta") or 0) for e in saved)
    return {
        "trips": trips,
        "events_total": len(events),
        "counts": counts,
        "funnel": [{"step": name, "count": len(found)} for name, found in steps],
        "metrics": {
            "queries": queries,
            "assembled_trips": len(assembled),
            "saved_trips": len(saved),
            "saved_rubles": saved_rubles if assembled else None,
            "full_trips": len(full_trips),
            "north_star": round(len(full_trips) / queries, 3) if queries else None,
            "assemble_rate": round(len(assembled) / queries, 3) if queries else None,
            "median_seconds": seconds[len(seconds) // 2] if seconds else None,
            "over_budget_rate": round(sum(bool(e["props"]["over_budget"]) for e in budget_known) / len(budget_known), 3)
            if budget_known
            else None,
            "agent_questions": len(asked),
            "agent_rules_rate": round(sum(e["props"].get("by") == "rules" for e in asked) / len(asked), 3) if asked else None,
            "rescued_trips": len(rescued),
            "rescued_then_checkout": len(rescued & {key[1] for key in opened}),
        },
        "recent": events[-20:],
    }
