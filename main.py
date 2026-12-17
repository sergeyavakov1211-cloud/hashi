"""
Interactive launcher for Hashi devnet.

Menu provides DB import, full run, resume, and safe DB recreation.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from datetime import datetime
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))


def _project_path(rel: str) -> Path:
    p = Path(rel)
    return p if p.is_absolute() else _ROOT / p


def _paths() -> tuple[Path, Path, Path, Path, Path]:
    from hashi_devnet.config import settings

    db = _project_path(settings.wallet_db_path)
    data = db.parent
    checkpoint = _project_path(settings.checkpoint_path)
    return (
        db,
        data / "wallets_btc.txt",
        data / "wallets_sui.txt",
        data / "proxies.txt",
        checkpoint,
    )


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )


def _menu() -> str:
    print(
        "\n=== Hashi devnet ===\n"
        "1) База данных: создать/открыть data/wallets.db + импорт (wallets_btc: ключ/WIF, wallets_sui, прокси)\n"
        "2) Полный прогон (все кошельки, новый checkpoint)\n"
        "3) Продолжить после вылета (checkpoint)\n"
        "4) Пересоздать БД (backup старой + новый импорт)\n"
        "0) Выход\n"
    )
    return input("Пункт: ").strip()


def _confirm(prompt: str) -> bool:
    answer = input(f"{prompt} [yes/NO]: ").strip().lower()
    return answer in {"y", "yes", "д", "да"}


def _backup_db(db_path: Path) -> Path | None:
    if not db_path.is_file():
        return None
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = db_path.with_name(f"{db_path.name}.bak.{stamp}")
    db_path.replace(backup_path)
    return backup_path


def _mode_generate_db(*, force_recreate: bool = False) -> None:
    from hashi_devnet.config import settings
    from hashi_devnet.wallet_store import WalletDBManager
    from hashi_devnet.wallet_store.import_txt import import_rows_into_db, load_wallet_rows_from_files

    db_path, btc_txt, sui_txt, proxies_txt, checkpoint_path = _paths()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    if force_recreate:
        backup_path = _backup_db(db_path)
        if backup_path is not None:
            print(f"Старая БД перемещена: {backup_path.resolve()}")
        if checkpoint_path.is_file():
            checkpoint_path.unlink()
            print(f"Checkpoint удалён: {checkpoint_path.resolve()}")
        pw = WalletDBManager.prompt_master_password(confirm=True)
        mgr = WalletDBManager.create_new(db_path, pw)
    elif db_path.is_file():
        pw = WalletDBManager.prompt_master_password(confirm=False)
        mgr = WalletDBManager.open_existing(db_path, pw)
    else:
        pw = WalletDBManager.prompt_master_password(confirm=True)
        mgr = WalletDBManager.create_new(db_path, pw)

    try:
        if not btc_txt.is_file() or not sui_txt.is_file():
            print("Нет wallets_btc.txt / wallets_sui.txt рядом с БД — импорт не выполняется.")
        else:
            proxy_path = proxies_txt if proxies_txt.is_file() else None
            one = (settings.proxy_url or "").strip() or None
            try:
                rows = load_wallet_rows_from_files(
                    btc_txt,
                    sui_txt,
                    proxy_path=proxy_path,
                    default_proxy=one,
                )
            except ValueError as exc:
                print(exc)
                return
            if not rows:
                print("В txt нет строк данных (только комментарии).")
                return
            n = import_rows_into_db(mgr, rows)
            print(f"Импортировано: {n} записей -> {db_path.resolve()}")
    finally:
        mgr.close()

    print(f"БД: {db_path.resolve()}")


def _mode_recreate_db() -> None:
    db_path, _, _, _, checkpoint_path = _paths()
    print("ВНИМАНИЕ: режим пересоздаст БД с нуля.")
    print(f"Текущая БД: {db_path.resolve()}")
    print(f"Checkpoint: {checkpoint_path.resolve()}")
    if not _confirm("Продолжить пересоздание БД?"):
        print("Отменено.")
        return
    _mode_generate_db(force_recreate=True)


def _mode_run_fresh() -> None:
    from hashi_devnet.multi_runner import run_multi

    asyncio.run(run_multi(mode="fresh"))


def _mode_resume() -> None:
    from hashi_devnet.multi_runner import run_multi

    asyncio.run(run_multi(mode="resume"))


def main() -> None:
    _setup_logging()
    choice = _menu()

    if choice == "1":
        _mode_generate_db()
    elif choice == "2":
        _mode_run_fresh()
    elif choice == "3":
        _mode_resume()
    elif choice == "4":
        _mode_recreate_db()
    elif choice == "0":
        print("Выход.")
    else:
        print("Неизвестный пункт.")


if __name__ == "__main__":
    main()

