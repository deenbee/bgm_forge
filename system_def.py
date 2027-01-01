"""Parser de system.def de MUGEN para la seccion [Music].

Detecta los 4 slots oficiales:
- title  (pantalla de titulo)
- select (character select)
- vs     (versus / match intro)
- victory(victory / win screen)

Cada slot tiene 5 claves prefijadas:
- {slot}.bgm          (path al audio)
- {slot}.bgm.volume   (0-100)
- {slot}.bgm.loop     (0 o 1)
- {slot}.bgm.loopstart(sample number)
- {slot}.bgm.loopend  (sample, -1 = fin de archivo)

Parser dual:
1. configparser (rapido, INI puro, strict=False para duplicados).
2. Fallback regex (tolerante a basura, separadores, etc.)
"""

from __future__ import annotations

import configparser
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from safe_write import save_lines, split_lines
from scanner import decode_with_encoding, read_text_with_encoding


# Slots oficiales de MUGEN
MUSIC_SLOTS = ("title", "select", "vs", "victory", "option", "replay", "continue", "results", "hiscore")

# Parametros de sonido (snd = grupo,indice) en system.def
SOUND_PARAMS = (
    "cursor.move.snd",
    "cursor.done.snd",
    "cancel.snd",
    "p1.cursor.move.snd",
    "p1.cursor.done.snd",
    "p1.random.move.snd",
    "p2.cursor.move.snd",
    "p2.cursor.done.snd",
    "p2.random.move.snd",
    "random.move.snd.cancel",
    "stage.move.snd",
    "stage.done.snd",
    "p1.teammenu.move.snd",
    "p1.teammenu.value.snd",
    "p1.teammenu.done.snd",
    "p2.teammenu.move.snd",
    "p2.teammenu.value.snd",
    "p2.teammenu.done.snd",
)


@dataclass
class SlotMusic:
    """Musica de un slot del system.def."""
    bgm: str = ""              # ruta al audio (vacia = no music)
    volume: Optional[int] = None
    loop: Optional[int] = None
    loopstart: Optional[int] = 0   # default 0 (inicio del archivo)
    loopend: Optional[int] = -1   # -1 = fin del archivo

    @property
    def is_empty(self) -> bool:
        return not self.bgm

    def to_dict(self) -> dict:
        return {
            "bgm": self.bgm,
            "volume": self.volume,
            "loop": self.loop,
            "loopstart": self.loopstart,
            "loopend": self.loopend,
        }


@dataclass
class SystemDefData:
    """Resultado de parsear un system.def."""
    file_path: Optional[Path] = None
    slots: dict[str, SlotMusic] = field(default_factory=dict)
    sound_params: list[tuple[str, str, str, bool]] = field(default_factory=list)
    snd_file: str = ""
    info_name: str = ""
    info_author: str = ""
    info_versiondate: str = ""
    raw_lines: int = 0
    parse_error: Optional[str] = None

    def __post_init__(self):
        # Inicializar todos los slots vacios
        for slot in MUSIC_SLOTS:
            if slot not in self.slots:
                self.slots[slot] = SlotMusic()

    def get(self, slot: str) -> SlotMusic:
        if slot not in self.slots:
            self.slots[slot] = SlotMusic()
        return self.slots[slot]


def find_system_defs(mugen_root: Path) -> list[Path]:
    """Devuelve TODOS los system.def candidatos (misma prioridad que antes).

    Primero el que usa el juego segun su configuracion (motif)."""
    from motif import motif_system_def

    if not mugen_root.is_dir():
        return []

    candidates: list[Path] = []
    active = motif_system_def(mugen_root)
    if active is not None:
        candidates.append(active)
    data_dir = mugen_root / "data"
    if data_dir.is_dir():
        # Busqueda directa en data/ y data/mugen1/
        for sub in ("", "mugen1"):
            d = data_dir / sub if sub else data_dir
            if not d.is_dir():
                continue
            for name in ("system.def", "System.def", "SYSTEM.def"):
                p = d / name
                if p.is_file():
                    candidates.append(p)
        # Siempre: busqueda recursiva en subdirs de data/ (p. ej. data/ikemen1/)
        for p in sorted(data_dir.rglob("*.def")):
            if p.name.lower() == "system.def":
                candidates.append(p)

    # Si no, raiz directa
    if not candidates:
        for name in ("system.def", "System.def"):
            p = mugen_root / name
            if p.is_file():
                candidates.append(p)

    # Dedup: en Windows system.def/System.def/SYSTEM.def son el mismo fichero
    import os

    seen: set[str] = set()
    unique: list[Path] = []
    for p in candidates:
        try:
            key = os.path.normcase(str(p.resolve()))
        except OSError:
            key = os.path.normcase(str(p))
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def find_system_def(mugen_root: Path) -> Optional[Path]:
    """Busca system.def en /data/ o /data/mugen1/ o subdirectorios de /data/.

    Prioridad: data/system.def > data/System.def > data/mugen1/system.def > subdirs."""
    candidates = find_system_defs(mugen_root)
    return candidates[0] if candidates else None


def _strip_comment(line: str) -> str:
    """Elimina el comentario ';' y todo lo que le sigue."""
    idx = line.find(";")
    if idx >= 0:
        line = line[:idx]
    return line.rstrip()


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
        except ValueError:
            return None


def _slot_key_to_field(key: str) -> tuple[Optional[str], Optional[str]]:
    """Convierte 'title.bgm.loopstart' -> ('title', 'loopstart').
    Si la clave no es de music (no empieza con slot valido), devuelve (None, None)."""
    k = key.strip().lower()
    for slot in MUSIC_SLOTS:
        # Variantes: "title.bgm", "title.bgm.volume", "title.bgm.loop", etc.
        prefix = f"{slot}.bgm"
        if k == prefix:
            return slot, "bgm"
        if k.startswith(prefix + "."):
            suffix = k[len(prefix) + 1:]
            return slot, suffix
    return None, None


# ----------------------------------------------------------------------------
# Parser primario: configparser
# ----------------------------------------------------------------------------

def _parse_with_configparser(text: str) -> tuple[dict[str, SlotMusic], Optional[str]]:
    """Parser con configparser."""
    cp = configparser.ConfigParser(
        inline_comment_prefixes=(";",),
        allow_no_value=True,
        delimiters=("=",),
        interpolation=None,
        strict=False,
    )
    try:
        cp.read_string(text)
    except configparser.Error as e:
        return {}, f"configparser: {e}"

    slots: dict[str, SlotMusic] = {slot: SlotMusic() for slot in MUSIC_SLOTS}

    # Buscar [Music] case-insensitive
    music_name = None
    for sec in cp.sections():
        if sec.strip().lower() == "music":
            music_name = sec
            break

    if not music_name:
        return slots, None

    section = cp[music_name]
    for key in section.keys():
        slot, field_name = _slot_key_to_field(key)
        if not slot or not field_name:
            continue
        value = section.get(key, "").strip()
        slot_obj = slots[slot]
        if field_name == "bgm":
            slot_obj.bgm = value.strip('"').strip("'")
        elif field_name == "volume":
            slot_obj.volume = _parse_int_loose(value)
        elif field_name == "loop":
            slot_obj.loop = _parse_int_loose(value)
        elif field_name == "loopstart":
            slot_obj.loopstart = _parse_int_loose(value)
        elif field_name == "loopend":
            slot_obj.loopend = _parse_int_loose(value)

    return slots, None


# ----------------------------------------------------------------------------
# Parser fallback: regex
# ----------------------------------------------------------------------------

_KV_RE_FB = re.compile(r"^\s*([A-Za-z][A-Za-z0-9_.]*)\s*=\s*(.*?)\s*$")
_SECTION_RE_FB = re.compile(r"^\s*\[([^\]]+)\]\s*$")


def _parse_with_fallback(text: str) -> dict[str, SlotMusic]:
    """Parser tolerante que busca [Music] y extrae las claves {slot}.bgm[.suffix]."""
    slots: dict[str, SlotMusic] = {slot: SlotMusic() for slot in MUSIC_SLOTS}
    in_music = False

    for line in text.splitlines():
        # Detectar seccion
        m_sec = _SECTION_RE_FB.match(line)
        if m_sec:
            name = m_sec.group(1).strip().lower()
            if name == "music":
                in_music = True
            elif in_music:
                break
            continue

        if not in_music:
            continue

        # Limpiar comentario
        stripped = _strip_comment(line)
        if not stripped.strip():
            continue

        m_kv = _KV_RE_FB.match(stripped)
        if not m_kv:
            continue

        key = m_kv.group(1).strip()
        value = m_kv.group(2).strip()

        slot, field_name = _slot_key_to_field(key)
        if not slot or not field_name:
            continue

        slot_obj = slots[slot]
        if field_name == "bgm":
            slot_obj.bgm = value.strip('"').strip("'")
        elif field_name == "volume":
            slot_obj.volume = _parse_int_loose(value)
        elif field_name == "loop":
            slot_obj.loop = _parse_int_loose(value)
        elif field_name == "loopstart":
            slot_obj.loopstart = _parse_int_loose(value)
        elif field_name == "loopend":
            slot_obj.loopend = _parse_int_loose(value)

    return slots


# ----------------------------------------------------------------------------
# API principal
# ----------------------------------------------------------------------------

_SECTION_DETECT_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")


def _parse_sound_params(text: str) -> list[tuple[str, str, str, bool]]:
    """Busca los parametros de sonido en todo el texto.
    Devuelve lista de (seccion, clave, valor, esta_comentado)."""
    result: list[tuple[str, str, str, bool]] = []
    current_section = ""
    for line in text.splitlines():
        m_sec = _SECTION_DETECT_RE.match(line)
        if m_sec:
            current_section = m_sec.group(1).strip()
            continue
        raw = line.strip()
        if "=" not in raw:
            continue
        is_commented = raw.startswith(";")
        # Extraer key=value ignorando comentario inicial
        content = raw.lstrip(";").strip()
        key, _, val = content.partition("=")
        k = key.strip().lower()
        if k in SOUND_PARAMS:
            result.append((current_section, k, val.strip(), is_commented))
    return result


_INFO_KEYS = ("name", "author", "versiondate")


def _parse_info_fields(text: str) -> dict[str, str]:
    """Extrae name, author, versiondate de la primera seccion [Info]."""
    result: dict[str, str] = {}
    current_section = ""
    for line in text.splitlines():
        m_sec = _SECTION_DETECT_RE.match(line)
        if m_sec:
            current_section = m_sec.group(1).strip().lower()
            if current_section != "info" and result:
                break
            continue
        if current_section != "info":
            continue
        stripped = _strip_comment(line).strip()
        if not stripped or "=" not in stripped:
            continue
        key, _, val = stripped.partition("=")
        k = key.strip().lower()
        if k in _INFO_KEYS:
            result[k] = val.strip().strip('"').strip("'")
    return result


def _parse_snd_file(text: str) -> str:
    """Extrae el valor de snd de la seccion [Files]."""
    current_section = ""
    for line in text.splitlines():
        m_sec = _SECTION_DETECT_RE.match(line)
        if m_sec:
            current_section = m_sec.group(1).strip().lower()
            continue
        if current_section != "files":
            continue
        stripped = _strip_comment(line).strip()
        if not stripped or "=" not in stripped:
            continue
        key, _, val = stripped.partition("=")
        if key.strip().lower() == "snd":
            return val.strip('"').strip("'").strip()
    return ""


def parse_system_def(system_path: Path) -> SystemDefData:
    """Parsea un system.def. Estrategia dual:
    1. configparser (rapido, INI puro).
    2. Fallback regex (tolerante a archivos problematicos).
    """
    data = SystemDefData(file_path=system_path)
    if not system_path or not system_path.is_file():
        return data

    text, _enc, _le = read_text_with_encoding(system_path)
    data.raw_lines = text.count("\n") + (0 if text.endswith("\n") else 1)

    if text and text[0] == "\ufeff":
        text = text[1:]

    data.snd_file = _parse_snd_file(text)
    info_fields = _parse_info_fields(text)
    data.info_name = info_fields.get("name", "")
    data.info_author = info_fields.get("author", "")
    data.info_versiondate = info_fields.get("versiondate", "")

    # 1) Intentar configparser
    slots, err = _parse_with_configparser(text)
    if any(not s.is_empty for s in slots.values()) or err is None:
        data.slots = slots
        data.parse_error = err
        data.sound_params = _parse_sound_params(text)
        return data

    # 2) Fallback
    data.slots = _parse_with_fallback(text)
    data.sound_params = _parse_sound_params(text)
    return data


# ---------------------------------------------------------------------------
# Layout del Character Select ([Select Info] en system.def)
# ---------------------------------------------------------------------------

def parse_select_info(path: Path) -> dict:
    """Lee la seccion [Select Info] de system.def y devuelve un dict con:
    - rows (int)
    - columns (int)
    - pos: tuple (x, y)
    - cell_size: tuple (width, height)
    - cell_spacing: tuple (x_spacing, y_spacing)
    """
    info = {
        "rows": 2,
        "columns": 8,
        "pos": (0, 0),
        "cell_size": (100, 80),
        "cell_spacing": (2, 2),
    }
    if not path or not path.is_file():
        return info
    text = path.read_text(encoding="utf-8", errors="replace")
    if text and text[0] == "\ufeff":
        text = text[1:]
    in_select = False
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        m_sec = re.match(r"^\s*\[([^\]]+)\]\s*$", stripped)
        if m_sec:
            in_select = m_sec.group(1).strip().lower() == "select info"
            continue
        if not in_select:
            continue
        idx = stripped.find(";")
        line_no_comment = stripped[:idx] if idx >= 0 else stripped
        if "=" not in line_no_comment:
            continue
        key, _, val = line_no_comment.partition("=")
        key = key.strip().lower()
        val = val.strip()
        if key == "rows":
            try: info["rows"] = int(val)
            except ValueError: pass
        elif key == "columns":
            try: info["columns"] = int(val)
            except ValueError: pass
        elif key == "pos":
            parts = val.split(",")
            if len(parts) == 2:
                try:
                    info["pos"] = (int(parts[0].strip()), int(parts[1].strip()))
                except ValueError:
                    pass
        elif key == "cell.size":
            parts = val.split(",")
            if len(parts) == 2:
                try:
                    info["cell_size"] = (int(parts[0].strip()), int(parts[1].strip()))
                except ValueError:
                    pass
        elif key == "cell.spacing":
            if "," in val:
                parts = val.split(",")
                if len(parts) == 2:
                    try:
                        info["cell_spacing"] = (int(parts[0].strip()), int(parts[1].strip()))
                    except ValueError:
                        pass
            else:
                try:
                    sp = int(val)
                    info["cell_spacing"] = (sp, sp)
                except ValueError:
                    pass
    return info


# ---------------------------------------------------------------------------
# Grid Config (Select Info)
# ---------------------------------------------------------------------------

KNOWN_SELECT_INFO_KEYS = [
    "fadein.time", "fadeout.time", "rows", "columns", "wrapping",
    "pos", "showemptyboxes", "moveoveremptyboxes", "cell.size",
    "cell.spacing", "cell.bg.spr", "cell.bg.scale", "cell.random.spr",
    "cell.random.scale", "cell.random.switchtime",
]

@dataclass
class SelectInfoEntry:
    key: str
    value: str
    commented: bool
    raw: str
    known: bool


def parse_select_config(path: Path) -> list[SelectInfoEntry]:
    """Parsea la seccion [Select Info] de system.def.
    Devuelve lista de SelectInfoEntry (conocidas + desconocidas)."""
    result: list[SelectInfoEntry] = []
    if not path or not path.is_file():
        return result
    text, _enc, _le = read_text_with_encoding(path)
    if text and text[0] == "\ufeff":
        text = text[1:]
    in_select = False
    for line in split_lines(text):
        raw = line.rstrip()
        stripped = raw.strip()
        if not stripped:
            continue
        m_sec = re.match(r"^\s*\[([^\]]+)\]\s*$", stripped)
        if m_sec:
            in_select = m_sec.group(1).strip().lower() == "select info"
            continue
        if not in_select:
            continue
        # Extraer comentario de la linea
        content = stripped
        tail = ""
        idx_semic = content.rfind(";")
        is_commented_line = content.startswith(";")
        if idx_semic >= 0 and idx_semic > 0:
            tail = content[idx_semic:]
            content = content[:idx_semic].strip()
        else:
            tail = ""
        content_clean = content.lstrip(";").strip()
        if "=" not in content_clean:
            continue
        key, _, val = content_clean.partition("=")
        key = key.strip()
        val = val.strip()
        known = key.lower() in [k.lower() for k in KNOWN_SELECT_INFO_KEYS]
        result.append(SelectInfoEntry(
            key=key, value=val,
            commented=is_commented_line,
            raw=raw,
            known=known,
        ))
    return result


def write_select_config(path: Path, entries: list[SelectInfoEntry]) -> bool:
    """Reescribe solo la seccion [Select Info] de system.def."""
    if not path:
        return False
    raw_bytes = path.read_bytes()
    text, encoding, line_ending = decode_with_encoding(raw_bytes)
    if text and text[0] == "\ufeff":
        text = text[1:]
    in_select = False
    out_lines: list[str] = []
    written_keys: set[str] = set()
    for line in split_lines(text):
        raw = line.rstrip()
        stripped = raw.strip()
        m_sec = re.match(r"^\s*\[([^\]]+)\]\s*$", stripped) if stripped else None
        if m_sec:
            if in_select:
                in_select = False
                # Append known keys that are missing from the file
                known_lower = {k.lower() for k in KNOWN_SELECT_INFO_KEYS}
                missing = [e for e in entries
                           if e.key.lower() in known_lower and e.key not in written_keys]
                for e in missing:
                    sep = "; " if e.commented else ""
                    out_lines.append(f"{sep}{e.key} = {e.value}")
                    written_keys.add(e.key)
            out_lines.append(raw)
            current_sec = m_sec.group(1).strip().lower()
            in_select = current_sec == "select info"
            continue
        if stripped and in_select:
            # Check if this is a known key
            content = stripped
            idx_semic = content.rfind(";")
            is_commented_line = content.startswith(";")
            if idx_semic >= 0 and idx_semic > 0:
                content = content[:idx_semic].strip()
            content_clean = content.lstrip(";").strip()
            if "=" in content_clean:
                key_raw, _, _ = content_clean.partition("=")
                key = key_raw.strip()
                key_lower = key.lower()
                # Find entry for this key
                matched = None
                for e in entries:
                    if e.key.lower() == key_lower:
                        matched = e
                        break
                if matched:
                    sep = "; " if matched.commented else ""
                    out_lines.append(f"{sep}{matched.key} = {matched.value}")
                    written_keys.add(matched.key)
                else:
                    # Unknown key: preserve as-is
                    out_lines.append(raw)
            else:
                out_lines.append(raw)
            continue
        out_lines.append(raw)
    return save_lines(path, out_lines, text, encoding, line_ending, expected=raw_bytes)
