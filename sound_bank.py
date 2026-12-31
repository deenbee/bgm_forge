"""Banco de sonidos con ID = basename del archivo, persistido en bank.json."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from config import bank_path, BANK_VERSION
from safe_write import write_text


@dataclass
class SoundEntry:
    id: str
    path: str
    loopstart: str = "0"
    loopend: str = "-1"
    group: str = ""


def suggest_id(path: str) -> str:
    """Sugiere un ID a partir del basename del archivo (sin extensión).
    Sanitiza caracteres no válidos."""
    if not path:
        return ""
    # Tomar solo el basename (último componente, separando por / o \)
    p = path.replace("\\", "/").rstrip("/")
    basename = p.split("/")[-1] if "/" in p else p
    # Quitar extensión
    stem = basename.rsplit(".", 1)[0] if "." in basename else basename
    # Sanitizar
    cleaned = re.sub(r"[^\w\-]", "_", stem)
    return cleaned or "sonido"


class SoundBank:
    """Banco de sonidos en memoria, con persistencia a JSON."""

    def __init__(self) -> None:
        self.entries: dict[str, SoundEntry] = {}

    # --- Operaciones ---
    def add(self, entry: SoundEntry) -> SoundEntry:
        """Añade una entrada. Si el ID colisiona, aplica sufijo _2, _3..."""
        base_id = entry.id
        candidate = base_id
        counter = 2
        while candidate in self.entries:
            candidate = f"{base_id}_{counter}"
            counter += 1
        entry.id = candidate
        self.entries[candidate] = entry
        return entry

    def remove(self, sound_id: str) -> bool:
        return self.entries.pop(sound_id, None) is not None

    def update(self, sound_id: str, **fields) -> bool:
        entry = self.entries.get(sound_id)
        if entry is None:
            return False
        for k, v in fields.items():
            if hasattr(entry, k):
                setattr(entry, k, v)
        return True

    def get(self, sound_id: str) -> Optional[SoundEntry]:
        return self.entries.get(sound_id)

    def list_ids(self) -> list[str]:
        return sorted(self.entries.keys())

    # --- Persistencia ---
    def save(self, path: Path | None = None) -> None:
        p = path or bank_path()
        data = {
            "version": BANK_VERSION,
            "entries": [
                {
                    "id": e.id,
                    "path": e.path,
                    "loopstart": e.loopstart,
                    "loopend": e.loopend,
                    "group": e.group,
                }
                for e in self.entries.values()
            ],
        }
        write_text(p, json.dumps(data, indent=2, ensure_ascii=False))

    def load(self, path: Path | None = None) -> None:
        p = path or bank_path()
        self.entries.clear()
        if not p.exists():
            return
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        entries = data.get("entries", [])
        if not isinstance(entries, list):
            return
        for item in entries:
            if not isinstance(item, dict) or "id" not in item or "path" not in item:
                continue
            self.entries[item["id"]] = SoundEntry(
                id=item["id"],
                path=item["path"],
                loopstart=item.get("loopstart", "0"),
                loopend=item.get("loopend", "-1"),
                group=item.get("group", ""),
            )

    def count(self) -> int:
        return len(self.entries)
