"""Cache de rutas resueltas.

Path.resolve() consulta el disco en cada llamada y las tablas lo piden varias
veces por fila. Se vacia en cada escaneo (clear)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Optional


@lru_cache(maxsize=65536)
def _resolve(path: str) -> Path:
    return Path(path).resolve()


@lru_cache(maxsize=65536)
def _relative(path: str, root: str) -> Optional[Path]:
    try:
        return _resolve(path).relative_to(_resolve(root))
    except ValueError:
        return None


def resolve(path: Path) -> Path:
    return _resolve(str(path))


def relative_to(path: Path, root: Path) -> Path:
    """path.resolve().relative_to(root.resolve()) con cache.
    Lanza ValueError si path no esta dentro de root."""
    rel = _relative(str(path), str(root))
    if rel is None:
        raise ValueError(f"{path} no esta dentro de {root}")
    return rel


def clear() -> None:
    _resolve.cache_clear()
    _relative.cache_clear()
