"""Reescritura del bloque [Music] de un system.def de MUGEN.

Permite modificar los 4 slots (title, select, vs, victory) con sus 5 campos:
{bgm, bgm.volume, bgm.loop, bgm.loopstart, bgm.loopend}.

Reescribe solo las claves marcadas, preservando el resto del archivo.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from backup import ensure_backup
from config import BACKUP_ROOT
from i18n import I18n
from safe_write import split_lines, write_text
from scanner import decode_with_encoding
from system_def import MUSIC_SLOTS, SOUND_PARAMS, SlotMusic, SystemDefData, parse_system_def


@dataclass
class SystemApplyConfig:
    """Cambios a aplicar al system.def. Slot -> {campo: valor}."""
    changes: dict[str, dict[str, str]] = field(default_factory=dict)
    sound_changes: dict[str, tuple[str, bool]] = field(default_factory=dict)
    # Estructura: {"title": {"bgm": "sound/x.ogg", "volume": "100", ...}, ...}

    def has_any(self) -> bool:
        return any(bool(c) for c in self.changes.values()) or bool(self.sound_changes)


@dataclass
class SystemApplyResult:
    status: str  # "applied" | "already_applied" | "error"
    changes_made: list[str] = field(default_factory=list)  # ["title.bgm", "select.volume"]
    message: str = ""


# Regex para encontrar la seccion [Music] (case-insensitive)
_SECTION_RE = re.compile(
    r"(?im)^[ \t]*\[Music\][ \t]*$\n?(.*?)(?=^[ \t]*\[[^\]]+\][ \t]*$|\Z)",
    re.DOTALL | re.MULTILINE,
)
# Regex para lineas tipo "title.bgm.volume = 100" o "title.bgm = sound/x.ogg"
_KV_RE = re.compile(
    r"^([ \t]*)("
    r"title\.bgm|select\.bgm|vs\.bgm|victory\.bgm|"
    r"title\.bgm\.volume|select\.bgm\.volume|vs\.bgm\.volume|victory\.bgm\.volume|"
    r"title\.bgm\.loop|select\.bgm\.loop|vs\.bgm\.loop|victory\.bgm\.loop|"
    r"title\.bgm\.loopstart|select\.bgm\.loopstart|vs\.bgm\.loopstart|victory\.bgm\.loopstart|"
    r"title\.bgm\.loopend|select\.bgm\.loopend|vs\.bgm\.loopend|victory\.bgm\.loopend"
    r")([ \t]*=[ \t]*)(.*?)([ \t]*(?:;.*)?)$",
    re.IGNORECASE,
)
# Regex para lineas de parametros de sonido: "cursor.move.snd = 100,0"
_SOUND_KV_RE = re.compile(
    r"^([ \t]*;?[ \t]*)("
    + "|".join(re.escape(k) for k in SOUND_PARAMS)
    + r")([ \t]*=[ \t]*)(.*?)([ \t]*(?:;.*)?)$",
    re.IGNORECASE,
)
# Regex para detectar secciones
_SECTION_RE_SIMPLE = re.compile(r"^\s*\[([^\]]+)\]\s*$")


def _format_value(slot: str, field_name: str, value: str) -> str:
    """Formatea el valor a escribir para una clave completa."""
    if field_name == "bgm":
        return value
    if field_name == "loopend" and value == "-1":
        return "-1"
    return value


def _rewrite_music_block(body: str, cfg: SystemApplyConfig) -> tuple[str, list[str]]:
    """Reescribe las claves indicadas en el cuerpo del bloque [Music].
    Devuelve (nuevo_body, cambios_realizados)."""
    lines = split_lines(body, keepends=True)
    trailing_nl = "\n" if body.endswith("\n") else ""

    changes_made: list[str] = []
    new_lines: list[str] = []
    keys_written: set[tuple[str, str]] = set()

    # Construir el set de claves a escribir: {(slot, field): value}
    to_write: dict[tuple[str, str], str] = {}
    for slot, fields in cfg.changes.items():
        for field_name, value in fields.items():
            key = field_name.lower()
            if key != "bgm":
                key = "bgm." + key
            to_write[(slot.lower(), key)] = str(value)

    for line in lines:
        m = _KV_RE.match(line)
        if m:
            indent, key, sep, _value, tail = m.groups()
            key_lower = key.lower()
            # Parsear slot y field
            if ".bgm." in key_lower:
                slot, field_name = key_lower.rsplit(".bgm.", 1)
                full_key = (slot, "bgm." + field_name)
            else:
                # key es tipo "title.bgm" o "select.bgm"
                if key_lower.endswith(".bgm"):
                    slot = key_lower[:-4]  # "title"
                    full_key = (slot, "bgm")
                    field_name = "bgm"
                else:
                    new_lines.append(line)
                    continue

            if full_key in to_write:
                new_val = to_write[full_key]
                if field_name == "loopend" and new_val == "-1":
                    new_val = "-1"
                formatted = _format_value(slot, field_name, new_val)
                new_line = f"{indent}{key}{sep}{formatted}{tail}"
                if not new_line.endswith("\n"):
                    new_line += "\n"
                new_lines.append(new_line)
                keys_written.add(full_key)
                changes_made.append(key_lower)
            else:
                new_lines.append(line)
        else:
            new_lines.append(line)

    # Anadir claves pendientes que no estaban en el cuerpo original
    missing = [k for k in to_write.keys() if k not in keys_written]
    if missing:
        indent = ""
        for ln in lines:
            mm = _KV_RE.match(ln)
            if mm:
                indent = mm.group(1)
                break
        for slot, field_name in missing:
            value = to_write[(slot, field_name)]
            if field_name == "bgm":
                full_key_name = f"{slot}.bgm"
            else:
                full_key_name = f"{slot}.bgm.{field_name}"
            formatted = _format_value(slot, field_name, value)
            new_lines.append(f"{indent}{full_key_name} = {formatted}\n")
            changes_made.append(full_key_name)

    result = "".join(new_lines)
    if trailing_nl and not result.endswith("\n"):
        result += "\n"
    return result, changes_made


def _rewrite_sound_params(text: str, cfg: SystemApplyConfig) -> tuple[str, list[str]]:
    """Reescribe lineas de parametros de sonido en todo el texto.
    cfg.sound_changes tiene uid = 'seccion|clave' -> (nuevo_valor, comentado)."""
    if not cfg.sound_changes:
        return text, []
    changes_made: list[str] = []
    lines = split_lines(text, keepends=True)
    new_lines: list[str] = []
    current_section = ""
    for line in lines:
        m_sec = _SECTION_RE_SIMPLE.match(line)
        if m_sec:
            current_section = m_sec.group(1).strip()
            new_lines.append(line)
            continue
        m = _SOUND_KV_RE.match(line)
        if m:
            indent, key, sep, _val, tail = m.groups()
            k = key.lower()
            uid = f"{current_section}|{k}"
            if uid in cfg.sound_changes:
                new_val, commented = cfg.sound_changes[uid]
                clean_indent = indent.lstrip(";").lstrip()
                prefix = ";" if commented else ""
                new_line = f"{clean_indent}{prefix}{key}{sep}{new_val}{tail}"
                if not new_line.endswith("\n"):
                    new_line += "\n"
                new_lines.append(new_line)
                changes_made.append(uid)
            else:
                new_lines.append(line)
        else:
            new_lines.append(line)
    return "".join(new_lines), changes_made


def _build_music_block(cfg: SystemApplyConfig, line_ending: str) -> str:
    """Construye un bloque [Music] desde cero con las claves indicadas."""
    nl = "\r\n" if line_ending == "\r\n" else "\n"
    lines = ["[Music]" + nl]
    for slot, fields in cfg.changes.items():
        for field_name, value in fields.items():
            if field_name == "bgm":
                key = f"{slot}.bgm"
            else:
                key = f"{slot}.bgm.{field_name}"
            formatted = _format_value(slot, field_name, str(value))
            lines.append(f"{key} = {formatted}{nl}")
    return "".join(lines)


def apply_to_system_def(
    system_path: Path,
    cfg: SystemApplyConfig,
    do_backup: bool = True,
    backup_root: Optional[Path] = None,
    mugen_root: Optional[Path] = None,
) -> SystemApplyResult:
    """Aplica cfg al system.def. Reescribe lineas de musica en todo el archivo."""
    if not cfg.has_any():
        return SystemApplyResult(status="error", message=I18n.instance().t("apply_empty"))

    if do_backup:
        br = backup_root if backup_root is not None else BACKUP_ROOT
        try:
            ensure_backup(system_path, br, mugen_root)
        except OSError as e:
            return SystemApplyResult(status="error", message=I18n.instance().t("apply_backup_error", e))

    # Releer estado actual
    current = parse_system_def(system_path)
    if current.parse_error and not any(not s.is_empty for s in current.slots.values()):
        return SystemApplyResult(
            status="error",
            message=I18n.instance().t("system_parse_error", current.parse_error),
        )

    # Diff: comparar con lo nuevo
    all_changes: list[str] = []
    for slot, fields in cfg.changes.items():
        cur_slot = current.get(slot)
        for field_name, new_val in fields.items():
            new_val_str = str(new_val)
            cur_val = getattr(cur_slot, field_name, None)
            cur_val_str = "" if cur_val is None else str(cur_val)
            if cur_val_str != new_val_str:
                if field_name == "bgm":
                    all_changes.append(f"{slot}.bgm")
                else:
                    all_changes.append(f"{slot}.bgm.{field_name}")
    for uid, (new_val, new_cmt) in cfg.sound_changes.items():
        target_section, target_key = uid.split("|", 1)
        cur_val = ""
        cur_cmt = False
        for sec, key, val, cmt in current.sound_params:
            if sec == target_section and key == target_key:
                cur_val = val
                cur_cmt = cmt
                break
        if cur_val != new_val or cur_cmt != new_cmt:
            all_changes.append(uid)

    if not all_changes:
        return SystemApplyResult(
            status="already_applied",
            message=I18n.instance().t("apply_already"),
        )

    # Reescribir linea por linea en todo el archivo (sin crear bloque [Music])
    try:
        raw = system_path.read_bytes()
        text, encoding, line_ending = decode_with_encoding(raw)
        text_norm = text.replace("\r\n", "\n").replace("\r", "\n")

        new_text, music_changes = _rewrite_system_music_lines(text_norm, cfg)
        new_text, snd_changes = _rewrite_sound_params(new_text, cfg)
        all_changes.extend(snd_changes)

        if line_ending == "\r\n":
            new_text = new_text.replace("\n", "\r\n")

        write_text(system_path, new_text, encoding, expected=raw)
    except Exception as e:
        return SystemApplyResult(status="error", message=I18n.instance().t("apply_write_error", e))

    return SystemApplyResult(
        status="applied",
        changes_made=all_changes,
        message=I18n.instance().t("apply_changed", ", ".join(all_changes)),
    )


def _rewrite_system_music_lines(text: str, cfg: SystemApplyConfig) -> tuple[str, list[str]]:
    """Reescribe lineas de musica (slot.bgm, slot.bgm.volume, etc.) en todo el texto.
    Busca todas las lineas coincidentes y las reemplaza.
    Si una clave no existe en el texto, la agrega al final de su seccion."""
    from system_def import MUSIC_SLOTS as _SLOTS
    lines = split_lines(text, keepends=True)
    new_lines: list[str] = []
    changes_made: list[str] = []

    # Keys a escribir: {(slot_lower, field_lower): value}
    to_write: dict[tuple[str, str], str] = {}
    for slot, fields in cfg.changes.items():
        for field_name, value in fields.items():
            key = field_name.lower()
            if key != "bgm":
                key = "bgm." + key
            to_write[(slot.lower(), key)] = str(value)

    written_keys: set[tuple[str, str]] = set()

    # Regex para lineas como "title.bgm = path" o "title.bgm.volume = 100"
    _MUSIC_KV = re.compile(
        r"^( *)((?:" + "|".join(_SLOTS) + r")\.bgm(?:\.\w+)?)( *=[ \t]*)(.*?)([ \t]*(?:;.*)?)$",
        re.IGNORECASE,
    )

    for line in lines:
        m = _MUSIC_KV.match(line)
        if m:
            indent, full_key, sep, _value, tail = m.groups()
            fk = full_key.lower()
            # Parsear (slot, field) del full_key
            if ".bgm." in fk:
                slot, field_part = fk.rsplit(".bgm.", 1)
                lookup = (slot, "bgm." + field_part)
            else:
                # "title.bgm"
                slot = fk.replace(".bgm", "")
                lookup = (slot, "bgm")

            if lookup in to_write:
                new_val = to_write[lookup]
                if ".bgm." in fk and field_part == "loopend" and new_val == "-1":
                    new_val = "-1"
                new_lines.append(f"{indent}{full_key}{sep}{new_val}{tail}\n")
                written_keys.add(lookup)
                changes_made.append(full_key)
            else:
                new_lines.append(line)
        else:
            new_lines.append(line)

    # Anadir claves pendientes al final de la ultima linea no-vacia
    missing = [k for k in to_write.keys() if k not in written_keys]
    if missing:
        # Buscar linea de seccion para insertar
        insert_at = len(new_lines)
        for i in range(len(new_lines) - 1, -1, -1):
            if new_lines[i].strip():
                insert_at = i + 1
                break
        for slot, field_key in missing:
            if field_key == "bgm":
                full_key = f"{slot}.bgm"
            else:
                full_key = f"{slot}.{field_key}"
            new_lines.insert(insert_at, f"{full_key} = {to_write[(slot, field_key)]}\n")
            changes_made.append(full_key)

    return "".join(new_lines), changes_made
