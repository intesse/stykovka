"""Клиент Туту MCP: только поиск и ссылка на оплату. Паспорта и заказы не трогаем."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any

TUTU_URL = "https://mcp.tutu.ru/mcp"
_initialized = False


def _rpc(method: str, params: dict[str, Any] | None = None, timeout: int = 50) -> Any:
    payload: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        payload["params"] = params
    req = urllib.request.Request(
        TUTU_URL,
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": "stykovka-hackathon/0.1",
        },
        method="POST",
    )
    last_error: Exception | None = None
    raw = ""
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
            last_error = None
            break
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code not in {502, 503, 504} or attempt == 2:
                raise
            time.sleep(0.8 * (attempt + 1))
    if last_error:
        raise last_error
    if raw.lstrip().startswith("event:") or raw.lstrip().startswith("data:"):
        chunks = []
        for line in raw.splitlines():
            if line.startswith("data:"):
                chunks.append(line[5:].strip())
        raw = "\n".join(chunks) or raw
    data = json.loads(raw)
    if "error" in data:
        raise RuntimeError(f"Tutu MCP error: {data['error']}")
    return data.get("result")


def ensure_init() -> None:
    global _initialized
    if _initialized:
        return
    _rpc(
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "stykovka", "version": "0.1"},
        },
    )
    _initialized = True


def call_tool(name: str, arguments: dict[str, Any] | None = None) -> Any:
    ensure_init()
    result = _rpc("tools/call", {"name": name, "arguments": arguments or {}})
    if not isinstance(result, dict):
        return result
    texts = [
        c.get("text", "")
        for c in (result.get("content") or [])
        if isinstance(c, dict) and c.get("type") == "text"
    ]
    raw = "\n".join(texts).strip()
    if not raw:
        return result
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"raw": raw}


def search_multitransport(origin: str, destination: str, date: str, adults: int) -> dict[str, Any]:
    args = {
        "origin": origin,
        "destination": destination,
        "departure_date": date,
        "adults": adults,
    }
    data = call_tool("search_multitransport", args)
    if not isinstance(data, dict) or not (data.get("variants") or []):
        data = call_tool("search_multitransport", args)
    return data if isinstance(data, dict) else {"variants": [], "meta": {}, "raw": data}


def search_hotels(city: str, check_in: str, check_out: str, adults: int) -> dict[str, Any]:
    data = call_tool(
        "search_hotels",
        {
            "city_name": city,
            "check_in": check_in,
            "check_out": check_out,
            "adults": adults,
        },
    )
    return data if isinstance(data, dict) else {"hotels": [], "meta": {}, "raw": data}


def checkout_link(checkout_ref: dict[str, Any]) -> str | None:
    if not checkout_ref:
        return None
    try:
        data = call_tool("create_checkout_link", checkout_ref)
    except Exception:
        return checkout_ref.get("fallback_url") or checkout_ref.get("search_results_url")
    if isinstance(data, dict):
        return data.get("checkout_url") or data.get("url")
    return None
