"""Single-wallet pipeline: Signet phase + Sui faucet phase + optional Hashi phases."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable

from .async_utils import sleep_random_seconds
from .btc_signet import get_signet_balance_sats
from .btc_signet_derive import resolve_btc_signet_address
from .config import settings
from .hashi_direct_cycle import run_direct_hashi_cycle
from .hashi_manual_phases import run_manual_hashi_phases
from .manual_faucet import run_signet_faucet_step
from .sui_faucet import request_sui_devnet_gas
from .sui_rpc import get_sui_balance_mist
from .wallet_store.models import WalletRecord

log = logging.getLogger("hashi_devnet.pipeline")


def _btc_target_min_sats() -> int:
    target = int(settings.btc_min_sats)
    if settings.hashi_run_direct_cycle:
        target = max(target, int(settings.hashi_direct_btc_min_sats))
    return target


def _is_hashi_object_unavailable_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "hashi object" in msg and "is not available" in msg


async def _retry(
    coro_factory: Callable[[], Awaitable[object]],
    *,
    attempts: int,
    label: str,
    delay_sec: float = 5.0,
) -> object:
    last: Exception | None = None
    for idx in range(1, attempts + 1):
        try:
            return await coro_factory()
        except Exception as exc:
            last = exc
            log.warning("%s attempt %s/%s: %s", label, idx, attempts, exc)
            if idx < attempts and delay_sec > 0:
                await asyncio.sleep(delay_sec)
    if last is None:
        raise RuntimeError(f"{label}: retry loop ended without exception or result")
    raise last


async def _run_module_with_retries(
    module_name: str,
    module_coro_factory: Callable[[], Awaitable[None]],
    *,
    retries_override: int | None = None,
) -> None:
    retries = (
        max(0, int(retries_override))
        if retries_override is not None
        else max(0, int(settings.module_retries_on_error))
    )
    attempts = retries + 1
    retry_delay = max(0.0, float(settings.module_retry_delay_sec))
    last: Exception | None = None

    for idx in range(1, attempts + 1):
        try:
            await module_coro_factory()
            return
        except Exception as exc:
            last = exc
            if idx >= attempts:
                break
            log.warning(
                "Module %s failed (%s/%s): %s; retry in %.1f sec",
                module_name,
                idx,
                attempts,
                exc,
                retry_delay,
            )
            if retry_delay > 0:
                await asyncio.sleep(retry_delay)

    if last is None:
        raise RuntimeError(f"Module {module_name} failed without captured exception")
    raise last


async def _pause_between_modules(label: str) -> None:
    lo, hi = settings.pause_between_modules_bounds()
    if hi <= 0:
        return
    pause = await sleep_random_seconds(lo, hi)
    log.info("Pause between modules (%s): %.1f sec", label, pause)


async def _faucet_stagger(label: str) -> None:
    lo, hi = settings.faucet_stagger_bounds()
    if hi <= 0:
        return
    pause = await sleep_random_seconds(lo, hi)
    log.info("Faucet stagger (%s): %.1f sec", label, pause)


async def phase_1_btc_signet_for_account(
    btc_address: str,
    proxy: str | None,
) -> None:
    if not btc_address.strip():
        raise ValueError("empty BTC_SIGNET_ADDRESS")

    target_min = _btc_target_min_sats()

    if not settings.signet_faucet_enabled:
        log.info("Phase 1: Signet faucet disabled, only balance check.")
        bal = await _retry(
            lambda: get_signet_balance_sats(btc_address, proxy=proxy),
            attempts=5,
            label="BTC balance",
            delay_sec=10.0,
        )
        bal_int = int(bal)
        log.info("Signet BTC balance: %s sats (target %s)", bal_int, target_min)
        if bal_int < target_min:
            raise RuntimeError(
                f"Signet BTC {bal_int} < {target_min} sats; top up manually or set SIGNET_FAUCET_ENABLED=true"
            )
        log.info("Phase 1 complete: balance >= %s sats", target_min)
        return

    outer = 0
    while True:
        outer += 1
        log.info("Phase 1: Signet faucet cycle %s for %s", outer, btc_address)
        await _faucet_stagger("signet")
        await run_signet_faucet_step(btc_address, proxy=proxy)

        while True:
            bal = await _retry(
                lambda: get_signet_balance_sats(btc_address, proxy=proxy),
                attempts=5,
                label="BTC balance",
                delay_sec=10.0,
            )
            bal_int = int(bal)
            log.info("Signet BTC balance: %s sats", bal_int)
            if bal_int >= target_min:
                break

            wait = await sleep_random_seconds(
                float(settings.btc_balance_recheck_min),
                float(settings.btc_balance_recheck_max),
            )
            log.info(
                "Balance is below target, next check in %.1f min",
                wait / 60.0,
            )

        verify_wait = await sleep_random_seconds(
            float(settings.btc_post_faucet_verify_min_sec),
            float(settings.btc_post_faucet_verify_max_sec),
        )
        log.info(
            "Post-faucet verify check in %.1f min",
            verify_wait / 60.0,
        )

        bal2 = await _retry(
            lambda: get_signet_balance_sats(btc_address, proxy=proxy),
            attempts=5,
            label="BTC balance verify",
            delay_sec=10.0,
        )
        bal2_int = int(bal2)
        log.info("Signet BTC balance (verify): %s sats", bal2_int)
        if bal2_int >= target_min:
            log.info("Phase 1 complete: confirmed balance >= %s sats", target_min)
            return

        log.warning(
            "After verify wait, balance < %s sats. Repeating Signet faucet cycle.",
            target_min,
        )


async def phase_2_sui_faucet_for_account(sui_address: str, proxy: str | None) -> None:
    if not sui_address.strip():
        raise ValueError("empty sui_address")

    if not settings.sui_faucet_enabled:
        log.info("Phase 2: Sui faucet disabled, only RPC balance check.")
        bal = int(await get_sui_balance_mist(sui_address, proxy=proxy))
        log.info("Sui balance: %s MIST (target %s)", bal, settings.sui_min_mist)
        if bal < settings.sui_min_mist:
            raise RuntimeError(
                f"Sui {bal} < {settings.sui_min_mist} MIST; top up manually or set SUI_FAUCET_ENABLED=true"
            )
        log.info("Phase 2 complete: balance >= %s MIST", settings.sui_min_mist)
        return

    capmonster_key = (settings.capmonster_api_key or "").strip()
    if capmonster_key:
        from .capmonster_cloud import solve_turnstile_token

        while True:
            token = await solve_turnstile_token(
                client_key=capmonster_key,
                website_url=settings.sui_turnstile_website_url.strip(),
                website_key=(settings.capmonster_sui_sitekey or None) or None,
                proxy=proxy,
            )
            await _faucet_stagger("sui-turnstile")
            try:
                res = await request_sui_devnet_gas(
                    sui_address,
                    proxy=proxy,
                    turnstile_token=token,
                )
                log.info("Sui faucet response: %s", res)
            except Exception as exc:
                log.warning("Sui faucet error: %s; retry in 60 sec", exc)
                await asyncio.sleep(60)
                continue

            bal = int(await get_sui_balance_mist(sui_address, proxy=proxy))
            log.info("Sui balance: %s MIST", bal)
            if bal >= settings.sui_min_mist:
                log.info("Phase 2 complete: balance >= %s MIST", settings.sui_min_mist)
                return
            log.info("Sui balance still low; retry in 30 sec")
            await asyncio.sleep(30)

    if settings.manual_faucet_browser:
        import webbrowser

        try:
            webbrowser.open(settings.sui_faucet_page_url.strip(), new=2)
        except Exception as exc:
            log.warning("Browser open failed: %s", exc)
        if settings.faucet_no_stdin:
            log.info(
                "[Sui] Browser faucet opened for %s; proceeding with RPC checks without Enter wait.",
                sui_address,
            )
        else:
            await asyncio.to_thread(
                input,
                f"\n[Sui] Faucet opened in browser for: {sui_address}\nPress Enter after you receive SUI.\n",
            )

    bal0 = int(await get_sui_balance_mist(sui_address, proxy=proxy))
    if bal0 >= settings.sui_min_mist:
        log.info("Sui balance is already sufficient: %s MIST", bal0)
        return

    while True:
        await _faucet_stagger("sui")
        try:
            res = await request_sui_devnet_gas(sui_address, proxy=proxy)
            log.info("Sui faucet response: %s", res)
        except Exception as exc:
            log.warning("Sui faucet error: %s; retry in 60 sec", exc)
            await asyncio.sleep(60)
            continue

        bal = int(await get_sui_balance_mist(sui_address, proxy=proxy))
        log.info("Sui balance: %s MIST", bal)
        if bal >= settings.sui_min_mist:
            log.info("Phase 2 complete: balance >= %s MIST", settings.sui_min_mist)
            return
        log.info("Sui balance still low; retry in 30 sec")
        await asyncio.sleep(30)


async def run_automated_pipeline_for_wallet(wallet: WalletRecord) -> None:
    """Runs BTC phase, then Sui phase, then optional Hashi phase for one wallet."""
    proxy = wallet.proxy_url or None
    raw = wallet.btc_signet_address.strip() or settings.btc_signet_address.strip()
    # Legacy DB rows might store WIF in btc_signet_address. For API calls we need an address.
    btc = resolve_btc_signet_address(raw) if raw else ""

    await _run_module_with_retries(
        "phase_1_btc_signet",
        lambda: phase_1_btc_signet_for_account(btc, proxy),
    )
    await _pause_between_modules("btc->sui")
    await _run_module_with_retries(
        "phase_2_sui_faucet",
        lambda: phase_2_sui_faucet_for_account(wallet.sui_address.strip(), proxy),
    )

    if settings.hashi_run_direct_cycle and btc:
        await _pause_between_modules("sui->hashi-direct")
        if int(settings.module_retries_on_error) > 0:
            log.warning(
                "Module hashi_direct_cycle is non-idempotent; automatic module retries are disabled to avoid duplicate BTC sends."
            )
        try:
            await _run_module_with_retries(
                "hashi_direct_cycle",
                lambda: run_direct_hashi_cycle(wallet, btc_address=btc, proxy=proxy),
                retries_override=0,
            )
        except Exception as exc:
            if _is_hashi_object_unavailable_error(exc):
                log.error(
                    "Hashi direct cycle skipped: object is unavailable on current network. "
                    "Check HASHI_OBJECT_ID/HASHI_PACKAGE_ID for current devnet. Error: %s",
                    exc,
                )
                return
            raise
        return

    if settings.hashi_run_manual_phases and btc:
        await _pause_between_modules("sui->hashi-manual")
        await _run_module_with_retries(
            "hashi_manual_phases",
            lambda: run_manual_hashi_phases(
                sui_address=wallet.sui_address.strip(),
                btc_signet_address=btc,
                proxy=proxy,
            ),
        )
