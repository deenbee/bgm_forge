"""Extrae preview de archivos SFF v1/v2 usando Pillow.
Devuelve hasta N sprites en memoria (sin guardar en disco)."""

from __future__ import annotations

import struct
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image

_cache: dict[str, dict[str, Any]] = {}
_sprite_cache: dict[str, dict[str, Any] | None] = {}


def get_sff_previews(sff_path: Path, max_count: int = 9) -> dict[str, Any] | None:
    """Devuelve un diccionario con metadatos y sprites del SFF:
    {
        "version": "SFF v1.01" / "SFF v2.00",
        "total_sprites": int,
        "sprites": [
            {
                "photo": ImageTk.PhotoImage,
                "group": int,
                "item": int,
                "width": int,
                "height": int,
            }, ...
        ]
    }
    """
    key = f"{sff_path}_{max_count}"
    if key in _cache and _cache[key] is not None:
        return _cache[key]

    res = _extract_sff_data(sff_path, max_count)
    if res and res.get("sprites"):
        from PIL import ImageTk
        for sp in res["sprites"]:
            sp["photo"] = ImageTk.PhotoImage(sp["image"])
        _cache[key] = res
        return res

    _cache[key] = None
    return None


def clear_cache() -> None:
    _cache.clear()
    _sprite_cache.clear()


def get_sff_sprite(sff_path: Path, group: int, item: int) -> dict[str, Any] | None:
    """Extrae un sprite concreto identificado por (grupo, índice).

    Devuelve la misma metadata que la previsualización normal, pero conserva la
    imagen PIL sin convertirla a PhotoImage para que otros renderizadores puedan
    componerla en memoria.
    """
    key = f"{sff_path.resolve()}::{group},{item}"
    if key in _sprite_cache:
        return _sprite_cache[key]
    result = _extract_sff_data(sff_path, max_count=1, wanted={(group, item)})
    sprite = result.get("sprites", [])[0] if result and result.get("sprites") else None
    _sprite_cache[key] = sprite
    return sprite


def _extract_sff_data(
    sff_path: Path,
    max_count: int,
    wanted: set[tuple[int, int]] | None = None,
) -> dict[str, Any] | None:
    try:
        data = sff_path.read_bytes()
        if data.startswith(b"ElecbyteSpr2\x00"):
            return _extract_v2(data, max_count, wanted)
        elif data.startswith(b"ElecbyteSpr\x00"):
            # SFF v2/v2.1 conserva la firma de SFF v1 en algunos archivos
            # creados por herramientas antiguas. La versión se almacena como
            # 00 01 00 02 (v2.1), mientras v1 usa 00 01 00 01.
            if len(data) >= 16 and data[15] >= 2:
                return _extract_v2(data, max_count, wanted)
            return _extract_v1(data, max_count, wanted)
    except Exception:
        pass
    return None


def _extract_v1(
    data: bytes,
    max_count: int,
    wanted: set[tuple[int, int]] | None = None,
) -> dict[str, Any]:
    sprites: list[dict[str, Any]] = []
    total_images = 0
    version_str = "SFF v1.0"
    try:
        verhi = data[0x0C]
        verlo = data[0x0D]
        version_str = f"SFF v{verhi}.{verlo:02d}"
        total_images = struct.unpack("<I", data[0x14:0x18])[0]
        pos = struct.unpack("<I", data[0x18:0x1C])[0]
        visited = set()

        while pos > 0 and pos + 0x20 <= len(data) and len(sprites) < max_count:
            if pos in visited:
                break
            visited.add(pos)

            sub = data[pos:pos + 0x20]
            next_pos = struct.unpack("<I", sub[0x00:0x04])[0]
            img_len = struct.unpack("<I", sub[0x04:0x08])[0]
            group = struct.unpack("<H", sub[0x0C:0x0E])[0]
            item = struct.unpack("<H", sub[0x0E:0x10])[0]

            img_start = pos + 0x20
            if (wanted is None or (group, item) in wanted) and img_len > 0 and img_start + img_len <= len(data):
                try:
                    pcx_data = data[img_start:img_start + img_len]
                    img = Image.open(BytesIO(pcx_data))
                    w, h = img.size
                    img.thumbnail((180, 135), Image.Resampling.LANCZOS)
                    sprites.append({
                        "image": img,
                        "group": group,
                        "item": item,
                        "width": w,
                        "height": h,
                    })
                except Exception:
                    pass

            if next_pos <= 0 or next_pos == pos:
                break
            pos = next_pos

        return {
            "version": version_str,
            "total_sprites": total_images,
            "sprites": sprites,
        }
    except Exception:
        pass
    return {"version": version_str, "total_sprites": total_images, "sprites": sprites}


def _extract_v2(
    data: bytes,
    max_count: int,
    wanted: set[tuple[int, int]] | None = None,
) -> dict[str, Any]:
    sprites: list[dict[str, Any]] = []
    total_sprites = 0
    version_str = "SFF v2.0"
    try:
        verhi = data[0x0C]
        verlo = data[0x0D]
        if len(data) >= 16 and data[0x0F] >= 2:
            version_str = f"SFF v{data[0x0F]}.{data[0x0D]}"
        else:
            version_str = f"SFF v{verhi}.{verlo:02d}"

        spr_subhdr_offset = struct.unpack("<I", data[0x24:0x28])[0]
        total_sprites = struct.unpack("<I", data[0x28:0x2C])[0]
        ldata_offset = struct.unpack("<I", data[0x34:0x38])[0]
        tdata_offset = struct.unpack("<I", data[0x3C:0x40])[0]

        # Extraer paleta por defecto si existe
        pal_subhdr_offset = struct.unpack("<I", data[0x2C:0x30])[0]
        total_palettes = struct.unpack("<I", data[0x30:0x34])[0]
        palettes = _extract_sff2_palettes(
            data, pal_subhdr_offset, total_palettes, ldata_offset, tdata_offset
        )
        default_palette = next(iter(palettes.values()), None)

        for i in range(total_sprites):
            if len(sprites) >= max_count:
                break

            entry_offset = spr_subhdr_offset + i * 28
            if entry_offset + 28 > len(data):
                break

            entry = data[entry_offset:entry_offset + 28]
            group = struct.unpack("<H", entry[0x00:0x02])[0]
            item = struct.unpack("<H", entry[0x02:0x04])[0]
            width = struct.unpack("<H", entry[0x04:0x06])[0]
            height = struct.unpack("<H", entry[0x06:0x08])[0]
            linked_index = struct.unpack("<H", entry[0x0C:0x0E])[0]
            fmt = entry[0x0E]
            data_offset = struct.unpack("<I", entry[0x10:0x14])[0]
            data_len = struct.unpack("<I", entry[0x14:0x18])[0]
            flags = struct.unpack("<H", entry[0x1A:0x1C])[0]
            palette_index = struct.unpack("<H", entry[0x18:0x1A])[0]

            if width == 0 or height == 0 or (wanted is not None and (group, item) not in wanted):
                continue

            target_fmt = fmt
            target_data_offset = data_offset
            target_data_len = data_len
            target_flags = flags

            if data_len == 0 and linked_index < total_sprites:
                link_offset = spr_subhdr_offset + linked_index * 28
                if link_offset + 28 <= len(data):
                    link_entry = data[link_offset:link_offset + 28]
                    target_fmt = link_entry[0x0E]
                    target_data_offset = struct.unpack("<I", link_entry[0x10:0x14])[0]
                    target_data_len = struct.unpack("<I", link_entry[0x14:0x18])[0]
                    target_flags = struct.unpack("<H", link_entry[0x1A:0x1C])[0]

            if target_data_len == 0:
                continue

            # Flag 1 indica T-data; sin flag, el sprite vive en L-data.
            base_offset = tdata_offset if (target_flags & 1) else ldata_offset
            abs_start = base_offset + target_data_offset
            if abs_start + target_data_len > len(data):
                continue

            raw_payload = data[abs_start:abs_start + target_data_len]

            sprite_palette = palettes.get(palette_index, default_palette)
            img = _decode_sff2_sprite(raw_payload, width, height, target_fmt, sprite_palette)
            if img:
                img.thumbnail((180, 135), Image.Resampling.LANCZOS)
                sprites.append({
                    "image": img,
                    "group": group,
                    "item": item,
                    "width": width,
                    "height": height,
                })
    except Exception:
        pass
    return {"version": version_str, "total_sprites": total_sprites, "sprites": sprites}


def _extract_sff2_palettes(
    data: bytes,
    pal_offset: int,
    total_pals: int,
    ldata_off: int,
    tdata_off: int,
) -> dict[int, list[int]]:
    """Lee las paletas v2 y las devuelve indexadas por palette index.

    Algunos SFF v2.1 antiguos declaran el bloque T al final del archivo, aun
    cuando sus paletas están dentro de L-data. Por eso se prueba primero el
    bloque declarado y luego L-data como fallback.
    """
    palettes: dict[int, list[int]] = {}
    if total_pals == 0 or pal_offset <= 0:
        return palettes
    try:
        for palette_index in range(total_pals):
            entry = data[pal_offset + palette_index * 16:pal_offset + (palette_index + 1) * 16]
            if len(entry) < 16:
                break
            num_colors = struct.unpack("<H", entry[0x04:0x06])[0]
            data_offset = struct.unpack("<I", entry[0x08:0x0C])[0]
            data_len = struct.unpack("<I", entry[0x0C:0x10])[0]
            bases = [tdata_off, ldata_off] if tdata_off < len(data) else [ldata_off]
            pal_bytes = None
            for base in bases:
                abs_off = base + data_offset
                if data_len > 0 and abs_off + data_len <= len(data):
                    pal_bytes = data[abs_off:abs_off + data_len]
                    break
            if pal_bytes is None:
                continue
            palette: list[int] = []
            # Las paletas v2.1 son RGBA; Pillow necesita solo RGB.
            for i in range(0, min(num_colors * 4, len(pal_bytes)), 4):
                palette.extend([pal_bytes[i], pal_bytes[i + 1], pal_bytes[i + 2]])
            while len(palette) < 768:
                palette.append(0)
            palettes[palette_index] = palette[:768]
    except Exception:
        return palettes
    return palettes


def _decode_sff2_sprite(payload: bytes, width: int, height: int, fmt: int, palette: list[int] | None) -> Image.Image | None:
    try:
        # Formatos contenedores estándar (PNG, GIF, JPEG, etc.)
        image_payload = payload
        if not (image_payload.startswith(b"\x89PNG") or image_payload.startswith(b"GIF") or image_payload.startswith(b"\xff\xd8\xff")) and len(image_payload) > 4:
            # Algunos SFF v2.1/MCM anteponen cuatro bytes de tamaño a los
            # formatos contenedor; no forman parte del PNG/JPEG real.
            image_payload = image_payload[4:]
        if image_payload.startswith(b"\x89PNG") or image_payload.startswith(b"GIF") or image_payload.startswith(b"\xff\xd8\xff"):
            img = Image.open(BytesIO(image_payload)).copy()
            if palette and img.mode == "P":
                img.putpalette(palette)
            return img.convert("RGBA")

        raw_pixels: bytes | None = None
        if fmt in (0, 1):
            raw_pixels = payload
        elif fmt == 2:  # RLE8
            raw_pixels = _decompress_rle8(payload, width * height)
        elif fmt == 3:  # RLE5
            raw_pixels = _decompress_rle5(payload, width * height)
        elif fmt == 4:  # LZ5
            raw_pixels = _decompress_lz5(payload, width * height)

        if raw_pixels and len(raw_pixels) >= width * height:
            img = Image.frombytes("P", (width, height), raw_pixels[:width * height])
            if palette:
                img.putpalette(palette)
            return img.convert("RGBA")
    except Exception:
        pass
    return None


def _decompress_rle8(payload: bytes, expected_len: int) -> bytes | None:
    """RLE8 de SFF v2: 01nnnnnn = repetir n veces el byte siguiente."""
    out = bytearray()
    i = 4  # los 4 primeros bytes son el tamano descomprimido
    try:
        while len(out) < expected_len:
            b = payload[i]
            i += 1
            if b & 0xC0 == 0x40:
                out += bytes((payload[i],)) * (b & 0x3F)
                i += 1
            else:
                out.append(b)
    except IndexError:
        return None
    return bytes(out)


def _decompress_rle5(payload: bytes, expected_len: int) -> bytes | None:
    """RLE5 de SFF v2: imagenes de 32 colores."""
    out = bytearray()
    i = 4
    try:
        while len(out) < expected_len:
            run, count = payload[i], payload[i + 1] & 0x7F
            i += 1
            color = 0
            if payload[i] & 0x80:
                i += 1
                color = payload[i]
            i += 1
            out += bytes((color,)) * (run + 1)
            for _ in range(count):
                b = payload[i]
                i += 1
                out += bytes((b & 0x1F,)) * ((b >> 5) + 1)
    except IndexError:
        return None
    return bytes(out)


def _decompress_lz5(payload: bytes, expected_len: int) -> bytes | None:
    """LZ5 de SFF v2: cada bit de control elige copia (LZ) o repeticion (RLE)."""
    out = bytearray()
    i = 5
    recycled = recycled_bits = 0
    try:
        control, bit = payload[4], 0
        while len(out) < expected_len:
            b = payload[i]
            i += 1
            if control & (1 << bit):
                if b & 0x3F == 0:  # copia larga
                    distance = (b << 2 | payload[i]) + 1
                    count = payload[i + 1] + 3
                    i += 2
                else:  # copia corta; cada 4, la distancia sale de los bits sobrantes
                    count = (b & 0x3F) + 1
                    recycled |= (b & 0xC0) >> recycled_bits
                    recycled_bits += 2
                    if recycled_bits < 8:
                        distance = payload[i] + 1
                        i += 1
                    else:
                        distance = recycled + 1
                        recycled = recycled_bits = 0
                if distance > len(out):
                    return None
                for _ in range(count):
                    out.append(out[-distance])
            elif b & 0xE0 == 0:
                out += bytes((b,)) * (payload[i] + 8)
                i += 1
            else:
                out += bytes((b & 0x1F,)) * (b >> 5)
            bit += 1
            if bit == 8 and len(out) < expected_len:
                control, bit = payload[i], 0
                i += 1
    except IndexError:
        return None
    return bytes(out)
