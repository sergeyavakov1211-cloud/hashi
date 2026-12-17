from __future__ import annotations

import asyncio
import random


async def sleep_random_seconds(min_sec: float, max_sec: float) -> float:
    """Равномерная случайная задержка в диапазоне [min_sec, max_sec]."""
    if max_sec < min_sec:
        min_sec, max_sec = max_sec, min_sec
    delay = random.uniform(float(min_sec), float(max_sec))
    await asyncio.sleep(delay)
    return delay
