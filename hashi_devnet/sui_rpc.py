"""GraphQL к Sui fullnode (JSON-RPC deprecated на публичных нодах)."""

from __future__ import annotations

from .config import settings
from .curl_client import curl_post_json


async def sui_graphql_query(query: str, variables: dict | None = None, proxy: str | None = None) -> dict:
    """Выполняет GraphQL запрос к Sui ноде."""
    url = settings.sui_graphql_url.rstrip("/")
    body = {"query": query, "variables": variables or {}}
    status, out = await curl_post_json(url, body, proxy=proxy, timeout=60.0)
    if status >= 400:
        raise RuntimeError(f"GraphQL HTTP {status}: {out}")
    if not isinstance(out, dict):
        raise RuntimeError(f"bad GraphQL JSON: {out!r}")
    if "errors" in out and out["errors"]:
        errors = out["errors"]
        raise RuntimeError(f"GraphQL errors: {errors}")
    return out.get("data", {})


async def get_sui_balance_mist(address: str, proxy: str | None = None) -> int:
    """Баланс нативного SUI в MIST через GraphQL."""
    query = """
    query($address: SuiAddress!) {
        address(address: $address) {
            balance {
                totalBalance
            }
        }
    }
    """
    data = await sui_graphql_query(query, {"address": address}, proxy=proxy)
    addr_data = data.get("address") or {}
    bal_data = addr_data.get("balance") or {}
    return int(bal_data.get("totalBalance", 0))


async def get_hbtc_balance_sats(address: str, proxy: str | None = None) -> int:
    """
    Баланс hBTC Hashi на devnet в сатоши через GraphQL.
    Тип монеты — HASHI_PACKAGE_ID::btc::BTC из фронта devnet.hashi.sui.io.
    """
    ct = settings.hashi_hbtc_coin_type.strip()
    if not ct:
        raise ValueError("hashi_hbtc_coin_type пуст — задайте в .env")
    query = """
    query($address: SuiAddress!, $type: String) {
        address(address: $address) {
            balance(type: $type) {
                totalBalance
            }
        }
    }
    """
    data = await sui_graphql_query(query, {"address": address, "type": ct}, proxy=proxy)
    addr_data = data.get("address") or {}
    bal_data = addr_data.get("balance") or {}
    return int(bal_data.get("totalBalance", 0))
