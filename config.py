"""Constantes y configuración del proyecto."""

import sys
from pathlib import Path

# Directorio base: junto al .exe en build, o carpeta del proyecto en desarrollo
if getattr(sys, 'frozen', False):
    _BASE_DIR = Path(sys.executable).parent
else:
    _BASE_DIR = Path(__file__).parent

STAGES_SUBDIR = "stages"

MUSIC_SECTION = "Music"

KEYS = {
    "bgmusic":      {"type": "path"},
    "bgmvolume":    {"type": "int", "min": 0,   "max": 255, "default": 100},
    "bgmloopstart": {"type": "int", "min": -1,                "default": 0},
    "bgmloopend":   {"type": "int", "min": -1,                "default": -1},
}

# Rango del volumen de MUGEN 1.1 beta: 0-255
VOLUME_MIN = 0
VOLUME_MAX = 255
VOLUME_DEFAULT = 100

SUPPORTED_EXTS = {".mp3", ".ogg", ".wav"}

# Valor original de localcoord (MUGEN 1.0 = 320,240). Todo diferente se marca en rojo.
ORIGINAL_LOCALCOORD = "320,240"

def bank_path(root: Path | None = None) -> Path:
    """Ruta del banco de sonidos: dentro de sound/ de la raiz M.U.G.E.N."""
    if root:
        return root / "sound" / "bank.json"
    return _BASE_DIR / "bank.json"


def session_path(root: Path | None = None) -> Path:
    """Ruta de la sesion por juego: dentro de sound/ de la raiz M.U.G.E.N.

    Si no hay raiz, devuelve el session.json global junto a la app.
    El nombre es propio (bgm_forge_session.json) para no chocar con MUGEN.
    """
    if root:
        return root / "sound" / "bgm_forge_session.json"
    return SESSION_FILE

BANK_VERSION = 1

SETTINGS_FILE = _BASE_DIR / "settings.json"
SESSION_FILE = _BASE_DIR / "session.json"
BACKUP_ROOT = _BASE_DIR / "backups"
DEFAULT_LANG = "es"
AVAILABLE_LANGS = ("es", "en", "pt", "ru")

ENCODINGS_TO_TRY = ("utf-8", "latin-1", "cp1252")

APP_NAME = "BGM Forge"
APP_VERSION = "2.2.1"
