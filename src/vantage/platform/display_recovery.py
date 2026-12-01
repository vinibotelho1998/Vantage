"""Guarda o arranjo anterior a uma mudança temporária do KScreen."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .. import paths


class DisplayRecovery:
    def __init__(self, path: Path | None = None) -> None:
        self._path = path or paths.data_dir() / "display-recovery.json"

    def pending(self) -> bool:
        return self._path.is_file()

    def save(self, entries: list[dict]) -> None:
        temporary = None
        try:
            with NamedTemporaryFile(dir=self._path.parent, prefix=".display-recovery-",
                                    mode="w", encoding="utf-8", delete=False) as handle:
                temporary = Path(handle.name)
                json.dump({"version": 1, "entries": entries}, handle, allow_nan=False)
                handle.flush()
                os.fsync(handle.fileno())
            temporary.replace(self._path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def load(self) -> list[dict] | None:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        entries = data.get("entries") if isinstance(data, dict) and data.get("version") == 1 else None
        if (not isinstance(entries, list)
                or any(not isinstance(entry, dict) or not isinstance(entry.get("monitor_id"), str)
                       or type(entry.get("active")) is not bool for entry in entries)
                or not any(entry["active"] for entry in entries)):
            raise ValueError("O arranjo de recuperação está incompleto ou inválido.")
        return entries

    def clear(self) -> None:
        self._path.unlink(missing_ok=True)
