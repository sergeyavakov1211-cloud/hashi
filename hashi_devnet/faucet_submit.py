"""HTTP-вызовы кранов с токеном Turnstile (без браузера)."""

from __future__ import annotations

import json
import logging
from typing import Any
from urllib.parse import urlencode, urlparse

from .config import settings
from .curl_client import curl_get_json, curl_post_json

log = logging.getLogger("hashi_devnet.faucet_submit")

CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


def _signet_claim_get_url(base: str, btc_address: str, turnstile_token: str) -> str:
    """
    signet257.bublina.eu.org: GET /claim/?address=tb1…&cfts=1.<token> (см. HAR Network).
    """
    t = turnstile_token.strip()
    cfts = t if t.startswith("1.") else f"1.{t}"
    q = urlencode({"address": btc_address.strip(), "cfts": cfts})
    p = urlparse(base.strip())
    path = (p.path or "").rstrip("/") or "/claim"
    root = f"{p.scheme}://{p.netloc}{path}"
    return f"{root}/?{q}"


def _use_signet_claim_get(url: str) -> bool:
    """Путь /claim/ — GET с query (не JSON POST)."""
    try:
        p = urlparse(url)
        return "/claim" in (p.path or "").lower()
    except Exception:
        return "/claim" in url.lower()


async def post_signet_faucet_with_turnstile(
    btc_address: str,
    turnstile_token: str,
    proxy: str | None = None,
) -> tuple[int, Any]:
    """
    SIGNET_FAUCET_POST_URL: либо JSON POST (cf-turnstile-response),
    либо база …/claim/ — GET как на signet257.bublina.eu.org (HAR).
    """
    url = (settings.signet_faucet_post_url or "").strip()
    if not url:
        raise ValueError("signet_faucet_post_url пуст — задайте SIGNET_FAUCET_POST_URL в .env")

    if _use_signet_claim_get(url):
        full = _signet_claim_get_url(url, btc_address, turnstile_token)
        referer = (settings.signet_faucet_page_url or "").strip() or "https://signet257.bublina.eu.org/"
        headers = {
            "User-Agent": CHROME_UA,
            "Accept": "*/*",
            "Referer": referer if referer.endswith("/") else referer + "/",
            "X-Requested-With": "XMLHttpRequest",
        }
        return await curl_get_json(full, proxy=proxy, headers=headers, timeout=120.0)

    payload = {
        "address": btc_address.strip(),
        "cf-turnstile-response": turnstile_token,
    }
    headers = {
        "User-Agent": CHROME_UA,
        "Accept": "application/json",
    }
    status, data = await curl_post_json(
        url, payload, proxy=proxy, headers=headers, timeout=120.0
    )
    return status, data


async def try_post_signet_faucet(
    btc_address: str,
    turnstile_token: str,
    proxy: str | None = None,
) -> bool:
    """Возвращает True, если запрос ушёл (URL был задан и не 5xx)."""
    if not (settings.signet_faucet_post_url or "").strip():
        log.warning(
            "SIGNET_FAUCET_POST_URL не задан — укажите endpoint крана Signet (см. DevTools → Network на сайте крана)."
        )
        return False
    try:
        status, data = await post_signet_faucet_with_turnstile(
            btc_address, turnstile_token, proxy=proxy
        )
        if 200 <= status < 300:
            log.info("Signet кран: ответ HTTP %s: %s", status, _short(data))
            return True
        log.warning("Signet кран: HTTP %s: %s", status, _short(data))
        return status < 500
    except Exception as e:
        log.warning("Signet кран: %s", e)
        return False


def _short(data: Any) -> str:
    s = json.dumps(data, ensure_ascii=False) if not isinstance(data, str) else data
    return s[:500] + ("…" if len(s) > 500 else "")
