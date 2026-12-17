"""Мульти-прогон: python run_multi.py (из d:\\hashi, см. hashi_config.yaml)."""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

_root = Path(__file__).resolve().parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from hashi_devnet.multi_runner import run_multi

if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    asyncio.run(run_multi())
