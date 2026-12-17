"""Сохранение прогресса мульти-прогона для возобновления после сбоя."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from pydantic import BaseModel, Field


class CheckpointData(BaseModel):
    """Файл checkpoint: порядок прогона + уже завершённые id."""

    ordered_wallet_ids: list[int] = Field(default_factory=list)
    completed_wallet_ids: list[int] = Field(default_factory=list)
    run_started_at: str = ""
    updated_at: str = ""


_file_lock = Lock()


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_checkpoint(path: Path) -> CheckpointData | None:
    if not path.is_file():
        return None
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        return CheckpointData.model_validate(data)
    except Exception:
        return None


def write_checkpoint(path: Path, data: CheckpointData) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data.updated_at = _utc_now()
    path.write_text(
        json.dumps(data.model_dump(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def clear_checkpoint(path: Path) -> None:
    with _file_lock:
        if path.is_file():
            path.unlink()


def start_new_run(path: Path, ordered_wallet_ids: list[int]) -> None:
    """Новый прогон: фиксируем порядок, обнуляем completed."""
    with _file_lock:
        data = CheckpointData(
            ordered_wallet_ids=list(ordered_wallet_ids),
            completed_wallet_ids=[],
            run_started_at=_utc_now(),
            updated_at=_utc_now(),
        )
        write_checkpoint(path, data)


def mark_wallet_completed(path: Path, wallet_id: int) -> None:
    """Потокобезопасно добавить id в completed."""
    with _file_lock:
        cp = load_checkpoint(path)
        if cp is None or not cp.ordered_wallet_ids:
            return
        if wallet_id not in cp.completed_wallet_ids:
            cp.completed_wallet_ids.append(wallet_id)
        write_checkpoint(path, cp)


def remaining_ids(checkpoint_path: Path) -> tuple[list[int], CheckpointData | None]:
    """
    Список id для продолжения: ordered минус completed.
    Если файла нет или нет ordered — возвращает ([], None).
    """
    cp = load_checkpoint(checkpoint_path)
    if cp is None or not cp.ordered_wallet_ids:
        return [], cp
    done = set(cp.completed_wallet_ids)
    rest = [wid for wid in cp.ordered_wallet_ids if wid not in done]
    return rest, cp


def maybe_clear_if_complete(checkpoint_path: Path) -> bool:
    """Если все id из ordered завершены — удаляет файл. Возвращает True, если очистили."""
    cp = load_checkpoint(checkpoint_path)
    if cp is None or not cp.ordered_wallet_ids:
        return False
    done = set(cp.completed_wallet_ids)
    need = set(cp.ordered_wallet_ids)
    if done >= need:
        clear_checkpoint(checkpoint_path)
        return True
    return False
