"""Compila el modulo Rust (native/) y lo deja junto a main.py.

Es opcional: sin el, la aplicacion usa el parser en Python (mas lento).
Requiere Rust: https://rustup.rs
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent
NATIVE = ROOT / "native"


def main() -> int:
    subprocess.run(
        ["cargo", "build", "--release", "--locked", "--manifest-path", str(NATIVE / "Cargo.toml"),
         "--target-dir", str(NATIVE / "target")],
        check=True,
    )
    out = NATIVE / "target" / "release"
    if sys.platform == "win32":
        src, dst = out / "bgm_core.dll", ROOT / "bgm_core.pyd"
    else:
        lib = "libbgm_core.dylib" if sys.platform == "darwin" else "libbgm_core.so"
        src, dst = out / lib, ROOT / "bgm_core.so"
    shutil.copyfile(src, dst)
    print(f"OK: {dst}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
