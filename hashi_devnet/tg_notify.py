"""Telegram notifications over curl_cffi with proxy-first and direct fallback."""

from __future__ import annotations

import html
import logging
import random
from pathlib import Path
from typing import Optional, Union

from .curl_client import curl_post_json

ChatId = Union[int, str]

log = logging.getLogger("hashi_devnet.telegram")


def escape_markdown_v2(text: str) -> str:
    specials = "\\_*[]()~`>#+-=|{}.!"
    escaped = text.replace("\\", "\\\\")
    for char in specials:
        escaped = escaped.replace(char, f"\\{char}")
    return escaped


def _normalize_proxy_url(proxy_str: str) -> str:
    cleaned = str(proxy_str or "").strip()
    if not cleaned:
        return ""
    if cleaned.startswith(("http://", "https://")):
        return cleaned
    return f"http://{cleaned}"


def _load_proxy_pool() -> list[str]:
    path = Path("data/proxies.txt")
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig") as file:
        return [line.strip() for line in file if line.strip()]


def _pick_telegram_proxy(seed: int | str) -> str | None:
    pool = _load_proxy_pool()
    if not pool:
        return None
    rng = random.Random(str(seed))
    chosen = _normalize_proxy_url(rng.choice(pool))
    return chosen or None


def _normalize_chat_id(chat_id: ChatId) -> ChatId:
    if isinstance(chat_id, int):
        return chat_id
    s = str(chat_id).strip()
    if s.lstrip("-").isdigit():
        return int(s)
    return s


def _prepare_text(text: str, parse_mode: Optional[str]) -> str:
    t = str(text or "")[:3900]
    mode = (parse_mode or "").strip().upper()
    if mode == "MARKDOWNV2":
        return escape_markdown_v2(t)
    if mode == "HTML":
        return html.escape(t)
    return t


async def send_telegram_message(
    bot_token: str,
    chat_id: ChatId,
    text: str,
    *,
    parse_mode: Optional[str] = None,
    disable_web_page_preview: bool = True,
    proxy_seed: int | str | None = None,
) -> None:
    if not bot_token or str(chat_id).strip() == "":
        return

    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload: dict = {
        "chat_id": _normalize_chat_id(chat_id),
        "text": _prepare_text(text, parse_mode),
        "disable_web_page_preview": 1 if disable_web_page_preview else 0,
    }
    if parse_mode:
        payload["parse_mode"] = parse_mode

    seed = proxy_seed if proxy_seed is not None else chat_id
    proxy_candidate = _pick_telegram_proxy(seed)
    attempts: list[str | None] = [proxy_candidate] if proxy_candidate else []
    attempts.append(None)

    last_status: int | None = None
    last_data: object | None = None
    last_exc: Exception | None = None

    for proxy in attempts:
        for impersonate in ("chrome124", "chrome120"):
            try:
                status, data = await curl_post_json(
                    url,
                    payload,
                    proxy=proxy,
                    impersonate=impersonate,
                    timeout=35.0,
                )
                if 200 <= status < 300:
                    return
                last_status = status
                last_data = data
                log.warning(
                    "Telegram HTTP %s via %s (%s): %s",
                    status,
                    "proxy" if proxy else "direct",
                    impersonate,
                    data,
                )
            except Exception as exc:
                last_exc = exc
                log.warning(
                    "Telegram send failed via %s (%s): %s",
                    "proxy" if proxy else "direct",
                    impersonate,
                    exc,
                )

    if last_exc is not None:
        log.warning("Telegram send failed after retries: %s", last_exc)
    elif last_status is not None:
        log.warning("Telegram send failed after retries: HTTP %s %s", last_status, last_data)

