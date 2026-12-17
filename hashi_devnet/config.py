from __future__ import annotations
from typing import Any

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # Пустой CAPMONSTER_API_KEY= в .env не затирает значение по умолчанию поля
        env_ignore_empty=True,
    )

    btc_signet_address: str = ""
    btc_min_sats: int = 1000

    sui_address: str = ""
    sui_min_mist: int = 100_000_000
    sui_rpc_url: str = "https://fullnode.devnet.sui.io"
    sui_graphql_url: str = "https://sui-devnet.mystenlabs.com/graphql"
    sui_rpc_url: str = "https://fullnode.devnet.sui.io"

    # Одиночный прогон без БД (альтернатива — multi с wallet_db_path)
    proxy_url: str = ""

    wallet_db_path: str = "data/wallets.db"
    runner_config_path: str = "hashi_config.yaml"
    checkpoint_path: str = "data/hashi_checkpoint.json"

    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    tg_bot_token: str = ""
    tg_user_id: str = ""
    tg_notify_mode: str = "all"  # waves, all, errors, none

    # Альтернативные настройки раннера через .env (дополнительно к hashi_config.yaml)
    pause_between_wallets: list[int] = [100, 150]
    max_parallel_accounts: int = 1
    shuffle_wallets: bool = True

    # Паузы/ретраи внутри пайплайна одного кошелька
    pause_between_modules: list[int] = [20, 60]
    faucet_stagger_sec: list[int] = [45, 90]
    module_retries_on_error: int = 1
    module_retry_delay_sec: float = 16.0

    # Краны: false — не вызывать CapMonster/POST/браузер, только проверка баланса (если уже есть токены)
    signet_faucet_enabled: bool = True
    sui_faucet_enabled: bool = True

    # Cloudflare на веб-кранах: True = открыть браузер и ждать Enter перед шагами (не для сотен аккаунтов подряд)
    manual_faucet_browser: bool = False
    signet_faucet_page_url: str = "https://signet257.bublina.eu.org/"
    sui_faucet_page_url: str = "https://faucet.sui.io/?network=devnet"
    # URL страницы для CapMonster (должен совпадать с доменом sitekey Turnstile)
    sui_turnstile_website_url: str = "https://faucet.sui.io/?network=devnet"
    # POST endpoint крана Signet (из DevTools → Network); иначе только CapMonster-токен без авто-отправки
    signet_faucet_post_url: str = ""

    # CapMonster Cloud — Turnstile (https://docs.capmonster.cloud/docs/captchas/turnstile-task/)
    # Sitekey из URL challenges.cloudflare.com/.../turnstile/.../0x.../ (HAR signet257 + faucet.sui.io)
    capmonster_api_key: str = __import__("os").getenv("CAPMONSTER_API_KEY", "")
    capmonster_signet_sitekey: str = "0x4AAAAAAA36puNDPRXfvPDZ"
    capmonster_sui_sitekey: str = "0x4AAAAAAA11HKyGNZq_dUKj"
    # Ожидание getTaskResult ready (сек); при Timeout — новая задача, попыток capmonster_turnstile_retry_attempts
    capmonster_turnstile_max_wait_sec: float = 240.0
    capmonster_turnstile_retry_attempts: int = 3
    capmonster_turnstile_retry_delay_sec: float = 8.0

    # UI Hashi devnet (депозит BTC Signet → hBTC; фронт: HASHI_PACKAGE_ID в assets/*.js)
    hashi_app_url: str = "https://devnet.hashi.sui.io/"
    hashi_deposit_url: str = "https://devnet.hashi.sui.io/deposit"
    hashi_package_id: str = "0x73afaa1b4c148c3217eaa7bc73bc7ea66b747768ffa224c69de8f5b1558f2829"
    hashi_object_id: str = "0x040d147de9144a5c20e03e9385433ebbb0674f457325f7894028059011ea7c5c"
    hashi_btc_rpc_url: str = "https://bitcoin-signet.g.alchemy.com/v2/wtB-65_nrbx9uDmkxpw-w"
    # JSON-RPC к Signet BTC (Alchemy 403 «Unspecified origin not on whitelist»):
    # добавьте тот же Origin в дашборде Alchemy, либо смените HASHI_BTC_RPC_URL на публичный RPC.
    # Пусто — Origin = HASHI_APP_URL; «-» или «none» — без заголовка Origin.
    hashi_btc_rpc_origin: str = ""
    # Тип монеты hBTC на devnet (совпадает с Hashi UI)
    hashi_hbtc_coin_type: str = (
        "0x73afaa1b4c148c3217eaa7bc73bc7ea66b747768ffa224c69de8f5b1558f2829::btc::BTC"
    )
    # Публичный explorer Signet (та же сеть, что и ссылка «Signet Network» на deposit)
    signet_explorer_public_url: str = "https://mempool.space/signet"
    # Окно «на ручной депозит + submit в UI» до первого опроса hBTC по RPC
    hashi_hbtc_arrival_wait_min_sec: int = 55 * 60
    hashi_hbtc_arrival_wait_max_sec: int = 65 * 60
    # Опрос suix_getBalance(hBTC) после окна выше, пока баланс = 0 или лимит времени
    hashi_hbtc_poll_interval_sec: float = 30.0
    hashi_hbtc_poll_max_sec: int = 90 * 60
    hashi_min_hbtc_sats: int = 1
    # После первого успешного баланса BTC — пауза и повторная проверка; если снова ниже порога — повтор крана
    btc_post_faucet_verify_min_sec: int = 15 * 60
    btc_post_faucet_verify_max_sec: int = 20 * 60
    # После авто BTC+Sui — фаза Hashi: RPC hBTC + GET Signet (см. hashi_manual_phases)
    hashi_run_manual_phases: bool = False
    hashi_run_direct_cycle: bool = True
    hashi_direct_btc_min_sats: int = 35_000
    hashi_direct_btc_send_percent_min: int = 85
    hashi_direct_btc_send_percent_max: int = 95
    hashi_direct_hbtc_withdraw_percent_min: int = 85
    hashi_direct_hbtc_withdraw_percent_max: int = 100
    hashi_deposit_rpc_poll_interval_sec: float = 15.0
    hashi_deposit_rpc_poll_max_sec: int = 20 * 60
    hashi_deposit_submit_retry_attempts: int = 5
    hashi_deposit_submit_retry_delay_sec: float = 30.0
    hashi_direct_withdraw_status_checks: int = 5
    hashi_direct_btc_fee_rate_sat_vb: float = 1.0
    # Кран Signet: при MANUAL_FAUCET_BROWSER=true не ждать Enter (только лог; проверка баланса по HTTP)
    faucet_no_stdin: bool = True

    # Окна ожидания (секунды)
    btc_balance_recheck_min: int = 15 * 60
    btc_balance_recheck_max: int = 20 * 60
    # Устаревшие алиасы для ожидания токена (Hashi использует hashi_hbtc_arrival_*)
    token_arrival_wait_min: int = 30 * 60
    token_arrival_wait_max: int = 40 * 60
    withdraw_verify_wait_min: int = 15 * 60
    withdraw_verify_wait_max: int = 30 * 60

    signet_api_base: str = "https://mempool.space/signet/api"

    @field_validator(
        "pause_between_wallets",
        "pause_between_modules",
        "faucet_stagger_sec",
        mode="before",
    )
    @classmethod
    def _parse_range2(cls, v: Any) -> list[int]:
        if isinstance(v, list):
            if len(v) != 2:
                raise ValueError("range must contain exactly 2 values")
            return [int(v[0]), int(v[1])]
        if isinstance(v, tuple):
            if len(v) != 2:
                raise ValueError("range must contain exactly 2 values")
            return [int(v[0]), int(v[1])]
        if isinstance(v, str):
            s = v.strip()
            if not s:
                raise ValueError("range string is empty")
            if s.startswith("[") and s.endswith("]"):
                s = s[1:-1]
            parts = [p.strip() for p in s.split(",") if p.strip()]
            if len(parts) != 2:
                raise ValueError("range must contain exactly 2 comma-separated values")
            return [int(float(parts[0])), int(float(parts[1]))]
        raise ValueError("unsupported range format")

    @field_validator("tg_notify_mode", mode="before")
    @classmethod
    def _normalize_tg_notify_mode(cls, v: Any) -> str:
        mode = str(v or "all").strip().lower()
        return mode if mode in {"waves", "all", "errors", "none"} else "all"

    @staticmethod
    def _bounds(values: list[int]) -> tuple[float, float]:
        lo = float(values[0])
        hi = float(values[1])
        if hi < lo:
            lo, hi = hi, lo
        return max(0.0, lo), max(0.0, hi)

    def pause_between_wallets_bounds(self) -> tuple[float, float]:
        return self._bounds(self.pause_between_wallets)

    def pause_between_modules_bounds(self) -> tuple[float, float]:
        return self._bounds(self.pause_between_modules)

    def faucet_stagger_bounds(self) -> tuple[float, float]:
        return self._bounds(self.faucet_stagger_sec)


settings = Settings()
