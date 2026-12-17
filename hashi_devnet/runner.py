"""
Прогон сценария Hashi devnet.

Автоматизируется: проверка баланса Signet BTC, кран Sui devnet, ожидания с повторами.
Фаза Hashi после кранов: только HTTP (баланс Signet) и таймеры; депозит на сайте — параллельно вручную.

HAR coinfaucet.eu у вас относится к странице BTC testnet4, не к Sui.
Для Sui используется официальный endpoint faucet.devnet.sui.io/v2/gas.
"""

from __future__ import annotations

import asyncio
import logging
import sys

from .btc_signet_derive import resolve_btc_signet_address
from .config import settings
from .wallet_pipeline import run_automated_pipeline_for_wallet
from .wallet_store.models import WalletRecord

log = logging.getLogger("hashi_devnet")


async def run_full_cycle() -> None:
    if not settings.sui_address.strip():
        log.error("Задайте SUI_ADDRESS в .env")
        sys.exit(2)
    if not settings.btc_signet_address.strip():
        log.error("Задайте BTC_SIGNET_ADDRESS в .env (или в БД для multi)")
        sys.exit(2)

    raw_btc = settings.btc_signet_address.strip()
    btc_resolved = resolve_btc_signet_address(raw_btc) if raw_btc else ""

    wallet = WalletRecord(
        id=0,
        sui_address=settings.sui_address.strip(),
        btc_signet_address=raw_btc,
        proxy_url=settings.proxy_url.strip(),
        sui_private_key="",
        btc_private_key="",
        label="single-env",
    )
    # 1–2: Signet BTC → Sui faucet; 3: Hashi HTTP (hBTC RPC + Signet), если HASHI_RUN_MANUAL_PHASES=true
    await run_automated_pipeline_for_wallet(wallet)

    if settings.hashi_run_manual_phases and not btc_resolved:
        log.warning(
            "HASHI_RUN_MANUAL_PHASES=true, но BTC_SIGNET_ADDRESS пуст — фаза Hashi пропущена"
        )


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    asyncio.run(run_full_cycle())


if __name__ == "__main__":
    main()
