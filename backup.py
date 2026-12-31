"""Gestion centralizada de backups en una carpeta de la aplicacion.

Los backups NO se guardan junto al .def original (en la carpeta del juego),
sino en una subcarpeta de la aplicacion. Esto evita ensuciar la instalacion
de MUGEN con ficheros .def.bak.

Estructura:
    <backup_root>/
        <game_id>/
            <ruta_relativa_al_mugen_root>/
                <fichero>.def.bak

Donde `<game_id>` se deriva de `mugen_root` con el formato:
    <nombre_carpeta_sanitizado>_<hash_8_chars>

Por ejemplo, una instalacion en "C:\\Games\\MUGEN 1.1" tendra un game_id como
"MUGEN_1.1_a3b4c5d2", lo que permite al usuario identificar el juego en la
carpeta de backups y a la vez evita colisiones entre dos juegos con el mismo
nombre.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Optional

import path_cache
from safe_write import copy_file


# Tamano del hash usado para diferenciar juegos con el mismo nombre de carpeta
_HASH_LEN = 8


def _sanitize_name(name: str) -> str:
    """Convierte un nombre de carpeta en un nombre seguro para el sistema
    de archivos. Reemplaza caracteres problematicos por '_' y colapsa
    repeticiones. Si queda vacio, devuelve 'game'."""
    # Quitar espacios al inicio/final
    s = name.strip()
    # Reemplazar cualquier secuencia de caracteres no-alfanumericos por '_'
    s = re.sub(r"[^A-Za-z0-9]+", "_", s)
    # Colapsar '_' repetidos y quitar de los extremos
    s = re.sub(r"_+", "_", s).strip("_")
    return s or "game"


def _short_hash(path: Path) -> str:
    """Hash SHA256 truncado del path absoluto y normalizado."""
    norm = str(path_cache.resolve(path)).encode("utf-8", errors="replace").lower()
    return hashlib.sha256(norm).hexdigest()[:_HASH_LEN]


def game_id(mugen_root: Path) -> str:
    """Genera un identificador legible y unico para un MUGEN root.

    Formato: <nombre_sanitizado>_<hash_8>. El nombre permite al usuario
    reconocer el juego; el hash evita colisiones entre dos juegos con el
    mismo nombre de carpeta.
    """
    if not mugen_root or not str(mugen_root):
        return f"game_{'0' * _HASH_LEN}"
    folder = mugen_root.name or "game"
    return f"{_sanitize_name(folder)}_{_short_hash(mugen_root)}"


def _relative_to_mugen(def_path: Path, mugen_root: Optional[Path]) -> Path:
    """Devuelve def_path relativo a mugen_root. Si no se puede, usa solo
    el nombre del fichero."""
    if mugen_root is None:
        return Path(def_path.name)
    try:
        return path_cache.relative_to(def_path, mugen_root)
    except (ValueError, OSError):
        return Path(def_path.name)


def backup_path(
    def_path: Path,
    backup_root: Path,
    mugen_root: Optional[Path] = None,
) -> Path:
    """Ruta del backup de un .def dentro de backup_root.

    Estructura: <backup_root>/<game_id>/<rel(mugen_root)>/<def>.def.bak
    """
    gid = game_id(mugen_root) if mugen_root is not None else "loose"
    rel = _relative_to_mugen(def_path, mugen_root)
    return backup_root / gid / rel.with_suffix(rel.suffix + ".bak")


def has_backup(
    def_path: Path,
    backup_root: Path,
    mugen_root: Optional[Path] = None,
) -> bool:
    """True si ya existe backup de este .def en backup_root."""
    return backup_path(def_path, backup_root, mugen_root).exists()


def ensure_backup(
    def_path: Path,
    backup_root: Path,
    mugen_root: Optional[Path] = None,
) -> Path:
    """Crea un backup en backup_root si no existe. Devuelve la ruta del backup."""
    bak = backup_path(def_path, backup_root, mugen_root)
    if not bak.exists():
        bak.parent.mkdir(parents=True, exist_ok=True)
        copy_file(def_path, bak)
    return bak


def ensure_backups(
    def_paths: list[Path],
    backup_root: Path,
    mugen_root: Optional[Path] = None,
) -> dict[Path, Path]:
    """Crea backups para varios .def. Devuelve {def: bak}."""
    return {p: ensure_backup(p, backup_root, mugen_root) for p in def_paths}


def restore_backup(
    def_path: Path,
    backup_root: Path,
    mugen_root: Optional[Path] = None,
) -> bool:
    """Restaura el .def desde su backup en backup_root. True si restaurado."""
    bak = backup_path(def_path, backup_root, mugen_root)
    if not bak.exists():
        return False
    copy_file(bak, def_path)
    return True


def find_legacy_backup(def_path: Path) -> Optional[Path]:
    """Busca un backup antiguo (.def.bak junto al .def original, junto a
    posibles sufijos .def.bak.bak creados por iteraciones previas del tool).

    Util para ofrecer migracion de backups antiguos al nuevo sistema.
    """
    candidates = [
        def_path.with_suffix(def_path.suffix + ".bak"),
    ]
    # Iterar sufijos por si hay mas de un nivel de backup
    for i in range(2, 6):
        candidates.append(def_path.with_suffix(def_path.suffix + ".bak" * i))
    for c in candidates:
        if c.is_file():
            return c
    return None


def migrate_legacy_backups(
    def_paths: list[Path],
    backup_root: Path,
    mugen_root: Optional[Path],
) -> int:
    """Migra backups antiguos (.def.bak junto al .def) al nuevo sistema.
    Solo migra los .def que aun no tienen backup en el nuevo sistema.
    Devuelve el numero de backups migrados.
    """
    count = 0
    for p in def_paths:
        if has_backup(p, backup_root, mugen_root):
            continue
        legacy = find_legacy_backup(p)
        if legacy is None:
            continue
        dest = backup_path(p, backup_root, mugen_root)
        if dest.exists():
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        copy_file(legacy, dest)
        count += 1
    return count
