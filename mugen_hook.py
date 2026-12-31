from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from safe_write import save_lines
from scanner import decode_with_encoding, read_text_with_encoding

_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*(?:;.*)?$")
_KV_RE = re.compile(r"^\s*(\w[\w.]*)\s*=\s*(.*?)\s*$")

# Una linea de soundAnn.dat: "row col group index p2Group p2Index ;Name"
# Mode 0: row col group index p2Group p2Index ;Name
_ANN_LINE_RE_M0 = re.compile(
    r"^\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)(?:\s*;\s*(.*))?\s*$"
)
# Mode 1: charId group index p2Group p2Index ;Name
_ANN_LINE_RE_M1 = re.compile(
    r"^\s*(\d+)\s+(\d+)\s+(\d+)\s+(\d+)\s+(\d+)(?:\s*;\s*(.*))?\s*$"
)


@dataclass
class SoundAnnEntry:
    """Una entrada de soundAnn.dat.
    Para mode 0: row/col son fila/columna.
    Para mode 1: row es el char_id, col se deja en 0."""
    row: int
    col: int
    group: int
    index: int
    p2_group: int
    p2_index: int
    name: str = ""


def find_mugenhook(mugen_root: Path) -> Optional[Path]:
    """Busca mugenhook.ini en la raiz del M.U.G.E.N."""
    p = mugen_root / "mugenhook.ini"
    return p if p.is_file() else None


def find_sound_ann(mugen_root: Path) -> Optional[Path]:
    """Busca cfg/soundAnn.dat en el M.U.G.E.N."""
    p = mugen_root / "cfg" / "soundAnn.dat"
    return p if p.is_file() else None


def parse_mugenhook(path: Path) -> dict[str, list[tuple[str, str, str]]]:
    """Parsea mugenhook.ini y devuelve {seccion: [(clave, valor, descripcion), ...]}.

    La descripcion son las lineas de comentario (;) que anteceden a cada
    parametro, unidas con un espacio."""
    result: dict[str, list[tuple[str, str, str]]] = {}
    if not path or not path.is_file():
        return result
    text, _enc, _le = read_text_with_encoding(path)
    current_section = ""
    pending_comment: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        # Cabecera de seccion
        m_sec = _SECTION_RE.match(stripped)
        if m_sec:
            current_section = m_sec.group(1).strip()
            pending_comment.clear()
            continue
        if not current_section:
            continue
        # Linea de comentario
        if stripped.startswith(";"):
            comment_text = stripped.lstrip(";").strip()
            if comment_text:
                pending_comment.append(comment_text)
            continue
        # Linea clave=valor (quitar inline comment)
        idx = stripped.find(";")
        line_no_comment = stripped[:idx] if idx >= 0 else stripped
        m_kv = _KV_RE.match(line_no_comment)
        if m_kv:
            key = m_kv.group(1).strip()
            value = m_kv.group(2).strip()
            desc = "  ".join(pending_comment) if pending_comment else ""
            result.setdefault(current_section, []).append((key, value, desc))
        pending_comment.clear()
    return result


def parse_sound_ann(path: Path, mode: int = 0) -> list[SoundAnnEntry]:
    """Parsea cfg/soundAnn.dat y devuelve una lista de entradas.

    mode 0 (iCursorTableOperationType = 0):
      row col group index p2Group p2Index ;Character Name
    mode 1 (iCursorTableOperationType = 1):
      charId group index p2Group p2Index ;Character Name
    """
    result: list[SoundAnnEntry] = []
    if not path or not path.is_file():
        return result
    text, _enc, _le = read_text_with_encoding(path)
    line_re = _ANN_LINE_RE_M1 if mode == 1 else _ANN_LINE_RE_M0
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(";"):
            continue
        m = line_re.match(stripped)
        if m:
            if mode == 1:
                result.append(SoundAnnEntry(
                    row=int(m.group(1)),  # charId
                    col=0,
                    group=int(m.group(2)),
                    index=int(m.group(3)),
                    p2_group=int(m.group(4)),
                    p2_index=int(m.group(5)),
                    name=m.group(6) or "",
                ))
            else:
                result.append(SoundAnnEntry(
                    row=int(m.group(1)),
                    col=int(m.group(2)),
                    group=int(m.group(3)),
                    index=int(m.group(4)),
                    p2_group=int(m.group(5)),
                    p2_index=int(m.group(6)),
                    name=m.group(7) or "",
                ))
    return result


# ---------------------------------------------------------------------------
# animatedPortraits.dat
# ---------------------------------------------------------------------------

@dataclass
class AnimPortraitEntry:
    rowcol: int       # Row (mode 0) o CharID (mode 1)
    col: int          # solo para mode 0, 0 para mode 1
    animation: int
    alt_anim_p2: int
    select_anim: int
    alt_select_anim_p2: int
    filename: str
    scale_x: float    # 0.0 si no presente
    scale_y: float    # 0.0 si no presente


def find_animated_portraits(mugen_root: Path) -> Optional[Path]:
    """Busca cfg/animatedPortraits.dat en el M.U.G.E.N."""
    p = mugen_root / "cfg" / "animatedPortraits.dat"
    return p if p.is_file() else None


def parse_animated_portraits(path: Path, mode: int = 0) -> list[AnimPortraitEntry]:
    """Parsea cfg/animatedPortraits.dat.
    mode 0: row col anim altAnimP2 selAnim altSelAnimP2 file [scaleX scaleY]
    mode 1: charId anim altAnimP2 selAnim altSelAnimP2 file [scaleX scaleY]"""
    result: list[AnimPortraitEntry] = []
    if not path or not path.is_file():
        return result
    text, _enc, _le = read_text_with_encoding(path)
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(";"):
            continue
        parts = stripped.split()
        if mode == 1:
            if len(parts) < 6:
                continue
            rowcol = int(parts[0])
            col = 0
            anim = int(parts[1])
            alt_p2 = int(parts[2])
            sel_anim = int(parts[3])
            alt_sel = int(parts[4])
            filename = parts[5]
            sx = float(parts[6]) if len(parts) > 6 else 0.0
            sy = float(parts[7]) if len(parts) > 7 else 0.0
        else:
            if len(parts) < 7:
                continue
            rowcol = int(parts[0])
            col = int(parts[1])
            anim = int(parts[2])
            alt_p2 = int(parts[3])
            sel_anim = int(parts[4])
            alt_sel = int(parts[5])
            filename = parts[6]
            sx = float(parts[7]) if len(parts) > 7 else 0.0
            sy = float(parts[8]) if len(parts) > 8 else 0.0
        result.append(AnimPortraitEntry(
            rowcol=rowcol, col=col,
            animation=anim, alt_anim_p2=alt_p2,
            select_anim=sel_anim, alt_select_anim_p2=alt_sel,
            filename=filename,
            scale_x=sx, scale_y=sy,
        ))
    return result


def write_animated_portraits(path: Path, entries: list[AnimPortraitEntry], mode: int) -> bool:
    """Escribe animatedPortraits.dat preservando comentarios."""
    raw_bytes = path.read_bytes()
    original, encoding, line_ending = decode_with_encoding(raw_bytes)
    lines: list[str] = []
    for line in original.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(";"):
            lines.append(line)
    for e in entries:
        if mode == 1:
            parts = [str(e.rowcol), str(e.animation), str(e.alt_anim_p2),
                     str(e.select_anim), str(e.alt_select_anim_p2), e.filename]
        else:
            parts = [str(e.rowcol), str(e.col), str(e.animation), str(e.alt_anim_p2),
                     str(e.select_anim), str(e.alt_select_anim_p2), e.filename]
        if e.scale_x or e.scale_y:
            parts.append(str(e.scale_x).replace(".0", "") if str(e.scale_x).endswith(".0") else str(e.scale_x))
            parts.append(str(e.scale_y).replace(".0", "") if str(e.scale_y).endswith(".0") else str(e.scale_y))
        lines.append(" ".join(parts))
    return save_lines(path, lines, original, encoding, line_ending, expected=raw_bytes)


# ---------------------------------------------------------------------------
# variations.dat
# ---------------------------------------------------------------------------

@dataclass
class VariationEntry:
    row: int
    col: int
    vari_count: int       # numero de variaciones (c)
    next_ids: list[int]   # IDs siguientes (d[c range])
    comment: str = ""     # linea de comentario (sin el ;)


def find_variations(mugen_root: Path) -> Optional[Path]:
    """Busca cfg/variations.dat en el M.U.G.E.N."""
    p = mugen_root / "cfg" / "variations.dat"
    return p if p.is_file() else None


def parse_variations(path: Path) -> list[VariationEntry]:
    """Parsea cfg/variations.dat.
    Formato: ;comment\nrow col numVariations nextId1 nextId2 ..."""
    result: list[VariationEntry] = []
    if not path or not path.is_file():
        return result
    text, _enc, _le = read_text_with_encoding(path)
    pending_comment = ""
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(";"):
            pending_comment = stripped.lstrip(";").strip()
            continue
        parts = stripped.split()
        if len(parts) < 3:
            continue
        row = int(parts[0])
        col = int(parts[1])
        vc = int(parts[2])
        nids = [int(x) for x in parts[3:]]
        result.append(VariationEntry(
            row=row, col=col, vari_count=vc, next_ids=nids,
            comment=pending_comment,
        ))
        pending_comment = ""
    return result


def write_variations(path: Path, entries: list[VariationEntry]) -> bool:
    """Escribe variations.dat. Por cada entrada: ;comment (si existe) + datos."""
    raw_bytes = path.read_bytes()
    original, encoding, line_ending = decode_with_encoding(raw_bytes)
    out: list[str] = []
    for e in entries:
        if e.comment:
            out.append(f"; {e.comment}")
        parts = [str(e.row), str(e.col), str(e.vari_count)] + [str(x) for x in e.next_ids]
        out.append(" ".join(parts))
    return save_lines(path, out, original, encoding, line_ending, expected=raw_bytes)
