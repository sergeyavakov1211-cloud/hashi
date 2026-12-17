"""Официальный кран Sui devnet — v2/gas с заголовком cf-turnstile-response при необходимости."""

from __future__ import annotations

from typing import Any

from .curl_client import curl_post_json

SUI_DEVNET_FAUCET = "https://faucet.devnet.sui.io/v2/gas"

CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


async def request_sui_devnet_gas(
    recipient: str,
    proxy: str | None = None,
    *,
    turnstile_token: str | None = None,
) -> dict[str, Any]:
    """
    POST FixedAmountRequest. При ошибке MissingTurnstileTokenHeader передайте turnstile_token
    (полученный через CapMonster для домена крана).
    """
    payload = {"FixedAmountRequest": {"recipient": recipient}}
    headers: dict[str, str] = {"User-Agent": CHROME_UA}
    if turnstile_token and str(turnstile_token).strip():
        headers["cf-turnstile-response"] = str(turnstile_token).strip()

    status, data = await curl_post_json(
        SUI_DEVNET_FAUCET, payload, proxy=proxy, headers=headers, timeout=120.0
    )
    if status >= 400:
        raise RuntimeError(f"faucet HTTP {status}: {data}")
    if not isinstance(data, dict):
        raise RuntimeError(f"faucet bad response: {data!r}")
    return data
