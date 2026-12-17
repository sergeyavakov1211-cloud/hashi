"""
Краны: CapMonster (Turnstile) + HTTP без браузера; либо только браузер (MANUAL_FAUCET_BROWSER).
"""

from __future__ import annotations

import asyncio
import logging
import webbrowser

from .config import settings

log = logging.getLogger("hashi_devnet.manual_faucet")


async def _wait_enter(message: str) -> None:
    await asyncio.to_thread(input, message)


async def run_signet_faucet_step(btc_address: str, proxy: str | None = None) -> None:
    """Один проход: CapMonster → опционально POST на SIGNET_FAUCET_POST_URL; иначе браузер."""
    key = (settings.capmonster_api_key or "").strip()
    if key:
        from .capmonster_cloud import solve_turnstile_token
        from .faucet_submit import try_post_signet_faucet

        token = await solve_turnstile_token(
            client_key=key,
            website_url=settings.signet_faucet_page_url.strip(),
            website_key=(settings.capmonster_signet_sitekey or None) or None,
            proxy=proxy,
        )
        await try_post_signet_faucet(btc_address, token, proxy)
        return

    if settings.manual_faucet_browser:
        try:
            webbrowser.open(settings.signet_faucet_page_url.strip(), new=2)
        except Exception as e:
            log.warning("Браузер: %s", e)
        if settings.faucet_no_stdin:
            log.info(
                "[Signet] Пополните кран в открытом окне на %s; проверка баланса продолжится по HTTP.",
                btc_address,
            )
        else:
            await _wait_enter(
                f"\n[Signet] Откройте кран, пройдите капчу, запросите BTC на:\n{btc_address}\nEnter — дальше проверка баланса.\n"
            )
        return

    log.warning(
        "Нет CAPMONSTER_API_KEY и MANUAL_FAUCET_BROWSER=false — пополните Signet вручную; "
        "ожидается рост баланса в цикле ниже."
    )
