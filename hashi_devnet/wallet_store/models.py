from __future__ import annotations

from pydantic import BaseModel, Field


class WalletRecord(BaseModel):
    """Одна строка кошелька (после расшифровки в памяти)."""

    id: int
    sui_address: str = Field(..., description="Sui-адрес (для RPC/крана)")
    btc_signet_address: str = Field(default="", description="Signet BTC address (публичный)")
    proxy_url: str = Field(..., description="Прокси 1:1 с приватником")
    sui_private_key: str = Field(..., description="Приватный ключ Sui (hex/bech32 — как ввели)")
    btc_private_key: str = Field(
        default="",
        description="BTC приватный ключ (WIF/hex), если был зашифрован в БД",
    )
    label: str = Field(default="")


class WalletRowEncrypted(BaseModel):
    """Служебная модель строки БД без секретов."""

    id: int
    sui_address: str
    btc_signet_address: str
    proxy_url: str
    label: str
