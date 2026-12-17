"""Баланс Signet через публичный API (как в ручной проверке explorer)."""

from __future__ import annotations

from .config import settings
from .curl_client import curl_get_json


async def get_signet_balance_sats(address: str, proxy: str | None = None) -> int:
    """Сумма chain + mempool для адреса Signet."""
    url = f"{settings.signet_api_base}/address/{address}"
    status, data = await curl_get_json(url, proxy=proxy, timeout=60.0)
    if status >= 400:
        hint = ""
        raw = ""
        if isinstance(data, dict):
            raw = str(data.get("_raw", "") or "")
        if "Invalid Bitcoin address" in raw or status == 400:
            hint = (
                " Убедитесь, что в wallets_btc.txt указан адрес Bitcoin Signet "
                "(tb1..., m.../n.../2...), либо WIF/hex ключа — при импорте из файлов "
                "ключ преобразуется в tb1. Не подставляйте сюда адреса других сетей."
            )
        raise RuntimeError(f"signet API HTTP {status}: {data}.{hint}")
    if not isinstance(data, dict):
        raise RuntimeError(f"unexpected signet response: {data!r}")
    funded = int(data.get("chain_stats", {}).get("funded_txo_sum", 0))
    spent = int(data.get("chain_stats", {}).get("spent_txo_sum", 0))
    mempool_funded = int(data.get("mempool_stats", {}).get("funded_txo_sum", 0))
    mempool_spent = int(data.get("mempool_stats", {}).get("spent_txo_sum", 0))
    return funded - spent + mempool_funded - mempool_spent
