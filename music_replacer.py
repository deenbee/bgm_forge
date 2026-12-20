"""Reescritura inteligente del bloque [Music] de un .def.

Reglas:
- Si el .def no tiene bloque [Music] → se crea al final con las claves indicadas.
- Si la ruta de audio coincide con la actual → no se reescribe esa línea.
- Si volumen/loopstart/loopend coinciden con los actuales → no se reescriben.
- Si el .def no tiene una clave y queremos añadirla → se añade al final del bloque.
- Se preserva codificación, comentarios (;) y line-ending originales.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from backup import ensure_backup
from scanner import StageMusic, read_text_with_encoding
from config import BACKUP_ROOT


# ---------------------------------------------------------------------------
# Config y resultados
# ---------------------------------------------------------------------------

@dataclass
class ApplyConfig:
    """Configuracion a aplicar a un .def. None = no cambiar ese campo."""
    audio_path: Optional[str] = None
    volume: Optional[int] = None
    loopstart: Optional[int | str] = None  # "" para escribir vacio
    loopend: Optional[int | str] = None     # "" para escribir vacio
    loopend_is_eof: bool = True  # Si True, escribe -1 (fin de archivo)

    def has_any(self) -> bool:
        return any([
            self.audio_path is not None,
            self.volume is not None,
            self.loopstart is not None,
            self.loopend is not None,
        ])


@dataclass
class ApplyResult:
    status: str                            # "applied" | "already_applied" | "error"
    fields_changed: list[str] = field(default_factory=list)
    created_block: bool = False
    message: str = ""


# ---------------------------------------------------------------------------
# Diff: ¿qué hay que reescribir?
# ---------------------------------------------------------------------------

def compute_fields_to_write(current: StageMusic, target: ApplyConfig) -> list[str]:
    """Devuelve la lista de claves que SI hay que escribir en el .def."""
    fields: list[str] = []

    if target.audio_path is not None:
        cur = (current.bgmusic or "").strip()
        new = target.audio_path.strip()
        if cur != new:
            fields.append("bgmusic")

    if target.volume is not None:
        if current.bgmvolume != target.volume:
            fields.append("bgmvolume")

    if target.loopstart is not None:
        if target.loopstart == "":
            if current.bgmloopstart is not None:
                fields.append("bgmloopstart")
        else:
            if current.bgmloopstart != target.loopstart:
                fields.append("bgmloopstart")

    if target.loopend is not None:
        if target.loopend == "":
            if current.bgmloopend is not None:
                fields.append("bgmloopend")
        else:
            target_le = -1 if target.loopend_is_eof else target.loopend
            if current.bgmloopend != target_le:
                fields.append("bgmloopend")

    return fields


# ---------------------------------------------------------------------------
# Reescritura del bloque [Music]
# ---------------------------------------------------------------------------

# Regex para encontrar la seccion [Music] (case-insensitive) hasta la proxima
# seccion o fin de archivo. Captura la linea de inicio y el cuerpo.
_SECTION_RE = re.compile(
    r"(?im)^[ \t]*\[Music\][ \t]*$\n?(.*?)(?=^[ \t]*\[[^\]]+\][ \t]*$|\Z)",
    re.DOTALL | re.MULTILINE,
)
# Regex para encontrar lineas tipo "clave = valor" (acepta espacios, tabuladores)
_KV_RE = re.compile(
    r"^([ \t]*)("
    r"bgmusic|bgmvolume|bgmloopstart|bgmloopend"
    r")([ \t]*=[ \t]*)(.*?)([ \t]*(?:;.*)?)$",
    re.IGNORECASE,
)


def _format_value(key: str, target: ApplyConfig) -> str:
    """Formatea el valor a escribir para una clave."""
    if key == "bgmusic":
        return target.audio_path or ""
    if key == "bgmvolume":
        return str(int(target.volume))
    if key == "bgmloopstart":
        if target.loopstart is None:
            return ""
        if target.loopstart == "":
            return ""
        return str(int(target.loopstart))
    if key == "bgmloopend":
        if target.loopend is None:
            return ""
        if target.loopend == "":
            return ""
        if target.loopend_is_eof:
            return "-1"
        return str(int(target.loopend))
    raise ValueError(f"Clave desconocida: {key}")


def _rewrite_music_block_body(body: str, target: ApplyConfig, fields: list[str]) -> str:
    """Reescribe solo las claves indicadas dentro del cuerpo del bloque [Music].
    Si una clave no existe en el cuerpo, se anade al final."""
    lines = body.splitlines(keepends=True)
    # Si el body no termina con \n, lo añadimos al final al reconstruir
    trailing_nl = "\n" if body.endswith("\n") else ""

    field_set = set(fields)
    new_lines: list[str] = []
    keys_written: set[str] = set()

    for line in lines:
        m = _KV_RE.match(line)
        if m:
            indent, key, sep, _value, tail = m.groups()
            key_lower = key.lower()
            if key_lower in field_set:
                val = _format_value(key_lower, target)
                new_line = f"{indent}{key}{sep}{val}{tail}"
                if not new_line.endswith("\n"):
                    new_line += "\n"
                new_lines.append(new_line)
                keys_written.add(key_lower)
            else:
                new_lines.append(line)
        else:
            new_lines.append(line)

    # Anadir claves pendientes que no estaban en el cuerpo original
    missing = [k for k in fields if k not in keys_written]
    if missing:
        indent = ""
        for ln in lines:
            mm = _KV_RE.match(ln)
            if mm:
                indent = mm.group(1)
                break
        for k in missing:
            val = _format_value(k, target)
            new_lines.append(f"{indent}{k} = {val}\n")

    result = "".join(new_lines)
    if trailing_nl and not result.endswith("\n"):
        result += "\n"
    return result


def _build_music_block(target: ApplyConfig, fields: list[str], line_ending: str) -> str:
    """Construye un bloque [Music] nuevo desde cero con las claves indicadas."""
    nl = "\r\n" if line_ending == "\r\n" else "\n"
    lines = ["[Music]" + nl]
    for k in fields:
        val = _format_value(k, target)
        lines.append(f"{k} = {val}{nl}")
    return "".join(lines)


def rewrite_def(def_path: Path, target: ApplyConfig, fields: list[str]) -> bool:
    """Reescribe el .def con los campos indicados en `fields`.
    Si el .def no tiene [Music], lo crea al final.
    Devuelve True si se creo el bloque, False si ya existia.
    """
    text, encoding, line_ending = read_text_with_encoding(def_path)
    # Normalizar a \n para regex, restaurar al final
    text_norm = text.replace("\r\n", "\n").replace("\r", "\n")

    m = _SECTION_RE.search(text_norm)
    created_block = False

    if m:
        body = m.group(1)
        new_body = _rewrite_music_block_body(body, target, fields)
        new_text = text_norm[: m.start(1)] + new_body + text_norm[m.end(1):]
    else:
        # No hay bloque [Music]: lo creamos al final
        block_str = _build_music_block(target, fields, "\n")
        if text_norm and not text_norm.endswith("\n"):
            text_norm += "\n"
        elif text_norm and not text_norm.endswith("\n\n"):
            text_norm += "\n"
        new_text = text_norm + block_str
        created_block = True

    # Restaurar line-ending
    if line_ending == "\r\n":
        new_text = new_text.replace("\n", "\r\n")

    def_path.write_text(new_text, encoding=encoding, newline="")
    return created_block


# ---------------------------------------------------------------------------
# API principal
# ---------------------------------------------------------------------------

def apply_to_def(
    def_path: Path,
    target: ApplyConfig,
    do_backup: bool = True,
    backup_root: Optional[Path] = None,
    mugen_root: Optional[Path] = None,
) -> ApplyResult:
    """Aplica target a un solo .def, con backup previo si do_backup=True.
    Si el .def no tiene bloque [Music], lo crea."""
    if not target.has_any():
        return ApplyResult(status="error", message="Configuracion vacia.")

    # 1) Backup
    if do_backup:
        br = backup_root if backup_root is not None else BACKUP_ROOT
        try:
            ensure_backup(def_path, br, mugen_root)
        except OSError as e:
            return ApplyResult(status="error", message=f"Error creando backup: {e}")

    # 2) Releer estado actual
    from scanner import parse_music_block
    try:
        music, has_block, _enc, _le, _err = parse_music_block(def_path)
    except Exception as e:
        return ApplyResult(status="error", message=f"Error leyendo .def: {e}")

    # 3) Diff (funciona igual con o sin bloque previo)
    fields = compute_fields_to_write(music, target)
    if not fields:
        return ApplyResult(
            status="already_applied",
            message="Ya tiene esta configuracion aplicada.",
        )

    # 4) Reescritura (crea el bloque si no existe)
    try:
        created = rewrite_def(def_path, target, fields)
    except Exception as e:
        return ApplyResult(status="error", message=f"Error reescribiendo: {e}")

    return ApplyResult(
        status="applied",
        fields_changed=fields,
        created_block=created,
        message=(
            f"Bloque [Music] creado con: {', '.join(fields)}"
            if created
            else f"Modificadas: {', '.join(fields)}"
        ),
    )


def apply_to_many(
    def_paths: list[Path],
    target: ApplyConfig,
    do_backup: bool = True,
    backup_root: Optional[Path] = None,
    mugen_root: Optional[Path] = None,
) -> list[tuple[Path, ApplyResult]]:
    """Aplica target a varios .def. Crea backups en una pasada."""
    br = backup_root if backup_root is not None else BACKUP_ROOT
    if do_backup:
        for p in def_paths:
            try:
                ensure_backup(p, br, mugen_root)
            except OSError as e:
                results = [(p, ApplyResult(status="error", message=f"Backup: {e}"))]
                results.extend(
                    (other, apply_to_def(other, target, do_backup=False,
                                          backup_root=br, mugen_root=mugen_root))
                    for other in def_paths if other != p
                )
                return results

    return [
        (p, apply_to_def(p, target, do_backup=False,
                         backup_root=br, mugen_root=mugen_root))
        for p in def_paths
    ]
