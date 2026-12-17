"""CLI: БД кошельков, multi-runner."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from getpass import getpass
from pathlib import Path

from .app_config import load_runner_config
from .config import settings
from .multi_runner import run_multi
from .runner import main as run_single_main
from .wallet_store import WalletDBManager
from .wallet_store.import_txt import import_rows_into_db, load_wallet_rows_from_files


def _cmd_init_db(args: argparse.Namespace) -> None:
    pw = WalletDBManager.prompt_master_password(confirm=True)
    path = args.db or settings.wallet_db_path
    mgr = WalletDBManager.create_new(path, pw)
    mgr.close()
    print(f"БД создана: {path}")


def _cmd_add_wallet(args: argparse.Namespace) -> None:
    pw = WalletDBManager.prompt_master_password(confirm=False)
    path = args.db or settings.wallet_db_path
    mgr = WalletDBManager.open_existing(path, pw)
    try:
        from .btc_signet_derive import parse_btc_import_line

        sui = input("Sui address: ").strip()
        proxy = input("Proxy (host:port или URL): ").strip()
        btc_line = input(
            "BTC Signet: адрес или WIF/hex приватника (Enter = только из .env при прогоне): "
        ).strip()
        label = input("Метка (optional): ").strip()
        sk = getpass("Sui private key (скрытый ввод): ").strip()
        if not sui or not proxy or not sk:
            print("Нужны sui address, proxy и private key", file=sys.stderr)
            sys.exit(2)
        btc_addr = ""
        btc_pk: str | None = None
        if btc_line:
            btc_addr, btc_pk = parse_btc_import_line(btc_line)
        wid = mgr.add_wallet(
            sui_address=sui,
            proxy_url=proxy,
            sui_private_key=sk,
            btc_signet_address=btc_addr,
            btc_private_key=btc_pk,
            label=label,
        )
        print(f"Запись добавлена id={wid}")
    finally:
        mgr.close()


def _cmd_import_txt(args: argparse.Namespace) -> None:
    btc = Path(args.btc)
    sui = Path(args.sui)
    if not btc.is_file():
        print(f"Нет файла: {btc}", file=sys.stderr)
        sys.exit(2)
    if not sui.is_file():
        print(f"Нет файла: {sui}", file=sys.stderr)
        sys.exit(2)

    proxy_file = Path(args.proxy_file) if args.proxy_file else None
    default_proxy = (args.proxy or settings.proxy_url or "").strip() or None

    rows = load_wallet_rows_from_files(
        btc,
        sui,
        proxy_path=proxy_file,
        default_proxy=default_proxy,
    )

    if args.dry_run:
        print(f"DRY-RUN: будет импортировано {len(rows)} кошельков")
        for r in rows[:5]:
            print(
                f"  ... {r['sui_address'][:12]}... | BTC {r['btc_signet_address'][:16]}... | proxy {r['proxy_url'][:20]}..."
            )
        if len(rows) > 5:
            print(f"  ... и ещё {len(rows) - 5}")
        return

    pw = WalletDBManager.prompt_master_password(confirm=False)
    path = args.db or settings.wallet_db_path
    mgr = WalletDBManager.open_existing(path, pw)
    try:
        n = import_rows_into_db(mgr, rows)
    finally:
        mgr.close()
    print(f"Импортировано записей: {n} → {path}")


def _cmd_run_multi(_args: argparse.Namespace) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    asyncio.run(run_multi(mode="fresh"))


def main() -> None:
    p = argparse.ArgumentParser(description="Hashi devnet — кошельки и прогон")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init-db", help="Создать SQLite БД с шифрованием")
    p_init.add_argument("--db", type=str, default=None, help="Путь к wallets.db")
    p_init.set_defaults(fn=_cmd_init_db)

    p_add = sub.add_parser("add-wallet", help="Добавить кошелёк + прокси 1:1")
    p_add.add_argument("--db", type=str, default=None)
    p_add.set_defaults(fn=_cmd_add_wallet)

    p_imp = sub.add_parser(
        "import-txt",
        help="Загрузка из wallets_btc.txt + wallets_sui.txt (строка к строке)",
    )
    p_imp.add_argument(
        "--btc",
        type=str,
        default="data/wallets_btc.txt",
        help="BTC Signet: по строке — WIF/hex приватника или адрес; ключ шифруется в БД, адрес tb1 хранится открыто",
    )
    p_imp.add_argument(
        "--sui",
        type=str,
        default="data/wallets_sui.txt",
        help="Sui: адрес + ключ (tab, | или пробел)",
    )
    p_imp.add_argument(
        "--proxy-file",
        type=str,
        default=None,
        help="Список прокси (число строк = числу кошельков), обычно data/proxies.txt",
    )
    p_imp.add_argument(
        "--proxy",
        type=str,
        default=None,
        help="Один прокси на все записи (альтернатива --proxy-file; иначе берётся PROXY_URL из .env)",
    )
    p_imp.add_argument("--db", type=str, default=None)
    p_imp.add_argument("--dry-run", action="store_true", help="Только показать, без записи в БД")
    p_imp.set_defaults(fn=_cmd_import_txt)

    p_multi = sub.add_parser("run-multi", help="Прогон всех кошельков из БД")
    p_multi.set_defaults(fn=_cmd_run_multi)

    p_single = sub.add_parser("run-single", help="Один аккаунт из .env")
    p_single.set_defaults(fn=lambda _a: run_single_main())

    ns = p.parse_args()
    ns.fn(ns)


if __name__ == "__main__":
    main()
