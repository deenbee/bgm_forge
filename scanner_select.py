"""Parser de select.def de MUGEN (MUGEN 1.0 / 1.1 / IKEMEN Go).

Detecta las secciones:
- [ExtraStages] (MUGEN 1.1 / IKEMEN)
- [Stages] y [VSStages] (MUGEN 1.0 legacy)
- [Characters] (paths de stages via parametro 'includestage' o 'stage')

Ignora lineas comentadas con ';'. Acepta '=' o ':' como delimitador.

Parser dual:
1. configparser (rapido, INI puro, con strict=False para duplicados).
2. Fallback regex (tolerante a basura antes, separadores '=====', etc.)
"""

from __future__ import annotations

import configparser
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from i18n import I18n
from motif import motif_select_def
from safe_write import save_lines, split_lines
from scanner import decode_with_encoding, read_text_with_encoding


# Secciones que contienen referencias a stages
STAGE_SECTIONS = ("extrastages", "stages", "vsstages")
CHAR_SECTIONS = ("characters",)


def find_select_def(mugen_root: Path) -> Optional[Path]:
    """Busca select.def o SELECT.def en /data o subdirectorios de /data.
    Prioridad: el que usa el juego segun su configuracion > data/select.def >
    data/SELECT.def > subdirs/select.def.
    Devuelve la primera coincidencia encontrada, o None."""
    if not mugen_root.is_dir():
        return None
    active = motif_select_def(mugen_root)
    if active is not None:
        return active

    candidates: list[Path] = []
    data_dir = mugen_root / "data"
    if data_dir.is_dir():
        # Busqueda directa en data/
        for name in ("select.def", "SELECT.def", "Select.def"):
            p = data_dir / name
            if p.is_file():
                candidates.append(p)
        # Si no, busqueda recursiva en subdirs de data/
        if not candidates:
            for p in sorted(data_dir.rglob("*.def")):
                if p.name.lower() == "select.def":
                    candidates.append(p)

    # Si no se encontro en data/, buscar directamente en la raiz
    if not candidates:
        for name in ("select.def", "SELECT.def", "Select.def"):
            p = mugen_root / name
            if p.is_file():
                candidates.append(p)

    return candidates[0] if candidates else None


@dataclass
class SelectDefData:
    """Resultado de parsear select.def."""
    file_path: Optional[Path] = None
    extra_stages: set[str] = field(default_factory=set)   # paths lower + /
    characters: set[str] = field(default_factory=set)      # paths lower + /
    # Stages referenciados desde [Characters] con includestage=1 o sin includestage
    char_stages: set[str] = field(default_factory=set)
    raw_lines: int = 0
    parse_error: Optional[str] = None


def _strip_comment(line: str) -> str:
    """Elimina el comentario ';' y todo lo que le sigue."""
    idx = line.find(";")
    if idx >= 0:
        line = line[:idx]
    return line.rstrip()


def _normalize_path(p: str) -> str:
    """Normaliza: backslashes a slashes, lowercase, strip comillas."""
    return (p.replace("\\", "/").strip()
              .strip('"').strip("'")
              .strip('"').strip("'")
              .lower())


def _parse_kv_args(line: str) -> dict[str, str]:
    """Parsea 'key1 = value1, key2 = value2' de una linea."""
    args = {}
    line = _strip_comment(line)
    if not line:
        return args
    # El primer token antes de la primera coma es el path principal
    # El resto son key=value separados por comas
    for part in line.split(","):
        part = part.strip()
        if "=" in part:
            k, v = part.split("=", 1)
            args[k.strip().lower()] = v.strip()
        elif ":" in part:
            k, v = part.split(":", 1)
            args[k.strip().lower()] = v.strip()
    return args


# ----------------------------------------------------------------------------
# Parser primario: configparser
# ----------------------------------------------------------------------------

def _parse_with_configparser(text: str) -> tuple[set[str], set[str], set[str], Optional[str]]:
    """Parser principal con configparser.
    Devuelve (extra_stages, characters, char_stages, error_o_None).
    """
    cp = configparser.ConfigParser(
        inline_comment_prefixes=(";",),
        allow_no_value=True,
        delimiters=("=",),
        interpolation=None,
        strict=False,  # permite claves duplicadas
    )
    try:
        cp.read_string(text)
    except configparser.Error as e:
        return set(), set(), set(), f"configparser: {e}"

    extra_stages: set[str] = set()
    characters: set[str] = set()
    char_stages: set[str] = set()

    # Buscar secciones case-insensitive
    for sec_name in cp.sections():
        sec_lower = sec_name.strip().lower()
        section = cp[sec_name]

        if sec_lower in STAGE_SECTIONS:
            # Cada "clave" en la seccion es un path de stage
            for key in section.keys():
                # Si la clave tiene un '=', configparser lo interpreta como
                # key=value. Tomamos solo el primer token (el path).
                norm = _normalize_path(key.split(",")[0])
                if norm:
                    extra_stages.add(norm)

        elif sec_lower in CHAR_SECTIONS:
            for key in section.keys():
                # En [Characters], cada linea es: char_path[, stage_path, key=value, ...]
                # El primer token es el path del char. Si hay un segundo
                # token que parece path, es el stage asociado.
                parts = key.split(",")
                # Char path
                norm_char = _normalize_path(parts[0])
                if norm_char:
                    characters.add(norm_char)
                # Stage path (segundo token si parece path)
                if len(parts) > 1:
                    # El segundo token puede ser el stage o un argumento
                    # con '='. Si no tiene '=' y parece un path, es el stage.
                    second = parts[1].strip()
                    if second and "=" not in second and ":" not in second:
                        # Verificar que parece un path (.def)
                        if ".def" in second.lower() or "/" in second or "\\" in second:
                            norm_stage = _normalize_path(second)
                            if norm_stage:
                                char_stages.add(norm_stage)

    return extra_stages, characters, char_stages, None


# ----------------------------------------------------------------------------
# Parser fallback: regex tolerante
# ----------------------------------------------------------------------------

_SECTION_RE_FB = re.compile(r"^\s*\[([^\]]+)\]\s*$")
_LINE_RE_FB = re.compile(r"^\s*([^\s\[].*?)\s*$")


def _parse_with_fallback(text: str) -> tuple[set[str], set[str], set[str]]:
    """Parser tolerante por lineas. Para cada linea en una seccion stage,
    toma el primer token antes de la primera coma como path."""
    extra_stages: set[str] = set()
    characters: set[str] = set()
    char_stages: set[str] = set()
    current_section: Optional[str] = None

    for line in text.splitlines():
        # Detectar seccion
        m_sec = _SECTION_RE_FB.match(line)
        if m_sec:
            current_section = m_sec.group(1).strip().lower()
            continue

        if not current_section:
            continue

        # Limpiar comentarios y tomar el primer token
        stripped = _strip_comment(line)
        if not stripped.strip():
            continue
        # Primer token antes de la primera coma
        first_token = stripped.split(",", 1)[0].strip()
        norm = _normalize_path(first_token)
        if not norm:
            continue

        if current_section in STAGE_SECTIONS:
            extra_stages.add(norm)
        elif current_section in CHAR_SECTIONS:
            characters.add(norm)
            # Si el segundo token es un path de stage, lo agregamos a char_stages
            parts = stripped.split(",")
            if len(parts) > 1:
                second = parts[1].strip()
                # Si el segundo token no tiene '=' ni ':' y parece un path
                if second and "=" not in second and ":" not in second:
                    if ".def" in second.lower() or "/" in second or "\\" in second:
                        norm_stage = _normalize_path(second)
                        if norm_stage:
                            char_stages.add(norm_stage)

    return extra_stages, characters, char_stages


# ----------------------------------------------------------------------------
# API principal
# ----------------------------------------------------------------------------

def parse_select_def(select_path: Path) -> SelectDefData:
    """Parsea un select.def. Estrategia dual:
    1. configparser (rapido, INI puro).
    2. Fallback regex (tolerante a archivos problematicos).

    Devuelve un SelectDefData con:
    - extra_stages: paths de [ExtraStages] (y [Stages], [VSStages])
    - characters: paths de chars en [Characters]
    - char_stages: paths de stages referenciados desde [Characters] con
      un stage asociado (segundo token en la linea del char).
    - parse_error: mensaje si ambos parsers fallaron o no encontraron nada.
    """
    data = SelectDefData(file_path=select_path)
    if not select_path or not select_path.is_file():
        data.parse_error = I18n.instance().t("select_not_found")
        return data

    text, _enc, _le = read_text_with_encoding(select_path)
    data.raw_lines = text.count("\n") + (0 if text.endswith("\n") else 1)

    # Eliminar BOM residual
    if text and text[0] == "\ufeff":
        text = text[1:]

    # 1) Intentar configparser
    extra, chars, char_st, err = _parse_with_configparser(text)
    if extra or chars or char_st:
        data.extra_stages = extra
        data.characters = chars
        data.char_stages = char_st
        return data

    # 2) Fallback regex
    extra, chars, char_st = _parse_with_fallback(text)
    if extra or chars or char_st:
        data.extra_stages = extra
        data.characters = chars
        data.char_stages = char_st
        return data

    # Ninguno encontro nada; conservar el error del parser principal si existe
    data.parse_error = err or I18n.instance().t("select_no_sections")
    return data


def _path_variants(p: str) -> set[str]:
    """Devuelve variantes de un path relativo para hacer match tolerante.
    Incluye el path tal cual y, si aplica, la version con/sin prefijo 'stages/'.
    """
    variants = {p}
    if p.startswith("stages/"):
        variants.add(p[len("stages/"):])
    else:
        variants.add("stages/" + p)
    return variants


def is_stage_enabled(stage_rel_path: str, select_data: Optional[SelectDefData]) -> Optional[bool]:
    """Devuelve True si el stage esta habilitado en select.def.
    Un stage esta habilitado si:
    - Esta en [ExtraStages] (o [Stages], [VSStages]), O
    - Esta en [Characters] asociado a un char (includestage=1 o por defecto).

    Devuelve None si no hay select.def cargado.
    El path debe ser RELATIVO a la raiz MUGEN y normalizado.

    Fallback: tambien coincide si el path en select.def diffiere solo en el
    prefijo 'stages/' (p.ej. select.def tiene 'castle.def' pero el stage esta
    en 'stages/castle.def').
    """
    if select_data is None or select_data.file_path is None:
        return None
    norm = _normalize_path(stage_rel_path)
    all_stages = select_data.extra_stages | select_data.char_stages
    variants = _path_variants(norm)
    return any(v in all_stages for v in variants)


# ----------------------------------------------------------------------------
# Stage Manager: busqueda de multiples select.def
# ----------------------------------------------------------------------------

def find_all_select_defs(mugen_root: Path) -> list[Path]:
    """Busca TODOS los select.def (case insensitive) dentro de data/
    y sus subdirectorios. El que usa el juego va primero; vacia si no hay."""
    result: list[Path] = []
    data_dir = mugen_root / "data"
    if not data_dir.is_dir():
        return result
    for p in sorted(data_dir.rglob("*")):
        if p.is_file() and p.name.lower() == "select.def":
            result.append(p)
    active = motif_select_def(mugen_root)
    if active is not None:
        result = [active] + [p for p in result if p.resolve() != active]
    return result


# ----------------------------------------------------------------------------
# Stage Manager: parseo detallado para edicion
# ----------------------------------------------------------------------------

@dataclass
class CharEntry:
    name: str
    stage: str          # "" si no tiene escenario
    includestages: bool # True si la linea tiene includestages=0
    order: int          # 0 si no tiene
    commented: bool     # True si la linea empieza con ;
    raw: str            # texto original completo (sin ; inline)
    tail: str           # texto inline despues del ultimo ;
    char_def_path: str = ""  # ruta del .def del personaje (vacio si no tiene)
    is_path_line: bool = False  # True si la linea original no tenia nombre explicito
    hidden: int | None = None  # Ikemen GO: hidden=0/1/2 (None si no tiene)
    params: list[str] = field(default_factory=list)  # otros parametros (music=...)
    original: str = ""  # linea que generaria sin cambios; si coincide se deja raw


@dataclass
class ExtraEntry:
    path: str
    order: int          # 0 si no tiene
    commented: bool
    raw: str
    tail: str
    params: list[str] = field(default_factory=list)  # otros parametros (music=...)
    original: str = ""  # linea que generaria sin cambios; si coincide se deja raw


def _split_tail(stripped: str) -> tuple[str, str]:
    """Separa el comentario final. Los ; del principio no cuentan."""
    start = len(stripped) - len(stripped.lstrip("; \t"))
    idx = stripped.find(";", start)
    if idx < 0:
        return stripped, ""
    content = stripped[:idx].rstrip()
    return content, stripped[len(content):]


def _extra_path(stripped: str) -> str:
    """Ruta de una linea de [ExtraStages], o "" si no es una entrada.
    Una linea comentada solo cuenta si es un escenario desactivado o un
    separador (---); el resto es texto de ayuda."""
    content = _split_tail(stripped)[0]
    path = content.lstrip("; \t").split(",")[0].strip()
    if content.startswith(";") and path.strip("-"):
        if not path.lower().endswith((".def", ".zip")):
            return ""
        if re.search(r"\s", path) and "/" not in path and "\\" not in path:
            return ""
    return path


def parse_select_def_detailed(path: Path) -> tuple[list[CharEntry], list[ExtraEntry]]:
    """Parsea select.def linea por linea para edicion detallada.
    Devuelve (char_entries, extra_entries)."""
    chars: list[CharEntry] = []
    extras: list[ExtraEntry] = []
    if not path or not path.is_file():
        return chars, extras
    text, _enc, _le = read_text_with_encoding(path)
    if text and text[0] == "\ufeff":
        text = text[1:]
    current_section = ""
    for line in split_lines(text):
        raw = line.rstrip()
        stripped = raw.strip()
        if not stripped:
            continue
        # Cabecera de seccion
        m_sec = re.match(r"^\s*\[([^\]]+)\]\s*$", stripped)
        if m_sec:
            current_section = m_sec.group(1).strip().lower()
            continue
        if not current_section:
            continue
        content, tail = _split_tail(stripped)
        is_commented = content.startswith(";")
        if is_commented and current_section in ("characters",):
            # Lineas completamente comentadas en [Characters] se ignoran
            continue
        content_clean = content.lstrip(";").strip()
        parts = [p.strip() for p in content_clean.split(",")]
        if current_section in ("extrastages", "stages", "vsstages"):
            path_stage = _extra_path(stripped)
            if not path_stage:
                continue
            order = 0
            params: list[str] = []
            for p in parts[1:]:
                if "=" in p and p.split("=")[0].strip().lower() == "order":
                    try:
                        order = int(p.split("=", 1)[1].strip())
                    except ValueError:
                        pass
                elif p:
                    params.append(p)
            extra = ExtraEntry(
                path=path_stage, order=order, commented=is_commented,
                raw=raw, tail=tail, params=params,
            )
            extra.original = _build_extra_line(extra)
            extras.append(extra)
        elif current_section in ("characters",):
            if not parts[0]:
                continue
            first_val = parts[0]
            # Detectar si el primer campo es una ruta
            is_path_line = ".def" in first_val.lower() or "/" in first_val or "\\" in first_val
            if is_path_line:
                char_name = Path(first_val).stem
                stage = ""
                char_def_path = first_val
            else:
                char_name = first_val
                stage = ""
                char_def_path = ""
            # Ignorar lineas "empty" y "randomselect"
            if char_name.lower() in ("empty", "randomselect"):
                continue
            includestages = False
            order = 0
            hidden: int | None = None
            params = []
            for p in parts[1:]:
                pl = p.lower()
                key = pl.split("=")[0].strip() if "=" in pl else ""
                if p and key not in ("", "order", "hidden", "includestage", "includestages"):
                    params.append(p)
                elif ".def" in pl or "/" in pl or "\\" in pl:
                    if "=" not in p:
                        if not is_path_line and not char_def_path and "stages" not in pl:
                            char_def_path = p
                        elif stage:
                            stage = p
                        else:
                            if is_path_line or "stages" in pl:
                                stage = p
                elif ("includestage=" in pl or "includestages=" in pl) and "=" in pl:
                    try:
                        includestages = int(p.split("=", 1)[1].strip()) == 0
                    except ValueError:
                        pass
                elif "order" in pl and "=" in pl:
                    try:
                        order = int(p.split("=", 1)[1].strip())
                    except ValueError:
                        pass
                elif "hidden" in pl and "=" in pl:
                    try:
                        hidden = int(p.split("=", 1)[1].strip().split()[0])
                    except ValueError:
                        pass
            char = CharEntry(
                name=char_name, stage=stage,
                includestages=includestages, order=order,
                commented=is_commented, raw=raw, tail=tail,
                char_def_path=char_def_path, is_path_line=is_path_line,
                hidden=hidden, params=params,
            )
            char.original = _build_char_line(char)
            chars.append(char)
    return chars, extras


def _build_char_line(entry: CharEntry) -> str:
    """Construye la linea de texto para un CharEntry."""
    parts = []
    if entry.char_def_path and entry.is_path_line:
        parts.append(entry.char_def_path)
    else:
        parts.append(entry.name)
        if entry.char_def_path:
            parts.append(entry.char_def_path)
    if entry.stage:
        parts.append(entry.stage)
    if entry.stage and entry.includestages:
        parts.append("includestage=0")
    if entry.order:
        parts.append(f"order = {entry.order}")
    if entry.hidden is not None:
        parts.append(f"hidden = {entry.hidden}")
    parts.extend(entry.params)
    line = ", ".join(parts)
    if entry.commented:
        line = "; " + line
    if entry.tail:
        line += entry.tail
    return entry.raw if entry.original and line == entry.original else line


def _build_extra_line(entry: ExtraEntry) -> str:
    """Construye la linea de texto para un ExtraEntry."""
    parts = [entry.path]
    if entry.order:
        parts.append(f"order = {entry.order}")
    parts.extend(entry.params)
    line = ",".join(parts) if len(parts) > 1 else parts[0]
    if entry.commented:
        line = "; " + line
    if entry.tail:
        line += entry.tail
    return entry.raw if entry.original and line == entry.original else line


def write_select_def(
    path: Path,
    char_entries: list[CharEntry],
    extra_entries: list[ExtraEntry],
) -> bool:
    """Reescribe select.def con los datos actualizados.
    Preserva secciones y lineas que no estan en las listas."""
    if not path:
        return False
    raw_bytes = path.read_bytes()
    text, encoding, line_ending = decode_with_encoding(raw_bytes)
    if text and text[0] == "\ufeff":
        text = text[1:]
    current_section = ""
    out_lines: list[str] = []
    char_idx = 0
    extra_idx = 0
    for line in split_lines(text):
        raw = line.rstrip()
        stripped = raw.strip()
        m_sec = re.match(r"^\s*\[([^\]]+)\]\s*$", stripped) if stripped else None
        if m_sec:
            current_section = m_sec.group(1).strip().lower()
            out_lines.append(raw)
            continue
        if current_section in ("characters",):
            stripped_content = _split_tail(stripped)[0]
            # Las comentadas no son entradas: se conservan tal cual
            if stripped_content and not stripped_content.startswith(";"):
                # Check if it starts with a char name (has no special chars)
                first = stripped_content.split(",")[0].strip()
                if first and char_idx < len(char_entries) and \
                   (char_entries[char_idx].name == first or \
                    char_entries[char_idx].char_def_path == first):
                    new_line = _build_char_line(char_entries[char_idx])
                    out_lines.append(new_line)
                    char_idx += 1
                    continue
        if current_section in ("extrastages", "stages", "vsstages"):
            # "" = vacia o texto de ayuda: se conserva tal cual
            first = _extra_path(stripped)
            if first:
                if extra_idx < len(extra_entries) and \
                   extra_entries[extra_idx].path == first:
                    new_line = _build_extra_line(extra_entries[extra_idx])
                    out_lines.append(new_line)
                    extra_idx += 1
                    continue
                # Si la linea tiene contenido pero no coincide con ninguna entrada,
                # fue eliminada por el usuario -> saltarla
                if first:
                    continue
        out_lines.append(raw)
    # Agregar extras que sobren al final de [ExtraStages]
    if extra_idx < len(extra_entries):
        # Encontrar la ultima linea de [ExtraStages] y el inicio de la siguiente seccion
        extras_start = -1
        next_sec = len(out_lines)
        for i, ln in enumerate(out_lines):
            sln = ln.strip().lower()
            if sln in ("[extrastages]", "[stages]", "[vsstages]"):
                extras_start = i
            elif sln.startswith("[") and i > extras_start >= 0:
                next_sec = i
                break
        # Buscar la ultima linea no-vacia dentro de la seccion.
        # Si solo hay lineas vacias, insertar justo despues del header.
        insert_at = extras_start + 1
        for j in range(next_sec - 1, extras_start, -1):
            if out_lines[j].strip():
                insert_at = j + 1
                break
        for i in range(extra_idx, len(extra_entries)):
            out_lines.insert(insert_at, _build_extra_line(extra_entries[i]))
            insert_at += 1
    return save_lines(path, out_lines, text, encoding, line_ending, expected=raw_bytes)


# ----------------------------------------------------------------------------
# Character Manager
# ----------------------------------------------------------------------------

@dataclass
class CharMgrEntry:
    name: str
    path: str           # "" si no tiene
    stage: str = ""     # ruta del escenario asignado
    order: int = 1      # 1 por defecto
    commented: bool = False
    raw: str = ""
    tail: str = ""
    is_empty: bool = False  # True si la linea original era "empty"
    hidden: int | None = None  # Ikemen GO: hidden=0/1/2


def parse_select_def_chars(path: Path) -> list[CharMgrEntry]:
    """Parsea [Characters] de select.def ignorando 'empty'.
    Devuelve lista donde el indice es el ID del personaje (0,1,2...).
    Las filas empty se incluyen con is_empty=True pero no cuentan como ID."""
    result: list[CharMgrEntry] = []
    if not path or not path.is_file():
        return result
    text, _enc, _le = read_text_with_encoding(path)
    if text and text[0] == "\ufeff":
        text = text[1:]
    current_section = ""
    for line in split_lines(text):
        raw = line.rstrip()
        stripped = raw.strip()
        if not stripped:
            continue
        m_sec = re.match(r"^\s*\[([^\]]+)\]\s*$", stripped)
        if m_sec:
            current_section = m_sec.group(1).strip().lower()
            continue
        if current_section not in ("characters",):
            continue
        tail = ""
        content = stripped
        idx_semic = content.rfind(";")
        if idx_semic >= 0 and idx_semic > 0:
            tail = content[idx_semic:]
            content = content[:idx_semic].strip()
        is_commented = content.startswith(";")
        if is_commented:
            # Lineas completamente comentadas (;Nombre) se ignoran
            continue
        content_clean = content.lstrip(";").strip()
        first = content_clean.split(",")[0].strip().lower()
        es_empty = not first or first in ("empty", "randomselect")
        if es_empty:
            result.append(CharMgrEntry(
                name=first or "empty", path="", order=1,
                commented=is_commented, raw=raw, tail=tail,
                is_empty=True,
            ))
            continue
        parts = [p.strip() for p in content_clean.split(",")]
        first_val = parts[0]
        is_path_line = ".def" in first_val.lower() or "/" in first_val or "\\" in first_val
        if is_path_line:
            char_path = first_val
            if char_path.lower().startswith("chars/") or char_path.lower().startswith("chars\\"):
                char_path = char_path[6:]
            name = Path(char_path).stem
        else:
            name = first_val
            char_path = ""
        order = 1
        stage = ""
        hidden: int | None = None
        for p in parts[1:]:
            pl = p.lower()
            if "order" in pl and "=" in pl:
                try:
                    order = int(p.split("=", 1)[1].strip())
                except ValueError:
                    pass
            elif "hidden" in pl and "=" in pl:
                try:
                    hidden = int(p.split("=", 1)[1].strip().split()[0])
                except ValueError:
                    pass
            elif p and not stage:
                stage = p
        result.append(CharMgrEntry(
            name=name, path=char_path, stage=stage, order=order,
            commented=is_commented, raw=raw, tail=tail,
            hidden=hidden,
        ))
    return result


def _build_char_mgr_line(entry: CharMgrEntry) -> str:
    """Construye la linea de texto para un CharMgrEntry."""
    if entry.is_empty:
        # Para empty/randomselect, preservar raw original o generar palabra clave
        rawl = entry.raw.strip().lower()
        if rawl.startswith("empty") or rawl.startswith("randomselect") or entry.raw.strip().startswith(";"):
            line = entry.raw
        elif entry.name.lower() == "randomselect":
            line = "randomselect"
        else:
            line = "empty"
        return line
    first = entry.path if entry.path else entry.name
    parts = [first, entry.stage, f" order = {entry.order}"]
    if entry.hidden is not None:
        parts.append(f" hidden = {entry.hidden}")
    line = ",".join(parts)
    if entry.commented:
        line = "; " + line
    if entry.tail:
        line += entry.tail
    return line


def write_select_def_chars(path: Path, entries: list[CharMgrEntry]) -> bool:
    """Reescribe solo la seccion [Characters] de select.def con los datos actualizados."""
    if not path:
        return False
    raw_bytes = path.read_bytes()
    text, encoding, line_ending = decode_with_encoding(raw_bytes)
    if text and text[0] == "\ufeff":
        text = text[1:]
    current_section = ""
    out_lines: list[str] = []
    char_idx = 0
    for line in split_lines(text):
        raw = line.rstrip()
        stripped = raw.strip()
        m_sec = re.match(r"^\s*\[([^\]]+)\]\s*$", stripped) if stripped else None
        if m_sec:
            current_section = m_sec.group(1).strip().lower()
            out_lines.append(raw)
            continue
        if current_section == "characters" and stripped:
            # Saltar lineas comentadas (no consumen entrada), preservar raw
            if stripped.startswith(";"):
                out_lines.append(raw)
                continue
            if char_idx < len(entries):
                new_line = _build_char_mgr_line(entries[char_idx])
                out_lines.append(new_line)
                char_idx += 1
                continue
            # Saltar lineas de characters que sobran (entries fueron eliminados)
            continue
        # Preservar todas las lineas fuera de [Characters]
        out_lines.append(raw)
    # Agregar personajes que sobren al final de [Characters]
    if char_idx < len(entries):
        # Encontrar el indice de la seccion [Characters] y el inicio de la siguiente
        chars_start = -1
        next_section = len(out_lines)
        for i, ln in enumerate(out_lines):
            stripped_ln = ln.strip().lower()
            if stripped_ln == "[characters]":
                chars_start = i
            elif stripped_ln.startswith("[") and i > chars_start >= 0:
                next_section = i
                break
        # Insertar justo despues de la ultima linea no-vacia de [Characters]
        insert_at = next_section
        for j in range(next_section - 1, chars_start, -1):
            if out_lines[j].strip():
                insert_at = j + 1
                break
        for i in range(char_idx, len(entries)):
            out_lines.insert(insert_at, _build_char_mgr_line(entries[i]))
            insert_at += 1
    return save_lines(path, out_lines, text, encoding, line_ending, expected=raw_bytes)
