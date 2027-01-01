"""Persistencia de la sesion de trabajo.

Guarda/carga session.json con:
  - mugen_root (raiz MUGEN)
  - select_def_path (ruta del select.def usado)
  - use_select (checkbox)
  - filter_text
  - backup_enabled
  - active_tab
  - bank_volume, bank_loopstart, bank_loopend, bank_loopend_eof (ultimo del dialogo)
  - apply_volume, apply_loopstart, apply_loopend, apply_loopend_eof
  - apply_change_audio, apply_change_volume, apply_change_loopstart, apply_change_loopend

Si la ruta de mugen_root o select_def_path no existen al cargar, se ignora la sesion.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

from config import SESSION_FILE, session_path
from safe_write import write_text


@dataclass
class SessionData:
    """Estado persistible de la sesion."""
    mugen_root: Optional[str] = None
    select_def_path: Optional[str] = None
    use_select: bool = True
    filter_only_in_select: bool = False
    filter_only_char_stage: bool = False
    filter_char_search: str = ""
    filter_only_missing_audio: bool = False
    filter_text: str = ""
    filter_mode: str = "stage"  # "stage" | "music" | "character"
    backup_enabled: bool = True
    active_tab: int = 0
    apply_volume: int = 100  # default; rango real 0-255 (VOLUME_MIN/MAX en config)
    apply_change_audio: bool = True
    apply_change_volume: bool = True
    apply_change_loopstart: bool = False
    apply_change_loopend: bool = False
    apply_loopstart: str = ""
    apply_loopend: str = "-1"
    apply_loopend_eof: bool = True
    apply_audio_source: str = "file"   # "file" o "bank"
    apply_audio_file: str = ""
    apply_audio_bank_id: str = ""
    sm_path: Optional[str] = None
    cs_photos: bool = True  # fotos en la grilla de Character Select
    select_choice: Optional[str] = None  # select.def elegido cuando hay varios
    system_path: Optional[str] = None
    hook_path: Optional[str] = None
    default_localcoord: str = "400,254"


def _read_session_file(path: Path) -> dict:
    """Lee un JSON de sesion y devuelve dict (vacio si no existe o es invalido)."""
    try:
        if not path.exists():
            return {}
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def load_session(root: Path | str | None = None) -> SessionData:
    """Carga la sesion desde SESSION_FILE. Si la raiz MUGEN o el select.def
    no existen, devuelve una sesion vacia (modo nuevo proyecto).

    Si se pasa root (o la sesion global apunta a un mugen_root), se fusiona
    con sound/bgm_forge_session.json del juego, que tiene prioridad para los
    campos que traiga (especifico por juego, ej. default_localcoord).
    """
    data = SessionData()
    raw_global = _read_session_file(SESSION_FILE)
    for k, v in raw_global.items():
        if hasattr(data, k):
            setattr(data, k, v)

    # Determinar raiz del juego: parametro o mugen_root de la sesion global
    game_root: Path | None = None
    if root is not None:
        game_root = Path(root)
    elif data.mugen_root:
        game_root = Path(data.mugen_root)
    if game_root is not None:
        try:
            raw_game = _read_session_file(session_path(game_root))
        except Exception:
            raw_game = {}
        for k, v in raw_game.items():
            if hasattr(data, k) and v not in (None, ""):
                setattr(data, k, v)
        # La raiz efectiva siempre es la pasada o la global
        if root is not None:
            data.mugen_root = str(Path(root))

    # Validar rutas: si no existen, resetear esos campos (modo nuevo proyecto)
    if data.mugen_root:
        p = Path(data.mugen_root)
        if not p.is_dir():
            data.mugen_root = None
            data.select_def_path = None
            data.use_select = False
    if data.select_def_path:
        p = Path(data.select_def_path)
        if not p.is_file():
            data.select_def_path = None
            data.use_select = False

    return data


def save_session(data: SessionData, root: Path | str | None = None) -> None:
    """Guarda la sesion en SESSION_FILE. Falla silenciosamente si no puede.

    Si hay raiz de juego (parametro o data.mugen_root), tambien guarda una
    copia especifica en sound/bgm_forge_session.json de ese juego.
    """
    try:
        write_text(SESSION_FILE, json.dumps(asdict(data), indent=2, ensure_ascii=False))
    except OSError:
        pass
    # Copia por juego
    game_root: Path | None = None
    if root is not None:
        game_root = Path(root)
    elif data.mugen_root:
        try:
            game_root = Path(data.mugen_root)
        except Exception:
            game_root = None
    if game_root is not None:
        try:
            target = session_path(game_root)
            target.parent.mkdir(parents=True, exist_ok=True)
            write_text(target, json.dumps(asdict(data), indent=2, ensure_ascii=False))
        except OSError:
            pass


def clear_session() -> None:
    """Elimina el archivo de sesion. La proxima vez sera modo nuevo proyecto."""
    try:
        SESSION_FILE.unlink(missing_ok=True)
    except OSError:
        pass
