"""
CapMonster Cloud — распознавание Cloudflare Turnstile (токен для вставки в форму на сайте крана).

Документация: https://docs.capmonster.cloud/docs/captchas/turnstile-task/
API: https://api.capmonster.cloud/createTask , getTaskResult

Токен нужно передать странице (поле cf-turnstile-response / callback) — скрипт сохраняет его в data/*.txt
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path

from .config import settings
from .curl_client import curl_get_text, curl_post_json

log = logging.getLogger("hashi_devnet.capmonster")

CAPMONSTER_API = "https://api.capmonster.cloud"


def extract_turnstile_sitekey(html: str) -> str | None:
    """Ищет data-sitekey или похожие вставки Turnstile."""
    if not html:
        return None
    patterns = [
        r'data-sitekey=["\']([^"\']+)["\']',
        r'data-sitekey\s*=\s*["\']([^"\']+)["\']',
        r'sitekey["\']?\s*:\s*["\']([^"\']+)["\']',
        r"0x4[A-Za-z0-9_-]{20,}",  # типичный ключ Turnstile
    ]
    for pat in patterns:
        m = re.search(pat, html, re.I)
        if m:
            key = m.group(1) if m.lastindex else m.group(0)
            if key and len(key) > 10:
                return key.strip()
    return None


async def fetch_turnstile_sitekey(page_url: str, proxy: str | None = None) -> str | None:
    status, html = await curl_get_text(page_url, proxy=proxy, timeout=45.0)
    if status >= 400:
        log.warning("Не удалось загрузить страницу для sitekey: HTTP %s", status)
        return None
    return extract_turnstile_sitekey(html)


async def _create_turnstile_task(
    client_key: str, website_url: str, website_key: str
) -> int:
    body = {
        "clientKey": client_key,
        "task": {
            "type": "TurnstileTask",
            "websiteURL": website_url,
            "websiteKey": website_key,
        },
    }
    status, data = await curl_post_json(f"{CAPMONSTER_API}/createTask", body, timeout=60.0)
    if status >= 400:
        raise RuntimeError(f"createTask HTTP {status}: {data}")
    if not isinstance(data, dict):
        raise RuntimeError(f"createTask bad response: {data!r}")
    eid = data.get("errorId")
    if eid is not None and int(eid) != 0:
        raise RuntimeError(f"CapMonster createTask: {data}")
    tid = data.get("taskId")
    if tid is None:
        raise RuntimeError(f"createTask без taskId: {data}")
    return int(tid)


async def _get_task_result(client_key: str, task_id: int) -> dict:
    body = {"clientKey": client_key, "taskId": task_id}
    status, data = await curl_post_json(f"{CAPMONSTER_API}/getTaskResult", body, timeout=60.0)
    if status >= 400:
        raise RuntimeError(f"getTaskResult HTTP {status}: {data}")
    if not isinstance(data, dict):
        raise RuntimeError(f"getTaskResult bad response: {data!r}")
    eid = data.get("errorId")
    if eid is not None and int(eid) != 0:
        err = data.get("errorCode") or data.get("errorDescription") or data
        raise RuntimeError(f"CapMonster getTaskResult: {err}")
    return data


async def _poll_turnstile_until_ready(
    *,
    client_key: str,
    task_id: int,
    poll_interval_sec: float,
    max_wait_sec: float,
) -> str:
    elapsed = 0.0
    while elapsed < max_wait_sec:
        await asyncio.sleep(poll_interval_sec)
        elapsed += poll_interval_sec
        data = await _get_task_result(client_key, task_id)
        st = data.get("status")
        if st == "ready":
            sol = data.get("solution") or {}
            token = sol.get("token")
            if not token:
                raise RuntimeError(f"CapMonster: нет token в solution: {data}")
            return str(token)
        if st == "failed" or data.get("errorId"):
            raise RuntimeError(f"CapMonster: задача провалена: {data}")

    raise TimeoutError("CapMonster: превышено время ожидания решения Turnstile")


async def solve_turnstile_token(
    *,
    client_key: str,
    website_url: str,
    website_key: str | None,
    proxy: str | None = None,
    poll_interval_sec: float = 1.5,
    max_wait_sec: float | None = None,
    retry_attempts: int | None = None,
) -> str:
    """
    Возвращает токен Turnstile. Если website_key пуст — пробуем вытащить со страницы.

    При TimeoutError создаётся новая задача (до retry_attempts раз).
    Лимиты по умолчанию из settings: CAPMONSTER_TURNSTILE_*.
    """
    key = (website_key or "").strip()
    if not key:
        key = await fetch_turnstile_sitekey(website_url, proxy=proxy)
    if not key:
        raise ValueError(
            "Не найден Turnstile sitekey. Задайте CAPMONSTER_SIGNET_SITEKEY / CAPMONSTER_SUI_SITEKEY в .env "
            "(возьмите data-sitekey из HTML страницы крана)."
        )

    wait = float(
        max_wait_sec
        if max_wait_sec is not None
        else settings.capmonster_turnstile_max_wait_sec
    )
    attempts = int(
        retry_attempts
        if retry_attempts is not None
        else settings.capmonster_turnstile_retry_attempts
    )
    delay = float(settings.capmonster_turnstile_retry_delay_sec)

    for n in range(1, attempts + 1):
        tid = await _create_turnstile_task(client_key, website_url, key)
        log.info(
            "CapMonster: задача %s создана (попытка %s/%s), ожидание до %.0f с…",
            tid,
            n,
            attempts,
            wait,
        )
        try:
            return await _poll_turnstile_until_ready(
                client_key=client_key,
                task_id=tid,
                poll_interval_sec=poll_interval_sec,
                max_wait_sec=wait,
            )
        except TimeoutError:
            log.warning(
                "CapMonster: timeout по задаче %s (%s/%s), следующая попытка через %.0f с",
                tid,
                n,
                attempts,
                delay,
            )
            if n < attempts:
                await asyncio.sleep(delay)
            else:
                raise TimeoutError(
                    "CapMonster: превышено время ожидания Turnstile после "
                    f"{attempts} попыток (по {wait:.0f} с каждая)"
                ) from None


def save_token_for_user(path: Path, token: str, label: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token, encoding="utf-8")
    log.info("Токен Turnstile (%s) сохранён: %s", label, path)
