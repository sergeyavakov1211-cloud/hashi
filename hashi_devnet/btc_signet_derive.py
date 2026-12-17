"""Адрес Signet (tb1…) из WIF или hex приватного ключа для поля btc_signet_address / mempool API."""

from __future__ import annotations

import re


def _load_bit():
    try:
        from bit import PrivateKeyTestnet
        from bit.base32 import encode as bech32_encode
        from bit.crypto import ripemd160_sha256
        from bit.format import wif_checksum_check
    except ImportError as e:
        raise ImportError(
            "Нужен пакет bit (pip install bit) для разбора WIF/hex приватного ключа BTC."
        ) from e
    return PrivateKeyTestnet, bech32_encode, ripemd160_sha256, wif_checksum_check


_HEX64 = re.compile(r"^[0-9a-fA-F]{64}$")


def _tb1_p2wpkh_from_key(key) -> str:
    _, bech32_encode, ripemd160_sha256, _ = _load_bit()
    out = bech32_encode("tb", 0, ripemd160_sha256(key.public_key))
    if not out:
        raise ValueError("не удалось закодировать bech32-адрес")
    return out


def parse_btc_import_line(line: str) -> tuple[str, str | None]:
    """
    Разбор строки wallets_btc.txt.

    Возвращает (адрес для API/колонки btc_signet_address, приватный ключ для шифрования в БД или None).

    Если строка — уже готовый адрес (не WIF и не 64 hex), секрет None — в БД шифруется только Sui.
    """
    s = line.strip()
    if not s:
        raise ValueError("пустая строка в колонке BTC")

    hex_body = s[2:] if s.startswith(("0x", "0X")) else s
    PrivateKeyTestnet, _, _, wif_checksum_check = _load_bit()

    if _HEX64.match(hex_body):
        key = PrivateKeyTestnet.from_hex(hex_body)
        return _tb1_p2wpkh_from_key(key), s

    if wif_checksum_check(s):
        key = PrivateKeyTestnet(s)
        return _tb1_p2wpkh_from_key(key), s

    return s, None


def resolve_btc_signet_address(line: str) -> str:
    """
    Только адрес Signet API (без секрета).

    Принимает готовый адрес, WIF или 64-символьный hex приватного ключа.
    """
    addr, _ = parse_btc_import_line(line)
    return addr
