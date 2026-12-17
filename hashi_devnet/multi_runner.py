"""Multi-account run with shuffle, proxy usage, and checkpoint resume."""

from __future__ import annotations

import asyncio
import logging
import os
import random
import sys
from pathlib import Path
from typing import Literal

from .app_config import RunnerConfig, load_runner_config
from .async_utils import sleep_random_seconds
from .checkpoint import (
    clear_checkpoint,
    mark_wallet_completed,
    maybe_clear_if_complete,
    remaining_ids,
    start_new_run,
)
from .config import settings
from .tg_notify import send_telegram_message
from .wallet_pipeline import run_automated_pipeline_for_wallet
from .wallet_store import WalletDBManager
from .wallet_store.manager import WalletDecryptionError
from .wallet_store.models import WalletRecord

log = logging.getLogger("hashi_devnet.multi")
_TG_MODES = {"waves", "all", "errors", "none"}


def _resolve_master_password() -> str:
    env = (os.environ.get("HASHI_MASTER_PASSWORD") or "").strip()
    if env:
        return env
    return WalletDBManager.prompt_master_password(confirm=False)


def _tg_mode() -> str:
    mode = str(settings.tg_notify_mode or "all").strip().lower()
    return mode if mode in _TG_MODES else "all"


def _tg_targets() -> tuple[str, str]:
    token = (settings.tg_bot_token or settings.telegram_bot_token).strip()
    chat_id = (settings.tg_user_id or settings.telegram_chat_id).strip()
    return token, chat_id


async def _notify_raw(text: str, *, proxy_seed: int | str | None = None) -> None:
    token, chat_id = _tg_targets()
    if not token or not chat_id:
        return
    try:
        await send_telegram_message(token, chat_id, text, proxy_seed=proxy_seed)
    except Exception as exc:
        log.warning("Telegram: %s", exc)


async def _notify_by_mode(
    text: str,
    *,
    kind: Literal["start", "ok", "error", "wave", "finish"],
    proxy_seed: int | str | None = None,
) -> None:
    mode = _tg_mode()
    if mode == "none":
        return
    if kind == "ok" and mode != "all":
        return
    if kind == "wave" and mode != "waves":
        return
    if kind in {"start", "finish"} and mode not in {"all", "waves"}:
        return
    if kind == "error" and mode not in {"all", "errors", "waves"}:
        return
    await _notify_raw(text, proxy_seed=proxy_seed)


def _apply_env_runner_overrides(cfg: RunnerConfig) -> None:
    if "max_parallel_accounts" in settings.model_fields_set:
        cfg.max_concurrent = max(1, min(500, int(settings.max_parallel_accounts)))
    if "shuffle_wallets" in settings.model_fields_set:
        cfg.shuffle_wallets = bool(settings.shuffle_wallets)
    if "pause_between_wallets" in settings.model_fields_set:
        lo, hi = settings.pause_between_wallets_bounds()
        cfg.inter_account_delay_min_sec = lo
        cfg.inter_account_delay_max_sec = hi


async def run_account_pipeline_safe(wallet: WalletRecord) -> tuple[int, str | None]:
    """Returns (wallet_id, error_text_or_none)."""
    try:
        log.info("Pipeline id=%s sui=%s...", wallet.id, wallet.sui_address[:20])
        await run_automated_pipeline_for_wallet(wallet)
        await _notify_by_mode(
            f"OK id={wallet.id} {wallet.sui_address[:16]}...",
            kind="ok",
            proxy_seed=f"{wallet.id}:{wallet.sui_address}",
        )
        return wallet.id, None
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"
        log.exception("Wallet failed id=%s", wallet.id)
        await _notify_by_mode(
            f"FAIL id={wallet.id}: {err[:500]}",
            kind="error",
            proxy_seed=f"{wallet.id}:{wallet.sui_address}",
        )
        return wallet.id, err


async def run_multi(
    *,
    db_path: str | None = None,
    runner_cfg: RunnerConfig | None = None,
    mode: Literal["fresh", "resume"] = "fresh",
    checkpoint_path: str | None = None,
) -> None:
    path = db_path or settings.wallet_db_path
    cp_path = checkpoint_path or settings.checkpoint_path
    cfg = runner_cfg or load_runner_config(settings.runner_config_path)
    _apply_env_runner_overrides(cfg)
    cp = Path(cp_path)

    master = _resolve_master_password()
    mgr = WalletDBManager.open_existing(path, master)
    try:
        all_wallets = mgr.load_all_decrypted()
    except WalletDecryptionError as exc:
        log.error(str(exc))
        sys.exit(2)
    finally:
        mgr.close()

    if not all_wallets:
        log.error("Wallet DB is empty: %s", path)
        sys.exit(2)

    by_id: dict[int, WalletRecord] = {w.id: w for w in all_wallets}

    if mode == "resume":
        rest_ids, cp_data = remaining_ids(cp)
        if cp_data is None or not cp_data.ordered_wallet_ids:
            log.error("No checkpoint found. Start a fresh run first.")
            sys.exit(2)
        if not rest_ids:
            log.info("Checkpoint already completed. Clearing checkpoint.")
            clear_checkpoint(cp)
            return
        wallets = []
        for wid in rest_ids:
            if wid in by_id:
                wallets.append(by_id[wid])
            else:
                log.warning("id=%s is missing in DB, skipped", wid)
        log.info("Resume mode: %s wallets left.", len(wallets))
    else:
        wallets = list(all_wallets)
        if cfg.shuffle_wallets:
            rng = random.Random(cfg.random_seed) if cfg.random_seed is not None else random
            rng.shuffle(wallets)
        ordered_ids = [w.id for w in wallets]
        start_new_run(cp, ordered_ids)
        log.info("Fresh run: %s wallets, checkpoint=%s", len(wallets), cp_path)

    if len(wallets) > 1 and (settings.manual_faucet_browser or settings.capmonster_api_key):
        log.warning(
            "Mass runs with browser/CapMonster can be slow and expensive. "
            "Pre-fund wallets or run in smaller batches if needed."
        )

    total = len(wallets)
    await _notify_by_mode(
        f"Hashi multi: start {total} wallets, tasks={cfg.tasks}, mode={mode}",
        kind="start",
    )

    async def stagger_delay() -> None:
        if cfg.inter_account_delay_max_sec <= 0:
            return
        await sleep_random_seconds(
            cfg.inter_account_delay_min_sec,
            cfg.inter_account_delay_max_sec,
        )

    def on_success(wid: int) -> None:
        mark_wallet_completed(cp, wid)

    progress = {"done": 0, "ok": 0, "fail": 0}
    progress_lock = asyncio.Lock()
    wave_size = max(1, int(cfg.max_concurrent))

    async def track_progress(err: str | None) -> None:
        async with progress_lock:
            progress["done"] += 1
            if err is None:
                progress["ok"] += 1
            else:
                progress["fail"] += 1
            done = progress["done"]
            ok = progress["ok"]
            fail = progress["fail"]

        if done % wave_size == 0 or done == total:
            await _notify_by_mode(
                f"Wave {done}/{total}: OK={ok}, FAIL={fail}",
                kind="wave",
            )

    if cfg.tasks:
        sem = asyncio.Semaphore(cfg.max_concurrent)

        async def bound(w: WalletRecord) -> tuple[int, str | None]:
            await stagger_delay()
            async with sem:
                wid, err = await run_account_pipeline_safe(w)
                if err is None:
                    on_success(w.id)
                await track_progress(err)
                return wid, err

        await asyncio.gather(*(bound(w) for w in wallets))
    else:
        for w in wallets:
            await stagger_delay()
            wid, err = await run_account_pipeline_safe(w)
            if err is None:
                on_success(w.id)
            await track_progress(err)

    if maybe_clear_if_complete(cp):
        log.info("Checkpoint cleared: all wallets from this run are completed.")
    await _notify_by_mode("Hashi multi: session finished (see logs).", kind="finish")
