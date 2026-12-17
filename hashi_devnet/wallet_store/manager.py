"""SQLite wallet manager with per-record encrypted secrets."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from getpass import getpass
from pathlib import Path
from typing import Generator, Iterator

from cryptography.exceptions import InvalidTag

from .crypto import decrypt_secret, encrypt_secret
from .models import WalletRecord, WalletRowEncrypted


class WalletDecryptionError(RuntimeError):
    """Raised when wallet secrets cannot be decrypted with the provided password."""


class WalletDBManager:
    """One wallet record per proxy; master password is kept only in process memory."""

    def __init__(self, db_path: str | Path, master_password: str) -> None:
        self._path = Path(db_path)
        self._password = master_password
        self._conn: sqlite3.Connection | None = None

    @classmethod
    def create_new(cls, db_path: str | Path, master_password: str) -> WalletDBManager:
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        mgr = cls(path, master_password)
        mgr._connect()
        mgr._init_schema()
        return mgr

    @classmethod
    def open_existing(cls, db_path: str | Path, master_password: str) -> WalletDBManager:
        mgr = cls(db_path, master_password)
        mgr._connect()
        # Empty/foreign DBs are initialized lazily via IF NOT EXISTS.
        mgr._init_schema()
        return mgr

    @staticmethod
    def prompt_master_password(confirm: bool = False) -> str:
        first = getpass("Мастер-пароль БД: ")
        if confirm:
            second = getpass("Повтор мастер-пароля: ")
            if first != second:
                raise ValueError("Пароли не совпадают")
        if not first:
            raise ValueError("Пустой пароль запрещён")
        return first

    def _connect(self) -> None:
        self._conn = sqlite3.connect(str(self._path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None

    def _init_schema(self) -> None:
        assert self._conn
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS wallets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sui_address TEXT NOT NULL,
                btc_signet_address TEXT NOT NULL DEFAULT '',
                proxy_url TEXT NOT NULL,
                label TEXT NOT NULL DEFAULT '',
                salt BLOB NOT NULL,
                nonce BLOB NOT NULL,
                ciphertext BLOB NOT NULL
            )
            """
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_wallets_sui ON wallets(sui_address)"
        )
        self._migrate_schema()
        self._conn.commit()

    def _migrate_schema(self) -> None:
        assert self._conn
        cur = self._conn.execute("PRAGMA table_info(wallets)")
        cols = {row[1] for row in cur.fetchall()}
        if "btc_salt" not in cols:
            self._conn.execute("ALTER TABLE wallets ADD COLUMN btc_salt BLOB")
            self._conn.execute("ALTER TABLE wallets ADD COLUMN btc_nonce BLOB")
            self._conn.execute("ALTER TABLE wallets ADD COLUMN btc_ciphertext BLOB")

    @contextmanager
    def transaction(self) -> Generator[sqlite3.Connection, None, None]:
        assert self._conn
        try:
            yield self._conn
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise

    def add_wallet(
        self,
        *,
        sui_address: str,
        proxy_url: str,
        sui_private_key: str,
        btc_signet_address: str = "",
        btc_private_key: str | None = None,
        label: str = "",
    ) -> int:
        salt, nonce, ct = encrypt_secret(sui_private_key.strip(), self._password)
        btc_salt = btc_nonce = btc_ct = None
        bpk = (btc_private_key or "").strip()
        if bpk:
            btc_salt, btc_nonce, btc_ct = encrypt_secret(bpk, self._password)

        assert self._conn
        with self.transaction() as cx:
            cur = cx.execute(
                """
                INSERT INTO wallets (
                    sui_address, btc_signet_address, proxy_url, label,
                    salt, nonce, ciphertext,
                    btc_salt, btc_nonce, btc_ciphertext
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sui_address.strip(),
                    btc_signet_address.strip(),
                    proxy_url.strip(),
                    label.strip(),
                    salt,
                    nonce,
                    ct,
                    btc_salt,
                    btc_nonce,
                    btc_ct,
                ),
            )
            return int(cur.lastrowid)

    def iter_encrypted_rows(self) -> Iterator[WalletRowEncrypted]:
        assert self._conn
        for row in self._conn.execute(
            "SELECT id, sui_address, btc_signet_address, proxy_url, label FROM wallets ORDER BY id"
        ):
            yield WalletRowEncrypted(
                id=row["id"],
                sui_address=row["sui_address"],
                btc_signet_address=row["btc_signet_address"] or "",
                proxy_url=row["proxy_url"],
                label=row["label"] or "",
            )

    def load_all_decrypted(self) -> list[WalletRecord]:
        """Decrypts all secrets into memory for runner usage."""
        assert self._conn
        out: list[WalletRecord] = []
        for row in self._conn.execute(
            """
            SELECT id, sui_address, btc_signet_address, proxy_url, label,
                   salt, nonce, ciphertext,
                   btc_salt, btc_nonce, btc_ciphertext
            FROM wallets
            """
        ):
            rid = int(row["id"])
            try:
                sui_pk = decrypt_secret(
                    row["salt"],
                    row["nonce"],
                    row["ciphertext"],
                    self._password,
                )
                btc_pk = ""
                bs, bn, bct = row["btc_salt"], row["btc_nonce"], row["btc_ciphertext"]
                if bs is not None and bn is not None and bct is not None and len(bct) > 0:
                    btc_pk = decrypt_secret(bs, bn, bct, self._password)
            except InvalidTag as exc:
                raise WalletDecryptionError(
                    f"Не удалось расшифровать запись id={rid}. "
                    "Неверный мастер-пароль или выбран не тот файл БД."
                ) from exc

            out.append(
                WalletRecord(
                    id=rid,
                    sui_address=row["sui_address"],
                    btc_signet_address=row["btc_signet_address"] or "",
                    proxy_url=row["proxy_url"],
                    sui_private_key=sui_pk,
                    btc_private_key=btc_pk,
                    label=row["label"] or "",
                )
            )
        return out

    def count(self) -> int:
        assert self._conn
        (n,) = self._conn.execute("SELECT COUNT(*) FROM wallets").fetchone()
        return int(n)

