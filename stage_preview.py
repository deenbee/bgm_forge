"""Composición estática de escenarios M.U.G.E.N.

No pretende ser un intérprete del motor: dibuja las capas estáticas más
comunes de [BGDef]/[BG n] para dar una referencia visual rápida.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from scanner import read_text_with_encoding
from sff_preview import get_sff_sprite


@dataclass
class BackgroundLayer:
    group: int
    item: int
    start_x: float = 0.0
    start_y: float = 0.0
    delta_x: float = 1.0
    delta_y: float = 1.0
    xscale: float = 1.0
    yscale: float = 1.0
    layerno: int = 0
    trans: str = ""
    alpha: int = 255
    tile_x: int = 0
    tile_y: int = 0


@dataclass
class StageComposition:
    image: Image.Image
    layers: int
    skipped: int
    width: int
    height: int
    reason: str = ""


_SECTION = re.compile(r"^\s*\[([^]]+)\]\s*$")
_composition_cache: dict[tuple[str, int, int, int], StageComposition | None] = {}


def _number(value: str, default: float = 0.0) -> float:
    try:
        return float(value.strip().split(",")[0])
    except (AttributeError, ValueError):
        return default


def _pair(value: str, default: tuple[float, float]) -> tuple[float, float]:
    parts = [p.strip() for p in value.split(",", 1)]
    if len(parts) != 2:
        return default
    return _number(parts[0], default[0]), _number(parts[1], default[1])


def _int(value: str, default: int = 0) -> int:
    try:
        return int(float(value.strip().split(",")[0]))
    except (AttributeError, ValueError):
        return default


def _parse_stage(path: Path) -> tuple[str | None, list[BackgroundLayer], tuple[int, int]]:
    text, _, _ = read_text_with_encoding(path)
    section = ""
    values: dict[str, str] = {}
    bgdef: dict[str, str] = {}
    layers: list[BackgroundLayer] = []

    def flush() -> None:
        nonlocal bgdef
        if section.lower() == "bgdef":
            bgdef = dict(values)
        elif re.match(r"^bg(?:\s|$)", section, re.IGNORECASE):
            spr = values.get("spriteno")
            if not spr or "," not in spr or values.get("type", "normal").lower() not in ("normal", "norm"):
                return
            g, i = _pair(spr, (0, 0))
            sx, sy = _pair(values.get("start", "0,0"), (0, 0))
            dx, dy = _pair(values.get("delta", "1,1"), (1, 1))
            xs, ys = _pair(values.get("xscale", "1,1"), (1, 1))
            tx, ty = _pair(values.get("tile", "0,0"), (0, 0))
            trans = values.get("trans", "").lower()
            alpha = 255
            if trans.startswith("add"):
                alpha = 190
            elif trans.startswith("sub"):
                alpha = 140
            layers.append(BackgroundLayer(
                group=int(g), item=int(i), start_x=sx, start_y=sy,
                delta_x=dx, delta_y=dy, xscale=xs, yscale=ys,
                layerno=_int(values.get("layerno", "0")), trans=trans,
                alpha=alpha, tile_x=int(tx), tile_y=int(ty),
            ))

    for line in text.splitlines():
        line = line.split(";", 1)[0].strip()
        if not line:
            continue
        match = _SECTION.match(line)
        if match:
            flush()
            section = match.group(1).strip()
            values = {}
            continue
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip().lower()] = value.strip().strip("\"'")
    flush()

    # [StageInfo] puede declarar la resolución lógica del escenario.
    resolution = (
        _int(values.get("localcoord", "640,480").split(",")[0], 640),
        _int(values.get("localcoord", "640,480").split(",")[-1], 480),
    )
    if resolution == (640, 480):
        m = re.search(r"^\s*localcoord\s*=\s*(\d+)\s*,\s*(\d+)", text, re.MULTILINE | re.IGNORECASE)
        if m:
            resolution = (int(m.group(1)), int(m.group(2)))
    return bgdef.get("spr"), sorted(layers, key=lambda layer: layer.layerno), resolution


def _resolve_sff(def_path: Path, spr: str | None) -> Path | None:
    if not spr:
        return None
    rel = Path(spr.replace("\\", "/"))
    candidates = [def_path.parent / rel, def_path.parent / rel.name]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def compose_stage(
    def_path: Path,
    canvas_size: tuple[int, int] | None = None,
    sff_path: Path | None = None,
) -> StageComposition | None:
    """Compone capas estáticas y devuelve una imagen RGBA en memoria."""
    try:
        stat = def_path.stat()
        cache_key = (str(def_path.resolve()), stat.st_mtime_ns, *(canvas_size or (0, 0)))
        if cache_key in _composition_cache:
            return _composition_cache[cache_key]
    except OSError:
        cache_key = None
    try:
        spr, layers, resolution = _parse_stage(def_path)
    except (OSError, UnicodeError):
        return None
    sff = sff_path if sff_path and sff_path.is_file() else _resolve_sff(def_path, spr)
    if not sff or not layers:
        result = StageComposition(
            Image.new("RGBA", canvas_size or resolution, (18, 18, 24, 255)),
            0, len(layers), *(canvas_size or resolution),
            "No hay capas estáticas interpretables.",
        )
        if cache_key is not None:
            _composition_cache[cache_key] = result
        return result

    width, height = canvas_size or resolution
    result = Image.new("RGBA", (width, height), (18, 18, 24, 255))
    rendered = 0
    skipped = 0
    for layer in layers:
        sprite = get_sff_sprite(sff, layer.group, layer.item)
        if not sprite or not sprite.get("image"):
            skipped += 1
            continue
        image = sprite["image"].convert("RGBA")
        sx = max(0.01, layer.xscale)
        sy = max(0.01, layer.yscale)
        image = image.resize((max(1, round(image.width * sx)), max(1, round(image.height * sy))), Image.Resampling.LANCZOS)
        if layer.alpha < 255:
            alpha = image.getchannel("A").point(lambda p: p * layer.alpha // 255)
            image.putalpha(alpha)

        # Los sprites de fondo suelen usar (0,0) como esquina superior; para
        # elementos pequeños usamos la mitad del viewport como origen visual.
        x = round(layer.start_x * layer.delta_x)
        y = round(layer.start_y * layer.delta_y)
        if image.width < width * 0.8:
            x += width // 2 - image.width // 2
            y += height // 2 - image.height // 2
        for ix in range(max(1, layer.tile_x + 1)):
            for iy in range(max(1, layer.tile_y + 1)):
                result.alpha_composite(image, (x + ix * image.width, y + iy * image.height))
        rendered += 1
    reason = "" if rendered else "No se pudieron extraer las capas del escenario."
    composition = StageComposition(result, rendered, skipped, width, height, reason)
    if cache_key is not None:
        _composition_cache[cache_key] = composition
    return composition
