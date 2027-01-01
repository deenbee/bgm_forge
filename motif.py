"""Que system.def y select.def usa de verdad el juego, segun su configuracion.

IKEMEN GO lo guarda en save/config.ini (o config.json) y MUGEN en
data/mugen.cfg, con la clave 'motif'. El select.def lo indica el system.def."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from scanner import read_text_with_encoding

_MOTIF_RE = re.compile(r'^[ \t]*"?motif"?[ \t]*[:=][ \t]*"?([^";\r\n]+)', re.IGNORECASE | re.MULTILINE)
_SELECT_RE = re.compile(r'^[ \t]*select[ \t]*=[ \t]*"?([^";\r\n]+)', re.IGNORECASE | re.MULTILINE)


def _first_match(path: Path, regex: re.Pattern[str]) -> str:
    try:
        m = regex.search(read_text_with_encoding(path)[0])
    except OSError:
        return ""
    return m.group(1).strip().replace("\\", "/") if m else ""


def motif_system_def(mugen_root: Path) -> Optional[Path]:
    """system.def activo, o None si la configuracion no lo dice o no existe."""
    for cfg in ("save/config.ini", "save/config.json", "data/mugen.cfg"):
        value = _first_match(mugen_root / cfg, _MOTIF_RE)
        for base in (mugen_root, mugen_root / "data"):
            if value and (base / value).is_file():
                return (base / value).resolve()
    return None


def motif_select_def(mugen_root: Path) -> Optional[Path]:
    """select.def del system.def activo, o None si no se puede saber."""
    system = motif_system_def(mugen_root)
    if system is None:
        return None
    value = _first_match(system, _SELECT_RE) or "select.def"
    for base in (system.parent, mugen_root / "data", mugen_root):
        if (base / value).is_file():
            return (base / value).resolve()
    return None
