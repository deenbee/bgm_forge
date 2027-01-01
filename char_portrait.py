"""Foto de un personaje leida de sus ficheros: su .def indica el .sff y del
.sff se saca el sprite del retrato. No necesita Tkinter: se usa en un hilo."""

from __future__ import annotations

import mmap
import re
import struct
from io import BytesIO
from pathlib import Path
from typing import Optional

from PIL import Image

from scanner import read_text_with_encoding
from sff_preview import _decompress_lz5, _decompress_rle5, _decompress_rle8

Sprite = tuple[int, int]
DEFAULT_PORTRAIT: Sprite = (9000, 0)

_cache: dict[tuple, Optional[Image.Image]] = {}


def portrait_sprite(system_def: Optional[Path]) -> Sprite:
    """Sprite que usa la grilla del juego (portrait.spr en [Select Info]).

    Algunos juegos sacan ese retrato de la pantalla (portrait.offset = -5000,-5000)
    y sus ficheros lo traen con colores rotos: ahi se usa el grande, p1.face.spr."""
    if not system_def or not system_def.is_file():
        return DEFAULT_PORTRAIT
    text = read_text_with_encoding(system_def)[0]

    def pair(key: str) -> Optional[Sprite]:
        m = re.search(rf"^[ \t]*{re.escape(key)}[ \t]*=[ \t]*(-?\d+)[ \t]*,[ \t]*(-?\d+)",
                      text, re.IGNORECASE | re.MULTILINE)
        return (int(m.group(1)), int(m.group(2))) if m else None

    offset = pair("portrait.offset")
    if offset and min(offset) <= -1000:
        return pair("p1.face.spr") or (9000, 1)
    return pair("portrait.spr") or DEFAULT_PORTRAIT


def find_char_def(mugen_root: Path, name: str, path: str = "") -> Optional[Path]:
    """.def de una entrada de [Characters]: 'ryu', 'ryu/alt.def' o 'ryu/alt'."""
    chars = mugen_root / "chars"
    rel = (path or name).replace("\\", "/").strip().lstrip("/")
    if not rel or "\0" in rel:
        return None
    options = [chars / rel, mugen_root / rel] if rel.lower().endswith(".def") else []
    options += [chars / rel / f"{Path(rel).name}.def", chars / f"{rel}.def"]
    return next((p for p in options if p.is_file()), None)


def _find_file(char_def: Path, mugen_root: Path, key: str) -> Optional[Path]:
    """Fichero que indica una clave del .def del personaje (sprite, pal1...)."""
    m = re.search(rf'^[ \t]*{key}[ \t]*=[ \t]*"?([^";\r\n]+)',
                  read_text_with_encoding(char_def)[0], re.IGNORECASE | re.MULTILINE)
    if not m:
        return None
    rel = m.group(1).strip().replace("\\", "/")
    for base in (char_def.parent, mugen_root / "data", mugen_root):
        if rel and (base / rel).is_file():
            return base / rel
    return None


def load_portrait(mugen_root: Path, name: str, path: str, sprite: Sprite) -> Optional[Image.Image]:
    """Retrato RGBA del personaje, o None si no se encuentra o no se puede leer."""
    try:
        char_def = find_char_def(mugen_root, name, path)
        sff = _find_file(char_def, mugen_root, "sprite") if char_def else None
        if sff is None:
            return None
        act = _find_file(char_def, mugen_root, "pal1")
        st = sff.stat()
        key = (str(sff), st.st_mtime_ns, st.st_size, str(act), sprite)
        if key not in _cache:
            wanted = list(dict.fromkeys([sprite, DEFAULT_PORTRAIT, (9000, 1), (0, 0)]))
            _cache[key] = read_sprite(sff, wanted, _read_act(act) if act else None)
        return _cache[key]
    except (OSError, ValueError):
        return None


def _read_act(path: Path) -> Optional[bytes]:
    """Paleta .act: 256 colores RGB guardados en orden inverso."""
    data = path.read_bytes()[:768]
    if len(data) < 768:
        return None
    return b"".join(data[i:i + 3] for i in range(765, -1, -3))


def read_sprite(sff: Path, wanted: list[Sprite], char_palette: Optional[bytes] = None) -> Optional[Image.Image]:
    """Primer sprite de wanted que exista y se pueda leer. Usa mmap para no
    cargar entero el .sff, que puede ocupar cientos de MB."""
    with open(sff, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if data[:11] != b"ElecbyteSpr":
            return None
        if data[15] >= 2:
            return _read_v2(data, wanted)
        return _read_v1(data, wanted, char_palette)


def _paletted(pixels: bytes, size: tuple[int, int], palette: Optional[bytes]) -> Optional[Image.Image]:
    """Imagen RGBA con el color 0 transparente, como en el juego."""
    if palette is None or len(pixels) < size[0] * size[1]:
        return None
    img = Image.frombytes("P", size, pixels[:size[0] * size[1]])
    img.putpalette(palette)
    alpha = img.point([0] + [255] * 255, "L")
    out = img.convert("RGBA")
    out.putalpha(alpha)
    return out


def _decode_pcx(pcx: bytes) -> tuple[bytes, tuple[int, int]]:
    """Pixeles de un PCX de 256 colores. El lector de Pillow falla cuando el
    ancho de linea no es el que espera, algo comun en ficheros de MUGEN."""
    x1, y1, x2, y2 = struct.unpack_from("<4H", pcx, 4)
    stride = struct.unpack_from("<H", pcx, 66)[0]
    width, height = x2 - x1 + 1, y2 - y1 + 1
    if pcx[3] != 8 or pcx[65] != 1 or not 0 < width <= stride or height <= 0:
        raise ValueError("PCX no compatible")
    out = bytearray()
    i = 128
    while len(out) < stride * height:
        b = pcx[i]
        i += 1
        if b >= 0xC0:
            out += bytes((pcx[i],)) * (b & 0x3F)
            i += 1
        else:
            out.append(b)
    if stride != width:
        out = b"".join(out[y * stride:y * stride + width] for y in range(height))
    return bytes(out), (width, height)


def _read_v1(data: mmap.mmap, wanted: list[Sprite],
             char_palette: Optional[bytes]) -> Optional[Image.Image]:
    """SFF v1: lista enlazada de PCX. Algunos comparten la paleta del anterior;
    los que comparten la del primero usan la del personaje (pal1), como en el juego."""
    nodes: list[tuple[int, int, int]] = []  # (inicio pcx, longitud, nodo con la paleta)
    found: dict[Sprite, int] = {}
    total, pos = struct.unpack_from("<II", data, 0x14)
    seen: set[int] = set()
    pal_node = 0
    while 0 < pos <= len(data) - 32 and pos not in seen and len(nodes) <= total:
        seen.add(pos)
        nxt, length, _x, _y, group, item, link, same_pal = struct.unpack_from("<IIhhHHHB", data, pos)
        index = len(nodes)
        if length == 0 and link < index:  # enlazado: usa la imagen de otro
            nodes.append(nodes[link])
        else:
            if not same_pal or index == 0:
                pal_node = index
            nodes.append((pos + 32, length, pal_node))
        found.setdefault((group, item), index)
        if wanted[0] in found:
            break
        pos = nxt
    for sprite in wanted:
        if sprite not in found:
            continue
        start, length, pal_index = nodes[found[sprite]]
        try:
            p_start, p_len, _ = nodes[pal_index]
            pixels, size = _decode_pcx(data[start:start + length])
            palette = data[p_start + p_len - 768:p_start + p_len]
            if char_palette and pal_index == 0 and found[sprite] != 0:
                palette = char_palette
            img = _paletted(pixels, size, palette)
        except (IndexError, ValueError, struct.error):  # PCX danado: probar el siguiente
            continue
        if img is not None:
            return img
    return None


def _read_v2(data: mmap.mmap, wanted: list[Sprite]) -> Optional[Image.Image]:
    spr_off, spr_n, pal_off, pal_n, ldata, _llen, tdata = struct.unpack_from("<7I", data, 0x24)
    spr_n = min(spr_n, max(0, len(data) - spr_off) // 28)

    def node(i: int) -> tuple:
        return struct.unpack_from("<HHHHhhHBBIIHH", data, spr_off + i * 28)

    found: dict[Sprite, int] = {}
    for i in range(spr_n):
        found.setdefault(struct.unpack_from("<HH", data, spr_off + i * 28), i)
    for sprite in wanted:
        if sprite not in found:
            continue
        n = node(found[sprite])
        for _ in range(8):  # enlazado a otro sprite
            if n[10] or n[6] >= spr_n:
                break
            n = node(n[6])
        width, height, fmt, offset, length, pal, flags = n[2], n[3], n[7], n[9], n[10], n[11], n[12]
        start = (tdata if flags & 1 else ldata) + offset
        payload = data[start:start + length]
        try:
            img = _decode_v2(payload, (width, height), fmt,
                             _palette_v2(data, pal, pal_off, pal_n, ldata, tdata))
        except Exception:  # sprite danado: probar el siguiente
            continue
        if img is not None:
            return img
    return None


def _palette_v2(data: mmap.mmap, index: int, pal_off: int, pal_n: int,
                ldata: int, tdata: int) -> Optional[bytes]:
    for _ in range(8):
        if index >= pal_n:
            return None
        _g, _i, _colors, link, offset, length = struct.unpack_from("<HHHHII", data, pal_off + index * 16)
        if length:
            for base in (ldata, tdata):
                rgba = data[base + offset:base + offset + length]
                if len(rgba) == length:
                    rgb = b"".join(rgba[i:i + 3] for i in range(0, length - 3, 4))
                    return rgb[:768].ljust(768, b"\0")
            return None
        index = link
    return None


def _decode_v2(payload: bytes, size: tuple[int, int], fmt: int,
               palette: Optional[bytes]) -> Optional[Image.Image]:
    if fmt >= 10:  # PNG de 8, 24 o 32 bits, tras 4 bytes de tamano
        start = payload.find(b"\x89PNG", 0, 16)
        if start < 0:
            return None
        img = Image.open(BytesIO(payload[start:]))
        if img.mode in ("P", "L"):
            return _paletted(img.tobytes(), img.size, palette)
        return img.convert("RGBA")
    expected = size[0] * size[1]
    pixels: Optional[bytes] = payload
    if fmt in (2, 3, 4):
        decode = {2: _decompress_rle8, 3: _decompress_rle5, 4: _decompress_lz5}[fmt]
        pixels = decode(payload, expected)
    return _paletted(pixels, size, palette) if pixels else None
