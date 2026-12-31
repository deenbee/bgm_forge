"""Escaneo recursivo de stages/ y parseo de .def.

Soporta:
- UTF-8, Latin-1, CP1252 (estandard MUGEN)
- UTF-8 con BOM (lo que Notepad genera a veces)
- UTF-16 LE / BE con BOM (algunos editores)
- Parser primario: configparser (estricto, INI puro)
- Parser fallback: regex tolerante para archivos MUGEN que tienen
  texto antes del primer [Info], separadores '=====', claves multilinea,
  u otros elementos que configparser no acepta.
"""

from __future__ import annotations

import configparser
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from config import ENCODINGS_TO_TRY, KEYS, MUSIC_SECTION

try:
    import bgm_core  # modulo Rust opcional (python build_native.py)
except ImportError:
    bgm_core = None


@dataclass
class StageMusic:
    """Estado actual del bloque [Music] de un .def."""
    bgmusic: Optional[str] = None
    bgmvolume: Optional[int] = None
    bgmloopstart: Optional[int] = None
    bgmloopend: Optional[int] = None


@dataclass
class StageInfo:
    """Informacion de un stage encontrado."""
    def_path: Path
    music: StageMusic
    has_music_block: bool
    encoding: str = "latin-1"
    line_ending: str = "\n"
    parse_error: Optional[str] = None  # Mensaje si no se pudo parsear


def read_text_with_encoding(path: Path) -> tuple[str, str, str]:
    """Lee un archivo probando varias codificaciones.
    Maneja BOM UTF-8, UTF-16 LE/BE.
    Devuelve (texto, encoding_usado, line_ending)."""
    return decode_with_encoding(path.read_bytes())


def decode_with_encoding(raw: bytes) -> tuple[str, str, str]:
    """Como read_text_with_encoding, a partir de los bytes ya leidos."""
    line_ending = "\r\n" if b"\r\n" in raw else "\n"

    # Detectar BOM
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace"), "utf-8-sig", line_ending
    if raw.startswith(b"\xff\xfe"):
        text = raw[2:].decode("utf-16-le", errors="replace")
        line_ending = "\r\n" if "\r\n" in text else "\n"
        return text, "utf-16-le", line_ending
    if raw.startswith(b"\xfe\xff"):
        text = raw[2:].decode("utf-16-be", errors="replace")
        line_ending = "\r\n" if "\r\n" in text else "\n"
        return text, "utf-16-be", line_ending

    last_err: Optional[Exception] = None
    for enc in ENCODINGS_TO_TRY:
        try:
            return raw.decode(enc), enc, line_ending
        except UnicodeDecodeError as e:
            last_err = e
    text = raw.decode("latin-1", errors="replace")
    return text, "latin-1", line_ending


def find_stage_defs(stages_dir: Path) -> list[Path]:
    """Recorre stages_dir recursivamente y devuelve todos los .def."""
    if not stages_dir.is_dir():
        return []
    return sorted(stages_dir.rglob("*.def"))


def _parse_int_loose(value: str) -> Optional[int]:
    """Parsea un entero tolerando espacios. None si vacio o no convertible."""
    if value is None:
        return None
    v = value.strip()
    if not v:
        return None
    try:
        return int(v)
    except ValueError:
        try:
            return int(float(v))
        except (ValueError, OverflowError):
            return None


# ----------------------------------------------------------------------------
# Parser primario: configparser (INI puro, estricto)
# ----------------------------------------------------------------------------

def _parse_with_configparser(text: str) -> tuple[StageMusic, bool, Optional[str]]:
    """Intenta parsear con configparser. Devuelve (StageMusic, has_block, error).
    No maneja headers basura ni claves multilinea.

    Antes se limpia cada linea con las reglas de MUGEN, que configparser no
    sigue: ';' inicia comentario aunque vaya pegado al valor ("100;75") y una
    linea indentada es una clave normal, no continuacion de la anterior."""
    text = "\n".join(ln.split(";", 1)[0].strip() for ln in text.split("\n"))
    cp = configparser.ConfigParser(
        inline_comment_prefixes=(";",),
        allow_no_value=True,
        delimiters=("=",),
        interpolation=None,
        strict=False,  # permite claves duplicadas (frames de animacion)
    )
    try:
        cp.read_string(text)
    except configparser.Error as e:
        return StageMusic(), False, f"configparser: {e}"

    # Buscar la seccion [Music] case-insensitive
    music_section_name = None
    for sec in cp.sections():
        if sec.strip().lower() == MUSIC_SECTION.lower():
            music_section_name = sec
            break

    has_block = music_section_name is not None
    music = StageMusic()
    if has_block:
        section = cp[music_section_name]
        if "bgmusic" in section:
            value = section["bgmusic"]
            music.bgmusic = value.strip() if value is not None else None
        music.bgmvolume = _parse_int_loose(section.get("bgmvolume", ""))
        music.bgmloopstart = _parse_int_loose(section.get("bgmloopstart", ""))
        music.bgmloopend = _parse_int_loose(section.get("bgmloopend", ""))
    return music, has_block, None


# ----------------------------------------------------------------------------
# Parser fallback: regex tolerante para archivos MUGEN problematicos
# ----------------------------------------------------------------------------

# Captura una linea tipo "clave = valor" con posibles espacios y comentario
_KV_RE_FALLBACK = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9_]*)\s*[=:]\s*(.*?)\s*$"
)
_SECTION_RE_FALLBACK = re.compile(
    r"^\s*\[([^\]]+)\]\s*$"
)


def _parse_with_fallback(text: str) -> tuple[StageMusic, bool]:
    """Parser tolerante que extrae la seccion [Music] usando regex.
    No le importa si hay basura antes, separadores '=====', claves
    multilinea, o cualquier cosa que rompa configparser."""
    in_music = False
    music = StageMusic()

    for line in text.splitlines():
        # Detectar cabecera de seccion
        m_sec = _SECTION_RE_FALLBACK.match(line)
        if m_sec:
            name = m_sec.group(1).strip().lower()
            if name == MUSIC_SECTION.lower():
                in_music = True
            elif in_music:
                # Entramos en otra seccion: terminamos
                break
            continue

        if not in_music:
            continue

        # Detectar clave = valor (acepta '=' o ':' como delimitador)
        m_kv = _KV_RE_FALLBACK.match(line)
        if m_kv:
            key = m_kv.group(1).strip().lower()
            value = m_kv.group(2).strip()
            # Quitar comentarios inline
            idx = value.find(";")
            if idx >= 0:
                value = value[:idx].strip()
            if key == "bgmusic":
                music.bgmusic = value
            elif key == "bgmvolume":
                music.bgmvolume = _parse_int_loose(value)
            elif key == "bgmloopstart":
                music.bgmloopstart = _parse_int_loose(value)
            elif key == "bgmloopend":
                music.bgmloopend = _parse_int_loose(value)

    has_block = (music.bgmusic is not None
                 or music.bgmvolume is not None
                 or music.bgmloopstart is not None
                 or music.bgmloopend is not None)
    return music, has_block


# ----------------------------------------------------------------------------
# API principal
# ----------------------------------------------------------------------------

def parse_music_block(def_path: Path) -> tuple[StageMusic, bool, str, str, Optional[str]]:
    """Lee el .def y extrae el bloque [Music].

    Estrategia:
      1. Intenta configparser (rapido, INI puro).
      2. Si falla, usa el parser fallback por regex.
      3. Si AMBOS fallan, devuelve has_block=False con error.

    Devuelve (StageMusic, tiene_bloque, encoding, line_ending, error_o_None).
    """
    text, encoding, line_ending = read_text_with_encoding(def_path)

    # Eliminar BOM residual que pueda quedar tras la decodificacion
    if text and text[0] == "\ufeff":
        text = text[1:]

    # 1) Intentar configparser
    music, has_block, err = _parse_with_configparser(text)
    if has_block:
        return music, True, encoding, line_ending, None

    # 2) Fallback: parser regex tolerante
    music_fb, has_block_fb = _parse_with_fallback(text)
    if has_block_fb:
        return music_fb, True, encoding, line_ending, None

    # 3) Ninguno encontro el bloque [Music]
    if err:
        return StageMusic(), False, encoding, line_ending, err
    return StageMusic(), False, encoding, line_ending, "No se encontro [Music]"


def scan_stages(stages_dir: Path) -> list[StageInfo]:
    """Escanea la carpeta stages/ y devuelve info de cada .def."""
    results: list[StageInfo] = []
    paths = find_stage_defs(stages_dir)
    fast = bgm_core.scan_music(paths) if bgm_core is not None else [None] * len(paths)
    for def_path, parsed in zip(paths, fast):
        if parsed is not None:
            bgm, vol, start, end, enc, crlf = parsed
            music, has_block, err = StageMusic(bgm, vol, start, end), True, None
            le = "\r\n" if crlf else "\n"
        else:
            try:
                music, has_block, enc, le, err = parse_music_block(def_path)
            except OSError as e:
                # Un fichero ilegible no debe impedir cargar el resto
                music, has_block, enc, le, err = StageMusic(), False, "latin-1", "\n", str(e)
        results.append(StageInfo(
            def_path=def_path,
            music=music,
            has_music_block=has_block,
            encoding=enc,
            line_ending=le,
            parse_error=err,
        ))
    return results


# ----------------------------------------------------------------------------
# Auto-scan de common1.cns para detectar stages referenciados
# ----------------------------------------------------------------------------

# Captura value = "stages/..." o value = 'stages/...' (con o sin espacios)
_COMMON1_VALUE_RE = re.compile(
    r"""^\s*value\s*=\s*["']stages/([^"']+\.def)["']\s*$""",
    re.IGNORECASE,
)


def find_common1_path(mugen_root: Path) -> Optional[Path]:
    """Busca data/mkp/common1.cns (case insensitive) en el mugen_root.
    Devuelve la primera ruta encontrada o None."""
    mkp_dir = mugen_root / "data" / "mkp"
    if not mkp_dir.is_dir():
        return None
    for entry in mkp_dir.iterdir():
        if entry.is_file() and entry.name.lower() == "common1.cns":
            return entry
    return None


def scan_common1_stages(mugen_root: Path) -> set[str]:
    """Escanea data/mkp/common1.cns y devuelve el conjunto de rutas
    de stage referenciadas (relativas a mugen_root, formato POSIX),
    por ejemplo {"stages/kfm.def", "stages/sub/kfm2.def"}.

    Si no existe el fichero, devuelve un conjunto vacio (no es un error;
    significa que la MUGEN no tiene stages programados por common1)."""
    cns = find_common1_path(mugen_root)
    if cns is None:
        return set()

    try:
        text, _enc, _le = read_text_with_encoding(cns)
    except OSError:
        return set()
    if text and text[0] == "\ufeff":
        text = text[1:]

    refs: set[str] = set()
    for line in text.splitlines():
        # Quitar comentario inline ';' (CNS usa ';')
        idx = line.find(";")
        if idx >= 0:
            line = line[:idx]
        m = _COMMON1_VALUE_RE.match(line)
        if m:
            refs.add(f"stages/{m.group(1).replace(chr(92), '/')}")
    return refs

