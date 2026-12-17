"""YAML-конфиг раннера: shuffle, tasks, параллелизм, задержки."""

from __future__ import annotations

from pathlib import Path
import yaml
from pydantic import BaseModel, Field, model_validator


class RunnerConfig(BaseModel):
    """Включение shuffle и режима задач (параллельно / последовательно)."""

    shuffle_wallets: bool = Field(
        default=True,
        description="Перемешать порядок кошельков перед прогоном",
    )
    tasks: bool = Field(
        default=True,
        description="True: asyncio.gather с семафором; False: строго по одному",
    )
    max_concurrent: int = Field(
        default=10,
        ge=1,
        le=500,
        description="Максимум одновременных аккаунтов при tasks=True",
    )
    random_seed: int | None = Field(
        default=None,
        description="Фиксированный seed для shuffle (воспроизводимый порядок)",
    )
    inter_account_delay_min_sec: float = Field(
        default=0.0,
        ge=0,
        description="Случайная пауза между стартами аккаунтов (мин сек)",
    )
    inter_account_delay_max_sec: float = Field(
        default=0.0,
        ge=0,
        description="Случайная пауза между стартами аккаунтов (макс сек)",
    )

    @model_validator(mode="after")
    def _check_delay_range(self) -> RunnerConfig:
        if self.inter_account_delay_max_sec < self.inter_account_delay_min_sec:
            raise ValueError(
                "inter_account_delay_max_sec must be >= inter_account_delay_min_sec"
            )
        return self


def load_runner_config(path: str | Path) -> RunnerConfig:
    p = Path(path)
    if not p.exists():
        return RunnerConfig()
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError("YAML root must be a mapping")
    return RunnerConfig.model_validate(raw)
