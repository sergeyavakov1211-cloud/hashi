"""
Фаза Hashi после авто BTC+Sui: только HTTP — Sui RPC (баланс hBTC) и mempool Signet.

Депозит BTC и submit tx в Hashi UI по-прежнему вручную; скрипт определяет минт hBTC
и дальше крутит проверки Signet для сценария вывода.
"""

from __future__ import annotations

import asyncio
import logging
import time

from .async_utils import sleep_random_seconds
from .btc_signet import get_signet_balance_sats
from .config import settings
from .sui_rpc import get_hbtc_balance_sats

log = logging.getLogger("hashi_devnet.hashi_manual")


def _hbtc_wait_bounds() -> tuple[float, float]:
    return (
        float(settings.hashi_hbtc_arrival_wait_min_sec),
        float(settings.hashi_hbtc_arrival_wait_max_sec),
    )


def log_hashi_deposit_flow() -> None:
    dep = settings.hashi_deposit_url.strip()
    sig = settings.signet_explorer_public_url.strip()
    log.info("")
    log.info("=== Hashi: депозит (UI) + автоматический контроль по RPC ===")
    log.info("1) %s", dep)
    log.info(
        "2) Signet explorer → %s — отправка dev BTC, затем submit tx-id в Hashi (Sui).",
        sig,
    )
    log.info(
        "3) Пока идёт окно ожидания ниже, выполните шаги в браузере. "
        "Затем скрипт опрашивает hBTC через Sui RPC (без браузера)."
    )
    log.info(
        "4) После прихода hBTC — вывод на Signet в UI; скрипт только HTTP-проверки баланса BTC."
    )


async def run_manual_hashi_phases(
    *,
    sui_address: str,
    btc_signet_address: str,
    proxy: str | None,
) -> None:
    """
    Окно под ручной депозит → опрос hBTC (suix_getBalance) → паузы и GET баланса Signet.
    """
    if not (sui_address or "").strip():
        raise ValueError("sui_address пуст — нужен для опроса hBTC")
    owner = sui_address.strip()
    deposit_url = settings.hashi_deposit_url.strip() or "https://devnet.hashi.sui.io/deposit"
    wmin, wmax = _hbtc_wait_bounds()
    interval = float(settings.hashi_hbtc_poll_interval_sec)
    poll_max = int(settings.hashi_hbtc_poll_max_sec)
    min_hbtc = int(settings.hashi_min_hbtc_sats)

    log.info("")
    log.info("=== Hashi: только HTTP (Sui RPC + Signet API) ===")
    log_hashi_deposit_flow()
    log.info("Страница депозита: %s", deposit_url)

    prep = await sleep_random_seconds(wmin, wmax)
    log.info(
        "Окно под депозит в UI: %.0f мин (диапазон %.0f–%.0f мин), затем опрос hBTC каждые %.0f с.",
        prep / 60.0,
        wmin / 60.0,
        wmax / 60.0,
        interval,
    )

    log.info("Опрос hBTC (%s)…", settings.sui_rpc_url.rstrip("/"))
    t0 = time.monotonic()
    hbtc_bal = 0
    while time.monotonic() - t0 < poll_max:
        hbtc_bal = await get_hbtc_balance_sats(owner, proxy=proxy)
        elapsed = time.monotonic() - t0
        log.info(
            "hBTC: %s сат (порог %s), прошло %.0f с / лимит %s с",
            hbtc_bal,
            min_hbtc,
            elapsed,
            poll_max,
        )
        if hbtc_bal >= min_hbtc:
            log.info("hBTC получен на Sui — продолжаем мониторинг Signet.")
            break
        await asyncio.sleep(interval)

    if hbtc_bal < min_hbtc:
        raise TimeoutError(
            f"hBTC не появился за {poll_max} с после окна ожидания — "
            "проверьте депозит и submit в Hashi UI."
        )

    log.info(
        "Проверки баланса Signet BTC (после вывода hBTC): %s",
        settings.signet_api_base,
    )
    for n in range(1, 6):
        bal = await get_signet_balance_sats(btc_signet_address, proxy=proxy)
        log.info("HTTP %s/5: Signet BTC баланс %s сат", n, bal)
        if n < 5:
            wr = await sleep_random_seconds(
                float(settings.withdraw_verify_wait_min),
                float(settings.withdraw_verify_wait_max),
            )
            log.info("Пауза %.0f мин до следующего GET…", wr / 60.0)

    log.info("Фаза Hashi (HTTP) завершена.")
