"""Импорт кошельков из текстовых файлов: wallets_btc.txt + wallets_sui.txt (+ опционально прокси)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..btc_signet_derive import parse_btc_import_line
from .manager import WalletDBManager


def _read_text_file(path: Path) -> str:
    raw = path.read_bytes()
    if len(raw) >= 2 and raw[0] == 0x1F and raw[1] == 0x8B:
        raise ValueError(
            f"{path.name}: похоже на gzip; нужен обычный текст UTF-8 без сжатия."
        )
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise ValueError(
            f"{path.name}: не удалось прочитать как UTF-8 ({e}). "
            "Сохраните файл в кодировке UTF-8."
        ) from e


def _read_nonempty_lines(path: Path) -> list[str]:
    text = _read_text_file(path)
    out: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        out.append(line)
    return out


def parse_sui_line(line: str) -> tuple[str, str]:
    """
    Одна строка Sui: адрес и приватный ключ.
    Форматы:
      - tab:  0xADDR<TAB>private_key
      - pipe: 0xADDR|private_key
      - пробел: 0xADDR private_key (первый токен — адрес, остальное — ключ)
    """
    s = line.strip()
    if "\t" in s:
        a, b = s.split("\t", 1)
        return a.strip(), b.strip()
    if "|" in s:
        a, b = s.split("|", 1)
        return a.strip(), b.strip()
    parts = s.split(None, 1)
    if len(parts) != 2:
        raise ValueError(
            "Строка Sui: нужны адрес и ключ (tab, | или пробел после адреса)"
        )
    return parts[0].strip(), parts[1].strip()


def load_wallet_rows_from_files(
    btc_path: Path,
    sui_path: Path,
    *,
    proxy_path: Path | None = None,
    default_proxy: str | None = None,
) -> list[dict[str, Any]]:
    """
    Сопоставление по номеру строки (после пропуска пустых и #).
    Ключи: sui_address, sui_private_key, btc_signet_address, btc_private_key (str | None),
    proxy_url, label.

    Строка BTC: WIF или hex приватника → производный tb1 + секрет для шифрования в БД;
    только адрес → секрет None (в БД шифруется только Sui).
    """
    btc_lines = _read_nonempty_lines(btc_path)
    sui_lines = _read_nonempty_lines(sui_path)

    if len(btc_lines) != len(sui_lines):
        raise ValueError(
            f"Число строк не совпадает: {btc_path.name}={len(btc_lines)}, "
            f"{sui_path.name}={len(sui_lines)}"
        )

    proxies: list[str] | None = None
    if proxy_path is not None:
        proxies = _read_nonempty_lines(proxy_path)
        if len(proxies) != len(btc_lines):
            raise ValueError(
                f"Число прокси ({len(proxies)}) не равно числу кошельков ({len(btc_lines)})"
            )
    elif default_proxy and str(default_proxy).strip():
        p = str(default_proxy).strip()
        proxies = [p] * len(btc_lines)
    else:
        raise ValueError(
            "Укажите data/proxies.txt (по строке на кошелёк) или PROXY_URL в .env (один на всех)"
        )

    rows: list[dict[str, Any]] = []
    for i, (btc_line, sui_line) in enumerate(zip(btc_lines, sui_lines, strict=True)):
        sui_addr, sui_key = parse_sui_line(sui_line)
        proxy = proxies[i]
        btc_addr, btc_secret = parse_btc_import_line(btc_line)
        rows.append(
            {
                "sui_address": sui_addr,
                "sui_private_key": sui_key,
                "btc_signet_address": btc_addr,
                "btc_private_key": btc_secret,
                "proxy_url": proxy,
                "label": f"import:{i + 1}",
            }
        )
    return rows


def import_rows_into_db(
    mgr: WalletDBManager,
    rows: list[dict[str, Any]],
) -> int:
    """Вставляет все строки. Возвращает количество добавленных записей."""
    n = 0
    for row in rows:
        btc_pk = row.get("btc_private_key")
        mgr.add_wallet(
            sui_address=row["sui_address"],
            proxy_url=row["proxy_url"],
            sui_private_key=row["sui_private_key"],
            btc_signet_address=row["btc_signet_address"],
            btc_private_key=btc_pk if isinstance(btc_pk, str) else None,
            label=row.get("label", ""),
        )
        n += 1
    return n
