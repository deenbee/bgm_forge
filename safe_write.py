"""Escritura segura de los ficheros del juego y de la aplicacion.

- El texto se codifica entero ANTES de tocar el disco: si un caracter no cabe
  en la codificacion del fichero, el original queda intacto.
- Se escribe en un temporal de la misma carpeta y se sustituye de golpe: un
  corte de luz o un disco lleno no dejan el fichero a medias.
- Si otro programa cambio el fichero desde que se leyo, no se pisa.
"""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path
from typing import Callable, Optional

from i18n import I18n

_BOMS = {
    "utf-8-sig": b"\xef\xbb\xbf",
    "utf-16-le": b"\xff\xfe",
    "utf-16-be": b"\xfe\xff",
}

# La interfaz asigna aqui una funcion (ruta, error) para avisar al usuario.
on_error: Optional[Callable[[Path, Exception], None]] = None


class FileChangedError(OSError):
    """El fichero cambio en disco entre la lectura y la escritura."""


def report_error(path: Path, error: Exception) -> None:
    if on_error is not None:
        on_error(path, error)


def split_lines(text: str, keepends: bool = False) -> list[str]:
    """Como str.splitlines() pero solo corta en \\n, \\r\\n y \\r.

    splitlines() tambien corta en \\x85, que en un fichero cp1252 leido como
    latin-1 son unos puntos suspensivos dentro de una linea normal."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    last = lines.pop()
    if keepends:
        lines = [ln + "\n" for ln in lines]
    if last:
        lines.append(last)
    return lines


def join_like(lines: list[str], original: str, line_ending: str) -> str:
    """Une lineas respetando el fin de linea y el salto final del original."""
    text = "\n".join(lines)
    if original.endswith(("\n", "\r")) and text and not text.endswith("\n"):
        text += "\n"
    return text.replace("\n", "\r\n") if line_ending == "\r\n" else text


def encode_text(text: str, encoding: str) -> bytes:
    """Codifica reponiendo el BOM que quita read_text_with_encoding."""
    codec = "utf-8" if encoding == "utf-8-sig" else encoding
    return _BOMS.get(encoding, b"") + text.encode(codec)


def _replace(src: str, dst: Path) -> None:
    """os.replace con reintentos: el antivirus puede retener el fichero."""
    for delay in (0.05, 0.1, 0.2, 0.4, None):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if delay is None:
                raise
            time.sleep(delay)


def write_bytes(path: Path, data: bytes, expected: Optional[bytes] = None) -> None:
    """Sustituye el fichero de forma atomica.

    expected: contenido que se leyo antes de editar; si en disco ya no es ese,
    lanza FileChangedError sin escribir nada."""
    target = Path(os.path.realpath(path))
    if target.exists() and not os.access(target, os.W_OK):
        raise PermissionError(13, I18n.instance().t("file_readonly"), str(target))
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".bgmforge_", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if expected is not None and target.read_bytes() != expected:
            raise FileChangedError(I18n.instance().t("file_changed", target))
        _replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_text(path: Path, text: str, encoding: str = "utf-8",
               expected: Optional[bytes] = None) -> None:
    write_bytes(path, encode_text(text, encoding), expected)


def save_lines(path: Path, lines: list[str], original: str, encoding: str,
               line_ending: str, expected: Optional[bytes] = None) -> bool:
    """Guarda lineas con el formato del original. Avisa y devuelve False si falla."""
    try:
        write_text(path, join_like(lines, original, line_ending), encoding, expected)
        return True
    except (OSError, UnicodeError) as e:
        report_error(path, e)
        return False


def copy_file(src: Path, dst: Path) -> None:
    """Copia atomica conservando la fecha (para los backups)."""
    st = src.stat()
    write_bytes(dst, src.read_bytes())
    os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
