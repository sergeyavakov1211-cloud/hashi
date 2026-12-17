from __future__ import annotations

import asyncio
import logging
import random
import time

from .async_utils import sleep_random_seconds
from .btc_signet import get_signet_balance_sats
from .config import settings
from .node_helper import run_node_helper
from .sui_rpc import get_hbtc_balance_sats
from .wallet_store.models import WalletRecord

log = logging.getLogger("hashi_devnet.hashi_direct")


def _btc_rpc_node_fields() -> dict[str, str]:
    """Поля для Node helper: URL Signet RPC и опциональный Origin (Alchemy whitelist)."""
    raw = (settings.hashi_btc_rpc_origin or "").strip()
    if raw.lower() in ("-", "none"):
        origin = ""
    elif raw:
        origin = raw.rstrip("/")
    else:
        origin = settings.hashi_app_url.rstrip("/")
    return {
        "btcRpcUrl": settings.hashi_btc_rpc_url.strip(),
        "btcRpcOrigin": origin,
    }


def _normalize_sui_address(address: str) -> str:
    raw = (address or "").strip().lower()
    if raw.startswith("0x"):
        raw = raw[2:]
    if not raw:
        raise ValueError("empty Sui address")
    return "0x" + raw.zfill(64)


def _as_int(value: object, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        return int(value)
    return int(str(value))


def _random_percent_amount(
    *,
    total_sats: int,
    min_percent: int,
    max_percent: int,
    minimum_sats: int,
) -> int:
    if total_sats <= 0:
        raise ValueError("total_sats must be positive")
    lo = min(min_percent, max_percent)
    hi = max(min_percent, max_percent)
    pct = random.uniform(float(lo), float(hi))
    amount = int(total_sats * pct / 100.0)
    if amount < minimum_sats:
        amount = minimum_sats
    if amount > total_sats:
        amount = total_sats
    return amount


async def _lookup_deposit_vouts(
    *,
    txid: str,
    deposit_address: str,
    proxy: str | None,
) -> list[dict[str, int]]:
    deadline = time.monotonic() + float(settings.hashi_deposit_rpc_poll_max_sec)
    interval = float(settings.hashi_deposit_rpc_poll_interval_sec)
    while True:
        try:
            data = await run_node_helper(
                "lookup-all-bitcoin-vouts",
                {
                    **_btc_rpc_node_fields(),
                    "txid": txid,
                    "address": deposit_address,
                    "proxyUrl": proxy or "",
                },
            )
        except RuntimeError as exc:
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"BTC tx {txid} vout lookup failed until timeout: {exc}"
                ) from exc
            log.warning(
                "lookup-all-bitcoin-vouts temporary error: %s; next check in %.1f sec",
                exc,
                interval,
            )
            await asyncio.sleep(interval)
            continue
        utxos_raw = data.get("utxos") or []
        utxos = [
            {
                "vout": _as_int(item.get("vout")),
                "amountSats": _as_int(item.get("amountSats")),
            }
            for item in utxos_raw
        ]
        if utxos:
            return utxos

        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"BTC tx {txid} still has no outputs for {deposit_address} via {settings.hashi_btc_rpc_url}"
            )
        log.info(
            "BTC tx %s is not visible for deposit address yet; next RPC check in %.1f sec",
            txid,
            interval,
        )
        await asyncio.sleep(interval)


async def _submit_deposit_with_retries(
    *,
    wallet: WalletRecord,
    txid: str,
    utxos: list[dict[str, int]],
    proxy: str | None,
) -> str:
    attempts = max(1, int(settings.hashi_deposit_submit_retry_attempts))
    delay = float(settings.hashi_deposit_submit_retry_delay_sec)
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            data = await run_node_helper(
                "submit-deposit",
                {
                    "suiPrivateKey": wallet.sui_private_key,
                    "suiRpcUrl": settings.sui_rpc_url.strip(),
                    "packageId": settings.hashi_package_id.strip(),
                    "objectId": settings.hashi_object_id.strip(),
                    "proxyUrl": proxy or "",
                    "txid": txid,
                    "utxos": utxos,
                    "recipientAddress": wallet.sui_address.strip(),
                },
            )
            digest = str(data.get("digest") or "").strip()
            if not digest:
                raise RuntimeError("empty Sui digest from submit-deposit")
            return digest
        except Exception as exc:
            last_error = exc
            if attempt >= attempts:
                break
            log.warning(
                "submit-deposit attempt %s/%s failed: %s; retry in %.1f sec",
                attempt,
                attempts,
                exc,
                delay,
            )
            await asyncio.sleep(delay)
    raise RuntimeError(f"submit-deposit failed after {attempts} attempts: {last_error}")


async def _wait_for_hbtc_arrival(
    *,
    wallet: WalletRecord,
    deposit_digest: str,
    deposit_balance_before: int,
    proxy: str | None,
) -> int:
    w = await sleep_random_seconds(
        float(settings.hashi_hbtc_arrival_wait_min_sec),
        float(settings.hashi_hbtc_arrival_wait_max_sec),
    )
    log.info("Waiting %.1f min before hBTC checks", w / 60.0)

    deadline = time.monotonic() + float(settings.hashi_hbtc_poll_max_sec)
    interval = float(settings.hashi_hbtc_poll_interval_sec)
    last_status: str | None = None
    while True:
        current_hbtc = await get_hbtc_balance_sats(wallet.sui_address.strip(), proxy=proxy)
        delta = current_hbtc - deposit_balance_before
        try:
            status = await run_node_helper(
                "get-deposit-status",
                {
                    "suiRpcUrl": settings.sui_rpc_url.strip(),
                    "packageId": settings.hashi_package_id.strip(),
                    "objectId": settings.hashi_object_id.strip(),
                    **_btc_rpc_node_fields(),
                    "proxyUrl": proxy or "",
                    "digest": deposit_digest,
                },
            )
        except RuntimeError as exc:
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Deposit status lookup failed until timeout for digest {deposit_digest}: {exc}"
                ) from exc
            log.warning("get-deposit-status temporary error: %s; retry in %.1f sec", exc, interval)
            await asyncio.sleep(interval)
            continue
        last_status = str((status or {}).get("status") or "unknown")
        btc_conf = (status or {}).get("btcConfirmations")
        queue_size = (status or {}).get("depositQueueSize")
        log.info(
            "Deposit status=%s, hBTC=%s sats, delta=%s sats, btc_conf=%s, queue=%s",
            last_status,
            current_hbtc,
            delta,
            btc_conf if btc_conf is not None else "?",
            queue_size if queue_size is not None else "?",
        )
        if delta > 0:
            return delta
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"hBTC did not arrive after deposit digest {deposit_digest}; last status={last_status}"
            )
        await asyncio.sleep(interval)


async def _submit_withdrawal(
    *,
    wallet: WalletRecord,
    withdraw_amount_sats: int,
    btc_address: str,
    proxy: str | None,
) -> str:
    data = await run_node_helper(
        "submit-withdrawal",
        {
            "suiPrivateKey": wallet.sui_private_key,
            "suiRpcUrl": settings.sui_rpc_url.strip(),
            "packageId": settings.hashi_package_id.strip(),
            "objectId": settings.hashi_object_id.strip(),
            "proxyUrl": proxy or "",
            "amountSats": withdraw_amount_sats,
            "bitcoinAddress": btc_address,
        },
    )
    digest = str(data.get("digest") or "").strip()
    if not digest:
        raise RuntimeError("empty Sui digest from submit-withdrawal")
    return digest


async def _wait_for_withdraw_return(
    *,
    withdraw_digest: str,
    btc_address: str,
    btc_balance_before: int,
    proxy: str | None,
) -> None:
    checks = max(1, int(settings.hashi_direct_withdraw_status_checks))
    for attempt in range(1, checks + 1):
        status = await run_node_helper(
            "get-withdrawal-status",
            {
                "suiRpcUrl": settings.sui_rpc_url.strip(),
                "proxyUrl": proxy or "",
                "digest": withdraw_digest,
            },
        )
        btc_balance = await get_signet_balance_sats(btc_address, proxy=proxy)
        btc_delta = btc_balance - btc_balance_before
        status_name = str((status or {}).get("status") or "unknown")
        txid = str((status or {}).get("btcTxid") or "").strip()
        log.info(
            "Withdraw status=%s, BTC balance=%s sats, delta=%s sats, check=%s/%s",
            status_name,
            btc_balance,
            btc_delta,
            attempt,
            checks,
        )
        if btc_delta > 0:
            return

        if txid:
            try:
                outputs = await run_node_helper(
                    "lookup-all-bitcoin-vouts",
                    {
                        **_btc_rpc_node_fields(),
                        "txid": txid,
                        "address": btc_address,
                        "proxyUrl": proxy or "",
                    },
                )
                if outputs.get("utxos"):
                    log.info("BTC return confirmed by tx output lookup: %s", txid)
                    return
            except RuntimeError as exc:
                log.warning("withdraw tx vout lookup temporary error: %s", exc)

        if attempt >= checks:
            break

        pause = await sleep_random_seconds(
            float(settings.withdraw_verify_wait_min),
            float(settings.withdraw_verify_wait_max),
        )
        log.info("Next BTC return check in %.1f min", pause / 60.0)

    raise TimeoutError(f"BTC did not return after withdrawal digest {withdraw_digest}")


async def run_direct_hashi_cycle(wallet: WalletRecord, *, btc_address: str, proxy: str | None) -> None:
    if not (wallet.sui_private_key or "").strip():
        raise ValueError("direct Hashi cycle requires sui_private_key in wallet DB")
    if not (wallet.btc_private_key or "").strip():
        raise ValueError("direct Hashi cycle requires btc_private_key in wallet DB")

    derived = await run_node_helper(
        "derive-addresses",
        {
            "suiPrivateKey": wallet.sui_private_key,
            "btcPrivateKey": wallet.btc_private_key,
        },
    )
    derived_sui = _normalize_sui_address(str(derived.get("suiAddress") or ""))
    wallet_sui = _normalize_sui_address(wallet.sui_address)
    if derived_sui != wallet_sui:
        raise ValueError(f"Sui private key does not match wallet address: {derived_sui} != {wallet_sui}")

    derived_btc = str(derived.get("btcSignetAddress") or "").strip()
    if derived_btc and btc_address and derived_btc != btc_address:
        raise ValueError(f"BTC private key does not match wallet address: {derived_btc} != {btc_address}")

    cfg = await run_node_helper(
        "get-config",
        {
            "suiRpcUrl": settings.sui_rpc_url.strip(),
            "packageId": settings.hashi_package_id.strip(),
            "objectId": settings.hashi_object_id.strip(),
            "proxyUrl": proxy or "",
        },
    )
    deposit_min_sats = _as_int(cfg.get("bitcoinDepositMinimum"), 30000)
    withdrawal_min_sats = _as_int(cfg.get("bitcoinWithdrawalMinimum"), 30000)
    hbtc_before = await get_hbtc_balance_sats(wallet.sui_address.strip(), proxy=proxy)

    deposit_data = await run_node_helper(
        "generate-deposit-address",
        {
            "suiRpcUrl": settings.sui_rpc_url.strip(),
            "packageId": settings.hashi_package_id.strip(),
            "objectId": settings.hashi_object_id.strip(),
            "proxyUrl": proxy or "",
            "recipientAddress": wallet.sui_address.strip(),
        },
    )
    deposit_address = str(deposit_data.get("address") or "").strip()
    if not deposit_address:
        raise RuntimeError("empty deposit address from helper")
    log.info("Hashi deposit address: %s", deposit_address)

    send_result = await run_node_helper(
        "send-btc-random",
        {
            "btcPrivateKey": wallet.btc_private_key,
            "toAddress": deposit_address,
            "signetApiBase": settings.signet_api_base.strip(),
            "proxyUrl": proxy or "",
            "minPercent": int(settings.hashi_direct_btc_send_percent_min),
            "maxPercent": int(settings.hashi_direct_btc_send_percent_max),
            "minAmountSats": deposit_min_sats,
            "feeRateSatVb": float(settings.hashi_direct_btc_fee_rate_sat_vb),
        },
    )
    btc_txid = str(send_result.get("txid") or "").strip()
    sent_sats = _as_int(send_result.get("amountSats"))
    fee_sats = _as_int(send_result.get("feeSats"))
    if not btc_txid:
        raise RuntimeError("send-btc-random returned empty txid")
    log.info(
        "BTC sent to Hashi: txid=%s amount=%s sats fee=%s sats",
        btc_txid,
        sent_sats,
        fee_sats,
    )

    utxos = await _lookup_deposit_vouts(
        txid=btc_txid,
        deposit_address=deposit_address,
        proxy=proxy,
    )
    log.info("BTC deposit outputs detected: %s", utxos)

    deposit_digest = await _submit_deposit_with_retries(
        wallet=wallet,
        txid=btc_txid,
        utxos=utxos,
        proxy=proxy,
    )
    log.info("Hashi deposit submitted on Sui: %s", deposit_digest)

    received_hbtc_sats = await _wait_for_hbtc_arrival(
        wallet=wallet,
        deposit_digest=deposit_digest,
        deposit_balance_before=hbtc_before,
        proxy=proxy,
    )
    log.info("hBTC received: %s sats", received_hbtc_sats)

    if received_hbtc_sats < withdrawal_min_sats:
        raise RuntimeError(
            f"Received hBTC {received_hbtc_sats} sats is below withdrawal minimum {withdrawal_min_sats}"
        )

    withdraw_amount_sats = _random_percent_amount(
        total_sats=received_hbtc_sats,
        min_percent=int(settings.hashi_direct_hbtc_withdraw_percent_min),
        max_percent=int(settings.hashi_direct_hbtc_withdraw_percent_max),
        minimum_sats=withdrawal_min_sats,
    )
    btc_before_withdraw = await get_signet_balance_sats(btc_address, proxy=proxy)
    withdraw_digest = await _submit_withdrawal(
        wallet=wallet,
        withdraw_amount_sats=withdraw_amount_sats,
        btc_address=btc_address,
        proxy=proxy,
    )
    log.info(
        "Hashi withdrawal submitted on Sui: %s amount=%s sats",
        withdraw_digest,
        withdraw_amount_sats,
    )

    await _wait_for_withdraw_return(
        withdraw_digest=withdraw_digest,
        btc_address=btc_address,
        btc_balance_before=btc_before_withdraw,
        proxy=proxy,
    )
    log.info("Direct Hashi cycle finished successfully for Sui=%s BTC=%s", wallet.sui_address, btc_address)
