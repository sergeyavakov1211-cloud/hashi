"""HTTP через curl_cffi с TLS/HTTP2 как у браузера (impersonate)."""

from __future__ import annotations

import json
from typing import Any

from curl_cffi.requests import AsyncSession

DEFAULT_IMPERSONATE = "chrome124"


def _normalize_proxy(proxy: str | None) -> dict[str, str] | None:
    if not proxy or not str(proxy).strip():
        return None
    p = str(proxy).strip()
    if not p.startswith(("http://", "https://")):
        p = f"http://{p}"
    return {"http": p, "https": p}


async def curl_request_json(
    method: str,
    url: str,
    *,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    proxy: str | None = None,
    impersonate: str = DEFAULT_IMPERSONATE,
    timeout: float = 120.0,
) -> tuple[int, Any]:
    """
    Возвращает (status_code, parsed_json | None).
    При не-JSON теле второй элемент — None или сырой text в исключении не бросаем — парсим мягко.
    """
    proxies = _normalize_proxy(proxy)
    h = dict(headers or {})
    method_u = method.upper()
    async with AsyncSession() as s:
        if method_u == "GET":
            r = await s.get(
                url,
                headers=h,
                proxies=proxies,
                impersonate=impersonate,
                timeout=timeout,
            )
        elif method_u == "POST":
            r = await s.post(
                url,
                json=json_body,
                headers=h,
                proxies=proxies,
                impersonate=impersonate,
                timeout=timeout,
            )
        else:
            raise ValueError(f"Unsupported method {method}")

        status = r.status_code
        try:
            data = r.json()
        except Exception:
            try:
                data = json.loads(r.text)
            except Exception:
                data = {"_raw": r.text[:2000]}
        return status, data


async def curl_get_text(
    url: str,
    *,
    proxy: str | None = None,
    headers: dict[str, str] | None = None,
    impersonate: str = DEFAULT_IMPERSONATE,
    timeout: float = 60.0,
) -> tuple[int, str]:
    """Сырой HTML/текст (не JSON)."""
    proxies = _normalize_proxy(proxy)
    h = dict(headers or {})
    async with AsyncSession() as s:
        r = await s.get(
            url,
            headers=h,
            proxies=proxies,
            impersonate=impersonate,
            timeout=timeout,
        )
        return r.status_code, r.text or ""


async def curl_get_json(
    url: str,
    *,
    proxy: str | None = None,
    headers: dict[str, str] | None = None,
    impersonate: str = DEFAULT_IMPERSONATE,
    timeout: float = 60.0,
) -> tuple[int, Any]:
    return await curl_request_json(
        "GET",
        url,
        proxy=proxy,
        headers=headers,
        impersonate=impersonate,
        timeout=timeout,
    )


async def curl_post_json(
    url: str,
    body: dict[str, Any],
    *,
    proxy: str | None = None,
    headers: dict[str, str] | None = None,
    impersonate: str = DEFAULT_IMPERSONATE,
    timeout: float = 120.0,
) -> tuple[int, Any]:
    h = {"Content-Type": "application/json", **(headers or {})}
    return await curl_request_json(
        "POST",
        url,
        json_body=body,
        headers=h,
        proxy=proxy,
        impersonate=impersonate,
        timeout=timeout,
    )
