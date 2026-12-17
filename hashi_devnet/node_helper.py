from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any


_ROOT_DIR = Path(__file__).resolve().parent.parent
_HELPER_SCRIPT = _ROOT_DIR / "tools" / "sui_helper" / "index.mjs"


def _json_dumps(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, ensure_ascii=True).encode("utf-8")


async def run_node_helper(command: str, payload: dict[str, Any]) -> dict[str, Any]:
    if not _HELPER_SCRIPT.is_file():
        raise FileNotFoundError(f"Node helper script not found: {_HELPER_SCRIPT}")

    proc = await asyncio.create_subprocess_exec(
        "node",
        str(_HELPER_SCRIPT),
        command,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=str(_ROOT_DIR),
    )
    stdout, stderr = await proc.communicate(_json_dumps(payload))
    out_text = (stdout or b"").decode("utf-8", errors="replace").strip()
    err_text = (stderr or b"").decode("utf-8", errors="replace").strip()

    if proc.returncode != 0:
        detail = err_text or out_text or f"exit code {proc.returncode}"
        raise RuntimeError(f"node helper {command!r} failed: {detail}")

    if not out_text:
        return {}

    try:
        data = json.loads(out_text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"node helper {command!r} returned non-JSON output: {out_text[:500]}"
        ) from exc

    if not isinstance(data, dict):
        raise RuntimeError(f"node helper {command!r} returned unexpected payload: {data!r}")
    return data
