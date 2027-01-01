"""Entry point + UI Tkinter.

Fase 1: escaneo y visualizacion de stages.
Fase 2: banco de sonidos con persistencia.
Fase 3: reescritura inteligente + 3 botones + confirmaciones.
Fase 4: selector de idioma, play/stop con pygame, sugerencia sound/.
Fase 5: select.def cross-check + crear [Music] si falta.
Fase 6: persistencia de sesion (raiz, banco, UI state).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, ttk

from PIL import Image, ImageTk

import path_cache
import safe_write
from audio_player import AudioPlayer
from audio_tags import META_FIELDS, read_summary
from backup import ensure_backup, game_id, has_backup, migrate_legacy_backups
from char_portrait import load_portrait, portrait_sprite
from config import APP_NAME, APP_VERSION, AVAILABLE_LANGS, BACKUP_ROOT, DEFAULT_LANG, ORIGINAL_LOCALCOORD, SETTINGS_FILE, VOLUME_MAX, VOLUME_MIN, VOLUME_DEFAULT, bank_path
from i18n import I18n
from music_replacer import ApplyConfig, apply_to_def, apply_to_many
from scanner import decode_with_encoding, read_text_with_encoding, scan_common1_stages, scan_stages
from mugen_hook import AnimPortraitEntry, SoundAnnEntry, VariationEntry, find_animated_portraits, find_mugenhook, find_sound_ann, find_variations, parse_animated_portraits, parse_mugenhook, parse_sound_ann, parse_variations, write_animated_portraits, write_variations
from scanner_select import SelectDefData, find_select_def, is_stage_enabled, parse_select_def
from session import SessionData, clear_session, load_session, save_session
from sound_bank import SoundBank, SoundEntry, suggest_id
from system_def import SOUND_PARAMS, SystemDefData, find_system_def, parse_select_info, parse_system_def


# ============================================================================
# Settings persistence
# ============================================================================

def _load_settings() -> dict:
    if not SETTINGS_FILE.exists():
        return {"lang": DEFAULT_LANG}
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"lang": DEFAULT_LANG}


def _save_settings(settings: dict) -> None:
    try:
        safe_write.write_text(SETTINGS_FILE, json.dumps(settings, indent=2, ensure_ascii=False))
    except OSError:
        pass


# ============================================================================
# Path helpers
# ============================================================================

def _norm_audio_key(p: Path) -> str:
    """Clave insensible a mayusculas para comparar rutas de audio
    (en Windows normcase minusculiza; con resolve() colapsa ../ y ./)."""
    try:
        return os.path.normcase(str(path_cache.resolve(p)))
    except OSError:
        return os.path.normcase(str(p))

def _relative_to_mugen(path: str, mugen_root: Path | None) -> str:
    """Convierte una ruta a relativa a mugen_root. Si no se puede, la devuelve tal cual."""
    if not mugen_root or not path:
        return path
    p = Path(path)
    try:
        if p.is_absolute():
            rel = p.resolve().relative_to(mugen_root.resolve())
            return rel.as_posix()
    except (ValueError, OSError):
        pass
    return path


def _suggest_sound_path(mugen_root: Path | None, filename: str) -> str:
    """Genera una sugerencia de ruta 'sound/<archivo>'."""
    return f"sound/{filename}"


def _find_app_icon_path() -> Path | None:
    """Devuelve la ruta del icono de la app en desarrollo y en la versión empaquetada."""
    candidates: list[Path] = []
    try:
        bundle_root = Path(sys._MEIPASS)
    except Exception:
        bundle_root = None

    if bundle_root is not None:
        candidates.extend([
            bundle_root / "assets" / "icons_pngs" / "app-8.png",
            bundle_root / "assets" / "icons_pngs" / "app-7.png",
            bundle_root / "assets" / "icons_pngs" / "app-6.png",
            bundle_root / "assets" / "icons_pngs" / "app-5.png",
            bundle_root / "assets" / "icons_pngs" / "app-4.png",
            bundle_root / "assets" / "icons_pngs" / "app-3.png",
            bundle_root / "assets" / "icons_pngs" / "app-2.png",
            bundle_root / "assets" / "icons_pngs" / "app-1.png",
            bundle_root / "assets" / "app.ico",
            bundle_root / "app.ico",
        ])

    base_dir = Path(__file__).parent
    candidates.extend([
        base_dir / "assets" / "icons_pngs" / "app-8.png",
        base_dir / "assets" / "icons_pngs" / "app-7.png",
        base_dir / "assets" / "icons_pngs" / "app-6.png",
        base_dir / "assets" / "icons_pngs" / "app-5.png",
        base_dir / "assets" / "icons_pngs" / "app-4.png",
        base_dir / "assets" / "icons_pngs" / "app-3.png",
        base_dir / "assets" / "icons_pngs" / "app-2.png",
        base_dir / "assets" / "icons_pngs" / "app-1.png",
        base_dir / "assets" / "app.ico",
        base_dir / "app.ico",
    ])

    for path in candidates:
        if path.is_file():
            return path
    return None


def _find_logo_path() -> Path | None:
    """Devuelve la ruta del logo 256x256 (app-8.png) para el dialogo About."""
    candidates: list[Path] = []
    try:
        bundle_root = Path(sys._MEIPASS)
    except Exception:
        bundle_root = None
    if bundle_root is not None:
        candidates.append(bundle_root / "assets" / "icons_pngs" / "app-8.png")
    base_dir = Path(__file__).parent
    candidates.append(base_dir / "assets" / "icons_pngs" / "app-8.png")
    for path in candidates:
        if path.is_file():
            return path
    return None


def _set_window_icon(root: tk.Tk, icon_path: Path | None) -> None:
    """Intenta aplicar el icono de la ventana de forma robusta en Tkinter/Windows."""
    if not icon_path or not icon_path.is_file():
        return

    suffix = icon_path.suffix.lower()
    if suffix in {".png", ".gif", ".ppm", ".pgm", ".pbm", ".bmp"}:
        try:
            # Todos los tamanos: asi Windows no reduce el de 256 px para la barra
            paths = [icon_path] + [p for p in sorted(icon_path.parent.glob("app-*.png")) if p != icon_path]
            photos = [tk.PhotoImage(file=str(p)) for p in paths]
            root.iconphoto(True, *photos)   # por defecto, para los dialogos
            # Tambien directo a la ventana: el "por defecto" no avisa a la barra
            # de tareas, que se quedaba con la pluma de Tkinter
            root.iconphoto(False, *photos)
            root._app_icon_photo = photos
            return
        except (tk.TclError, AttributeError, OSError, TypeError):
            pass

    tried = False
    for method in (
        lambda: root.iconbitmap(str(icon_path)),
        lambda: root.iconbitmap(default=str(icon_path)),
        lambda: root.wm_iconbitmap(str(icon_path)),
        lambda: root.wm_iconbitmap(default=str(icon_path)),
        lambda: root.tk.call("wm", "iconbitmap", root._w, str(icon_path)),
        lambda: root.tk.call("wm", "iconbitmap", root._w, "-default", str(icon_path)),
    ):
        try:
            method()
            tried = True
            break
        except (tk.TclError, AttributeError, TypeError, OSError):
            continue

    if not tried and not getattr(root, "_icon_retry_scheduled", False):
        root._icon_retry_scheduled = True
        root.after(200, lambda: _set_window_icon(root, icon_path))


# ============================================================================
# Localcoord helpers (ExtraStages column)
# ============================================================================

_localcoord_cache: dict[str, tuple[int, str]] = {}


def _normalize_localcoord(value: str) -> str:
    """Normaliza ' 400 , 254 ' -> '400,254' para comparacion."""
    if not value:
        return ""
    parts = [p.strip() for p in value.split(",")]
    if len(parts) >= 2:
        return f"{parts[0]},{parts[1]}"
    return value.strip().replace(" ", "")


_NORMALIZED_ORIGINAL = _normalize_localcoord(ORIGINAL_LOCALCOORD)
_NORMALIZED_MKP = _normalize_localcoord("400,254")
_NORMALIZED_MUGEN = _normalize_localcoord("320,240")


def _read_localcoord(def_path: Path) -> str:
    """Lee el .def y extrae el primer localcoord (o '' si no existe/error).
    Usa cache por mtime para no releer cientos de archivos en cada rebuild."""
    try:
        mtime = def_path.stat().st_mtime_ns
    except OSError:
        return ""
    key = str(def_path)
    cached = _localcoord_cache.get(key)
    if cached is not None and cached[0] == mtime:
        return cached[1]
    try:
        text, _, _ = read_text_with_encoding(def_path)
    except OSError:
        _localcoord_cache[key] = (mtime, "")
        return ""
    m = re.search(r"^\s*localcoord\s*=\s*(\d+)\s*,\s*(\d+)", text, re.MULTILINE | re.IGNORECASE)
    val = f"{m.group(1)},{m.group(2)}" if m else ""
    _localcoord_cache[key] = (mtime, val)
    return val


def _get_localcoord_for_extra(entry_path: str, mugen_root: Path | None) -> str:
    """Resuelve entry_path (relativo a mugen_root) y lee su localcoord."""
    if not entry_path or entry_path.strip() == "---":
        return ""
    # Intentar resolver como ruta relativa a mugen_root
    if mugen_root is not None:
        # entry_path viene de select.def, suele ser tipo 'stages/foo.def' o 'foo.def'
        candidates: list[Path] = []
        p_raw = Path(entry_path.replace("\\", "/"))
        # 1) tal cual relativo a mugen_root
        candidates.append(mugen_root / p_raw)
        # 2) si no empieza con stages/, probar stages/<path>
        if not entry_path.lower().startswith("stages/"):
            candidates.append(mugen_root / "stages" / p_raw)
            candidates.append(mugen_root / "stages" / p_raw.name)
        else:
            candidates.append(mugen_root / p_raw.name)
        for cand in candidates:
            if cand.is_file():
                return _read_localcoord(cand)
        # Fallback: si existe solo el primer candidato (aunque is_file falso) intentar igual
        # para distinguir '' vs no encontrado
        # Si ningun candidato existe, intentar leer el primero (retornara '')
        # No encontrado -> cadena vacia
        return ""
    return ""


# ============================================================================
# Sound dialog
# ============================================================================

class SoundDialog(tk.Toplevel):
    """Dialogo modal para anadir/editar una entrada del banco.
    Solo edita ID y ruta; el volumen y el rango de loop se configuran al aplicar."""

    def __init__(
        self,
        parent: tk.Misc,
        bank: SoundBank,
        entry: SoundEntry | None = None,
        mugen_root: Path | None = None,
    ) -> None:
        super().__init__(parent)
        self.transient(parent)
        self.grab_set()
        self.resizable(False, False)

        self.bank = bank
        self.mugen_root = mugen_root
        self.result: SoundEntry | None = None
        self._id_was_auto = entry is None

        # Sugerencia inicial de ruta si es nuevo
        suggested_path = entry.path if entry else ""

        # Variables
        grp = entry.group if entry else ""
        self.var_id = tk.StringVar(value=entry.id if entry else "")
        self.var_path = tk.StringVar(value=suggested_path)
        self.var_loopstart = tk.StringVar(value=entry.loopstart if entry else "0")
        self.var_loopend = tk.StringVar(value=entry.loopend if entry else "-1")
        self.var_group = tk.StringVar(value=grp)

        self._build(entry is not None)

        if entry is None:
            self.var_path.trace_add("write", self._on_path_change)
            self.var_id.trace_add("write", self._on_id_change)

    def _build(self, editing: bool) -> None:
        t = I18n.instance()
        self.title(
            t.t("bank_dialog_new") if not editing
            else t.t("bank_dialog_edit", "")
        )
        self._title_editing = editing

        pad = {"padx": 8, "pady": 4}

        ttk.Label(self, text=t.t("bank_id_auto")).grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(self, textvariable=self.var_id, width=5).grid(
            row=0, column=1, columnspan=2, sticky="ew", **pad
        )
        self.lbl_id_warn = ttk.Label(self, text="", foreground="orange")
        self.lbl_id_warn.grid(row=1, column=1, columnspan=2, sticky="w", **pad)

        ttk.Label(self, text=t.t("bank_path")).grid(row=2, column=0, sticky="w", **pad)
        ttk.Entry(self, textvariable=self.var_path, width=5).grid(
            row=2, column=1, sticky="ew", **pad
        )
        ttk.Button(self, text=t.t("bank_browse_path"), command=self._pick_path).grid(
            row=2, column=2, **pad
        )

        self.lbl_suggest = ttk.Label(self, text=t.t("bank_path_suggest"), foreground="gray")
        self.lbl_suggest.grid(row=3, column=0, columnspan=3, sticky="w", **pad)

        ttk.Label(self, text=t.t("col_loopstart")).grid(row=4, column=0, sticky="w", **pad)
        ttk.Entry(self, textvariable=self.var_loopstart, width=12).grid(
            row=4, column=1, sticky="w", **pad
        )

        ttk.Label(self, text=t.t("col_loopend")).grid(row=5, column=0, sticky="w", **pad)
        ttk.Entry(self, textvariable=self.var_loopend, width=12).grid(
            row=5, column=1, sticky="w", **pad
        )

        ttk.Label(self, text=t.t("col_group")).grid(row=6, column=0, sticky="w", **pad)
        groups = [""] + [chr(ord("A") + i) for i in range(26)]
        self.combo_group = ttk.Combobox(
            self, textvariable=self.var_group,
            values=groups, state="readonly", width=5,
        )
        self.combo_group.grid(row=6, column=1, sticky="w", **pad)

        btns = ttk.Frame(self)
        btns.grid(row=7, column=0, columnspan=3, sticky="e", **pad)
        ttk.Button(btns, text=t.t("cancel"), command=self._cancel).pack(side="right", padx=4)
        ttk.Button(btns, text=t.t("save"), command=self._save).pack(side="right", padx=4)

        self.columnconfigure(1, weight=1)
        self._update_title()

    def _update_title(self) -> None:
        t = I18n.instance()
        if self._title_editing and self.result is None and self.var_id.get():
            self.title(t.t("bank_dialog_edit", self.var_id.get()))
        elif self._title_editing and hasattr(self, "_editing_id"):
            self.title(t.t("bank_dialog_edit", self._editing_id))
        else:
            self.title(t.t("bank_dialog_new"))

    def _on_path_change(self, *_) -> None:
        if self._id_was_auto:
            new_id = suggest_id(self.var_path.get())
            self.var_id.set(new_id)
            self._check_id_collision()

    def _on_id_change(self, *_) -> None:
        self._id_was_auto = False
        self._check_id_collision()

    def _check_id_collision(self) -> None:
        t = I18n.instance()
        cid = self.var_id.get().strip()
        if not cid:
            self.lbl_id_warn.configure(text="")
            return
        if cid in self.bank.entries:
            base = cid
            counter = 2
            while f"{base}_{counter}" in self.bank.entries:
                counter += 1
            suggested = f"{base}_{counter}"
            self.lbl_id_warn.configure(text=t.t("bank_id_collision", cid, suggested))
        else:
            self.lbl_id_warn.configure(text="")

    def _pick_path(self) -> None:
        initial = ""
        if self.mugen_root and (self.mugen_root / "sound").is_dir():
            initial = str(self.mugen_root / "sound")
        # askopenfilenames para permitir varios ficheros; en modo edicion se
        # acepta uno solo (el primero).
        files = filedialog.askopenfilenames(
            title=I18n.instance().t("bank_browse_path"),
            initialdir=initial,
            filetypes=[("Audio", "*.mp3 *.ogg *.wav"), (I18n.instance().t("files_all"), "*.*")],
        )
        if not files:
            return
        # Tomar el primero para el campo path
        f = files[0]
        p = Path(f)
        if self.mugen_root:
            try:
                rel = p.resolve().relative_to((self.mugen_root / "sound").resolve())
                self.var_path.set(f"sound/{rel.as_posix()}")
            except (ValueError, OSError):
                self.var_path.set(f)
        else:
            self.var_path.set(f)

    def _cancel(self) -> None:
        self.result = None
        self.destroy()

    def _save(self) -> None:
        t = I18n.instance()
        cid = self.var_id.get().strip()
        path = self.var_path.get().strip()
        if not cid:
            messagebox.showwarning(t.t("warning"), t.t("bank_id_empty"), parent=self)
            return
        if not path:
            messagebox.showwarning(t.t("warning"), t.t("bank_path_empty"), parent=self)
            return

        # Resolver ID final (con sufijo _2, _3... si colisiona)
        final_id = cid
        if cid in self.bank.entries:
            base = cid
            counter = 2
            while f"{base}_{counter}" in self.bank.entries:
                counter += 1
            final_id = f"{base}_{counter}"

        entry = SoundEntry(
            id=final_id, path=path,
            loopstart=self.var_loopstart.get().strip(),
            loopend=self.var_loopend.get().strip(),
            group=self.var_group.get().strip(),
        )
        self.bank.entries[final_id] = entry
        self.result = entry
        self.destroy()


class MetadataDialog(tk.Toplevel):
    """Dialogo modal para ver/editar metadatos estandar del fichero (mp3/ogg).

    - Izquierda: lista con los IDs seleccionados (solo IDs).
    - Derecha: formulario con titulo/artista/album/genero/ano/pista/comentario
      + seccion de frames extra TXXX (mp3) / comentarios libres (ogg).
    - Clic en un ID carga sus tags actuales en el formulario.
    - "Aplicar"/"Aplicar a todos" escribe el mismo contenido del formulario
      solo en las pistas con checkbox marcado. "Limpiar" vacia el formulario.
    """

    FIELDS = ("title", "artist", "album", "genre", "year", "track", "comment")

    @staticmethod
    def _default_comment() -> str:
        # Sigue automaticamente a las variables de version (config.py)
        return f"{APP_NAME} {APP_VERSION}"

    def __init__(
        self,
        parent: tk.Misc,
        items: list[tuple[str, Path | None, dict[str, str], list[tuple[str, str]], str | None]],
    ) -> None:
        super().__init__(parent)
        self.transient(parent)
        self.grab_set()
        self.resizable(True, True)

        t = I18n.instance()
        self.title(t.t("meta_title"))
        self._items = items  # (sid, resolved_path|None, tags, extras, error)
        self._by_id: dict[str, tuple[Path | None, dict[str, str], list[tuple[str, str]]]] = {
            sid: (p, tags, extras) for sid, p, tags, extras, _err in items
        }
        self.result: tuple[dict[str, str], list[tuple[str, str]], list[str]] | None = None
        self._working_extras: list[tuple[str, str]] = []

        self.var_title = tk.StringVar(value="")
        self.var_artist = tk.StringVar(value="")
        self.var_album = tk.StringVar(value="")
        self.var_genre = tk.StringVar(value="")
        self.var_year = tk.StringVar(value="")
        self.var_track = tk.StringVar(value="")
        self.var_comment = tk.StringVar(value="")
        self._vars = {
            "title": self.var_title,
            "artist": self.var_artist,
            "album": self.var_album,
            "genre": self.var_genre,
            "year": self.var_year,
            "track": self.var_track,
            "comment": self.var_comment,
        }

        pad = {"padx": 8, "pady": 3}
        # Columna izquierda: checkbox por pista + maestro Todos
        left = ttk.Frame(self)
        left.grid(row=0, column=0, sticky="nsew", **pad)
        ttk.Label(left, text=t.t("meta_selected")).pack(anchor="w")
        self.var_meta_all = tk.BooleanVar(value=True)
        self.chk_meta_all = ttk.Checkbutton(
            left, text=t.t("meta_select_all"),
            variable=self.var_meta_all, command=self._meta_toggle_all,
        )
        self.chk_meta_all.pack(anchor="w", pady=(2, 4))
        canvas = tk.Canvas(left, width=210, height=220, highlightthickness=0)
        sb = ttk.Scrollbar(left, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        self._meta_checks_frame = ttk.Frame(canvas)
        self._meta_checks_window = canvas.create_window(
            (0, 0), window=self._meta_checks_frame, anchor="nw"
        )
        self._meta_checks_frame.bind(
            "<Configure>",
            lambda _e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda e: canvas.itemconfigure(self._meta_checks_window, width=e.width),
        )
        self._meta_check_vars: list[tk.BooleanVar] = []
        self._meta_check_widgets: list[ttk.Checkbutton] = []
        for idx, (sid, _p, _tags, _extras, err) in enumerate(items):
            var = tk.BooleanVar(value=True)
            label = sid if not err else f"{sid}  {t.t(err)}"
            chk = ttk.Checkbutton(
                self._meta_checks_frame, text=label, variable=var,
                command=lambda i=idx: self._meta_on_track_toggle(i),
            )
            chk.pack(anchor="w", fill="x")
            # Clic en la fila tambien carga sus tags en el formulario
            chk.bind("<Button-1>", lambda e, i=idx: self._meta_load_by_index(i))
            self._meta_check_vars.append(var)
            self._meta_check_widgets.append(chk)

        # Columna derecha: formulario
        right = ttk.Frame(self)
        right.grid(row=0, column=1, sticky="nsew", **pad)
        labels = [
            ("title", "meta_field_title"),
            ("artist", "meta_field_artist"),
            ("album", "meta_field_album"),
            ("genre", "meta_field_genre"),
            ("year", "meta_field_year"),
            ("track", "meta_field_track"),
            ("comment", "meta_field_comment"),
        ]
        for r, (field, key) in enumerate(labels):
            ttk.Label(right, text=t.t(key)).grid(row=r, column=0, sticky="w", padx=4, pady=3)
            ttk.Entry(right, textvariable=self._vars[field], width=32).grid(
                row=r, column=1, columnspan=3, sticky="ew", padx=4, pady=3
            )
        # Seccion TXXX / comentarios libres
        erow = len(labels)
        ttk.Label(right, text=t.t("meta_extras")).grid(
            row=erow, column=0, columnspan=4, sticky="w", padx=4, pady=(8, 2)
        )
        self.list_extras = tk.Listbox(right, width=40, height=5, exportselection=False)
        self.list_extras.grid(row=erow + 1, column=0, columnspan=4, sticky="ew", padx=4, pady=2)
        ttk.Label(right, text=t.t("meta_extra_name")).grid(
            row=erow + 2, column=0, sticky="w", padx=4, pady=2
        )
        self.var_extra_name = tk.StringVar(value="")
        ttk.Entry(right, textvariable=self.var_extra_name, width=14).grid(
            row=erow + 2, column=1, sticky="ew", padx=4, pady=2
        )
        ttk.Label(right, text=t.t("meta_extra_value")).grid(
            row=erow + 2, column=2, sticky="w", padx=4, pady=2
        )
        self.var_extra_value = tk.StringVar(value="")
        ttk.Entry(right, textvariable=self.var_extra_value, width=16).grid(
            row=erow + 2, column=3, sticky="ew", padx=4, pady=2
        )
        extra_btns = ttk.Frame(right)
        extra_btns.grid(row=erow + 3, column=0, columnspan=4, sticky="e", padx=4, pady=2)
        ttk.Button(extra_btns, text=t.t("meta_extra_add"), command=self._extra_add).pack(
            side="left", padx=4
        )
        ttk.Button(extra_btns, text=t.t("meta_extra_remove"), command=self._extra_remove).pack(
            side="left", padx=4
        )
        right.columnconfigure(1, weight=1)
        right.columnconfigure(3, weight=1)
        self.lbl_warn = ttk.Label(right, text="", foreground="orange")
        self.lbl_warn.grid(row=erow + 4, column=0, columnspan=4, sticky="w", padx=4, pady=3)

        # Botones
        btns = ttk.Frame(self)
        btns.grid(row=1, column=0, columnspan=2, sticky="e", **pad)
        ttk.Button(btns, text=t.t("meta_clear"), command=self._clear).pack(side="left", padx=4)
        self.btn_meta_apply = ttk.Button(btns, text=t.t("meta_apply_all"), command=self._apply)
        self.btn_meta_apply.pack(side="left", padx=4)
        ttk.Button(btns, text=t.t("meta_close"), command=self._close).pack(side="left", padx=4)

        self.columnconfigure(1, weight=1)
        self.rowconfigure(0, weight=1)
        # Cargar la primera pista por defecto
        if items:
            self._meta_load_by_index(0)
        self._refresh_apply_button()
        self._refresh_warn()

    def _meta_checked_indices(self) -> list[int]:
        return [i for i, v in enumerate(self._meta_check_vars) if v.get()]

    def _meta_toggle_all(self) -> None:
        value = self.var_meta_all.get()
        for v in self._meta_check_vars:
            v.set(value)
        self._refresh_apply_button()

    def _meta_on_track_toggle(self, idx: int) -> None:
        # Sincronizar maestro: marcado solo si todos lo estan
        self.var_meta_all.set(all(v.get() for v in self._meta_check_vars))
        self._refresh_apply_button()

    def _meta_load_by_index(self, idx: int) -> None:
        if 0 <= idx < len(self._items):
            sid = self._items[idx][0]
            self._load_sid(sid)

    def _refresh_apply_button(self) -> None:
        t = I18n.instance()
        n = len(self._meta_checked_indices())
        if n == 0:
            self.btn_meta_apply.configure(state="disabled", text=t.t("meta_apply_all"))
        elif n == 1:
            self.btn_meta_apply.configure(state="normal", text=t.t("meta_apply"))
        else:
            self.btn_meta_apply.configure(state="normal", text=t.t("meta_apply_all"))

    def _current_sid(self) -> str | None:
        checked = self._meta_checked_indices()
        if not checked:
            return None
        return self._items[checked[0]][0]

    def _load_sid(self, sid: str) -> None:
        if sid not in self._by_id:
            return
        _p, tags, extras = self._by_id[sid]
        for f in self.FIELDS:
            self._vars[f].set(tags.get(f, "") or "")
        # Comentario por defecto si el fichero no trae ninguno
        if not self.var_comment.get().strip():
            self.var_comment.set(self._default_comment())
        self._working_extras = [(d, v) for d, v in extras]
        self._refresh_extras_list()

    def _load_selected(self) -> None:
        sid = self._current_sid()
        if sid is None:
            return
        self._load_sid(sid)

    def _refresh_warn(self) -> None:
        t = I18n.instance()
        warns: list[str] = []
        try:
            import mutagen  # noqa: F401
        except ImportError:
            warns.append(t.t("meta_no_mutagen"))
        self.lbl_warn.configure(text="\n".join(warns))

    def _refresh_extras_list(self) -> None:
        self.list_extras.delete(0, "end")
        for desc, value in self._working_extras:
            self.list_extras.insert("end", f"{desc} = {value}")

    def _extra_add(self) -> None:
        desc = self.var_extra_name.get().strip()
        if not desc:
            return
        value = self.var_extra_value.get().strip()
        self._working_extras.append((desc, value))
        self.var_extra_name.set("")
        self.var_extra_value.set("")
        self._refresh_extras_list()

    def _extra_remove(self) -> None:
        sel = self.list_extras.curselection()
        if not sel:
            return
        for idx in sorted(sel, reverse=True):
            del self._working_extras[idx]
        self._refresh_extras_list()

    def _clear(self) -> None:
        # Vaciar solo el dialogo, sin escribir en ficheros
        for f in self.FIELDS:
            self._vars[f].set("")
        self._working_extras = []
        self._refresh_extras_list()

    def _apply(self) -> None:
        targets = [self._items[i][0] for i in self._meta_checked_indices()]
        if not targets:
            return
        if len(targets) > 1:
            t = I18n.instance()
            template = (
                t.t("meta_confirm_multi_msg", len(targets))
                + "\n{}\n"
                + t.t("meta_confirm_multi_question")
            )
            dlg = ConfirmDuplicatesDialog(
                self, t.t("meta_confirm_multi_title"), template, targets,
            )
            if not dlg.result:
                return
        self.result = (
            {f: self._vars[f].get().strip() for f in self.FIELDS},
            [(d, v) for d, v in self._working_extras],
            targets,
        )
        self.destroy()

    def _close(self) -> None:
        self.result = None
        self.destroy()


class BankSelectDialog(tk.Toplevel):
    """Dialogo modal para seleccionar un ID del banco desde un desplegable."""

    def __init__(self, parent: tk.Misc, ids: list[str]) -> None:
        super().__init__(parent)
        self.transient(parent)
        self.grab_set()
        self.resizable(False, False)
        self.result: str | None = None

        t = I18n.instance()
        self.title(t.t("app_title"))

        pad = {"padx": 8, "pady": 4}

        ttk.Label(self, text=t.t("system_ask_bank_id")).grid(
            row=0, column=0, columnspan=2, sticky="w", **pad
        )

        self.var_id = tk.StringVar()
        combo = ttk.Combobox(self, textvariable=self.var_id, values=ids, state="readonly", width=5)
        combo.grid(row=1, column=0, columnspan=2, sticky="ew", **pad)
        if ids:
            combo.current(0)

        btn_frame = ttk.Frame(self)
        btn_frame.grid(row=2, column=0, columnspan=2, sticky="e", **pad)
        ttk.Button(btn_frame, text=t.t("cancel"), command=self._cancel).pack(side="right", padx=4)
        ttk.Button(btn_frame, text=t.t("ok"), command=self._ok).pack(side="right", padx=4)

        self.columnconfigure(1, weight=1)

        self.update_idletasks()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        px, py = parent.winfo_x(), parent.winfo_y()
        dw, dh = self.winfo_width(), self.winfo_height()
        self.geometry(f"+{px + (pw - dw)//2}+{py + (ph - dh)//2}")

        self.wait_window()

    def _cancel(self) -> None:
        self.destroy()

    def _ok(self) -> None:
        self.result = self.var_id.get()
        self.destroy()


class SystemPickDialog(tk.Toplevel):
    """Dialogo modal para elegir que system.def (o select.def) usar cuando hay varios."""

    def __init__(self, parent: tk.Misc, options: list[str], current: int = 0,
                 title_key: str = "system_pick_title", msg_key: str = "system_pick_msg") -> None:
        super().__init__(parent)
        self.transient(parent)
        self.grab_set()
        self.resizable(False, False)
        self.result: str | None = None

        t = I18n.instance()
        self.title(t.t(title_key))

        pad = {"padx": 8, "pady": 4}
        ttk.Label(self, text=t.t(msg_key)).grid(
            row=0, column=0, columnspan=2, sticky="w", **pad
        )
        self.var_path = tk.StringVar()
        combo = ttk.Combobox(
            self, textvariable=self.var_path, values=options,
            state="readonly", width=60,
        )
        combo.grid(row=1, column=0, columnspan=2, sticky="ew", **pad)
        if options:
            combo.current(current)

        btn_frame = ttk.Frame(self)
        btn_frame.grid(row=2, column=0, columnspan=2, sticky="e", **pad)
        ttk.Button(btn_frame, text=t.t("cancel"), command=self._cancel).pack(side="right", padx=4)
        ttk.Button(btn_frame, text=t.t("ok"), command=self._ok).pack(side="right", padx=4)

        self.columnconfigure(1, weight=1)
        self.bind("<Return>", lambda _e: self._ok())
        self.bind("<Escape>", lambda _e: self._cancel())

    def _cancel(self) -> None:
        self.destroy()

    def _ok(self) -> None:
        self.result = self.var_path.get() or None
        self.destroy()


def _rel_parent_chain(rel_posix: str) -> list:
    """Rutas de directorios ancestros (en minusculas) de una ruta relativa
    a chars/. Ej. 'a/b/c' -> ['a', 'a/b'] (sin incluirse)."""
    parts = Path(rel_posix).parts
    return ["/".join(parts[:i]).lower() for i in range(1, len(parts))]


def _folder_ancestors(folder: Path) -> list:
    """Carpetas ancestras propias de una ruta absoluta (sin incluirse)."""
    out: list = []
    seen = {folder}
    p = folder.parent
    while p not in seen:
        out.append(p)
        seen.add(p)
        if p.parent == p:
            break
        p = p.parent
    return out


class ConfirmDuplicatesDialog(tk.Toplevel):
    """Dialogo modal con lista scrolleable para confirmar accion con
    archivos duplicados.  Devuelve True si el usuario acepta."""

    def __init__(self, parent: tk.Misc, title: str, msg_template: str, items: list[str]) -> None:
        super().__init__(parent)
        self.transient(parent)
        self.grab_set()
        self.resizable(False, False)
        self.result: bool = False

        self.title(title)

        # Separar el template en parte anterior y posterior a {}
        parts = msg_template.split("{}", 1)
        prefix = parts[0].rstrip("\n") if parts else ""
        suffix = parts[1].lstrip("\n") if len(parts) > 1 else ""

        body = ttk.Frame(self, padding=10)
        body.pack(fill="both", expand=True)

        if prefix:
            ttk.Label(body, text=prefix, justify="left", wraplength=700).pack(anchor="w")

        list_frame = ttk.Frame(body)
        list_frame.pack(fill="both", expand=True, pady=(8, 8))

        sb = ttk.Scrollbar(list_frame, orient="vertical")
        lb = tk.Listbox(
            list_frame, yscrollcommand=sb.set,
            height=min(len(items), 12), exportselection=False,
            font=("Segoe UI", 9),
        )
        sb.config(command=lb.yview)
        for item in items:
            lb.insert("end", f"  - {item}")

        lb.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        if suffix:
            ttk.Label(body, text=suffix, justify="left", wraplength=700).pack(anchor="w")

        t = I18n.instance()
        btns = ttk.Frame(body)
        btns.pack(fill="x", pady=(8, 0))
        btn_no = ttk.Button(btns, text=t.t("included_no"), command=self._no)
        btn_no.pack(side="right", padx=(5, 0))
        btn_yes = ttk.Button(btns, text=t.t("included_yes"), command=self._yes)
        btn_yes.pack(side="right")
        btn_yes.focus_set()

        self._lb = lb

        self.bind("<Return>", lambda _e: self._yes())
        self.bind("<Escape>", lambda _e: self._no())
        lb.bind("<Return>", lambda _e: self._yes())
        lb.bind("<Double-Button-1>", lambda _e: self._yes())

        self.update_idletasks()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        dw, dh = self.winfo_width(), self.winfo_height()
        dw = max(int(dw * 1.35), 520)
        self.geometry(f"{dw}x{dh}+{px + (pw - dw)//2}+{py + (ph - dh)//2}")

        self.wait_window()

    def _yes(self) -> None:
        self.result = True
        self.destroy()

    def _no(self) -> None:
        self.result = False
        self.destroy()


# ============================================================================
# ============================================================================
# Main app
# ============================================================================

class App:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.settings = _load_settings()
        I18n.instance().set_lang(self.settings.get("lang", DEFAULT_LANG))

        # Cargar sesion persistida. Si la ruta MUGEN no existe, modo nuevo proyecto.
        self.session = load_session()

        self.root.title(f"{APP_NAME} v{APP_VERSION}")
        self.root.geometry("1000x700")
        self.root.minsize(820, 560)

        self.mugen_root: Path | None = None
        self.stages_dir: Path | None = None
        self._all_stages: list = []
        self._common1_stages: set[str] = set()
        self.bank = SoundBank()
        self.audio = AudioPlayer()
        self.select_data: SelectDefData | None = None
        self._bank_scanned_root: str | None = None
        self._bank_audio_users: dict[str, list[str]] = {}
        self._bank_sys_users: dict[str, list[str]] = {}
        self._bank_sys_def: str = ""
        self._bank_row_info: dict[str, tuple[str, list[str], list[str]]] = {}
        self.var_use_select: tk.BooleanVar | None = None
        self.var_select_path: tk.StringVar | None = None
        self.lbl_select_status: ttk.Label | None = None
        self.var_filter_mode: tk.StringVar | None = None
        self.filter_mode_frame: ttk.Frame | None = None

        # Variables de la UI (se inicializan en _build_xxx)
        self.var_audio_source: tk.StringVar | None = None
        self.var_audio_file: tk.StringVar | None = None
        self.var_audio_bank_id: tk.StringVar | None = None
        self.var_volume: tk.IntVar | None = None
        self.var_change_volume: tk.BooleanVar | None = None
        self.var_loopstart: tk.StringVar | None = None
        self.var_change_loopstart: tk.BooleanVar | None = None
        self.var_loopend: tk.StringVar | None = None
        self.var_loopend_eof: tk.BooleanVar | None = None
        self.var_change_loopend: tk.BooleanVar | None = None
        self._apply_count_label: ttk.Label | None = None

        # Mapa stage -> personajes (Stage Manager)
        self._stage_char_map: dict[str, list[str]] = {}
        self._stage_char_refs: dict[str, list[str]] = {}
        self._missing_audio_bgm: dict[str, str] = {}
        self._bad_loopend_values: dict[str, int] = {}

        # Import Stages
        self._import_source_files: list[Path] = []
        self._import_dest_files: list[Path] = []

        # Widgets que necesitan refresco de idioma
        self._i18n_widgets: list[tuple[tk.Widget, str, tuple]] = []

        # Refrescos de tabla agrupados (ver _batch_refresh)
        self._batch_depth = 0
        self._pending_refresh: set[str] = set()
        self._scanning = False
        self._last_tab = 0
        safe_write.on_error = self._show_write_error

        self._build_ui()

        with self._batch_refresh():
            # Restaurar sesion si es valida
            self._restore_session()
            # Cargar banco desde la raiz (o vacio si no hay raiz)
            if self.mugen_root:
                self.bank.load(bank_path(self.mugen_root))
            self._refresh_bank_table()
        self._refresh_bank_combo()
        self._check_bank_health()

        # Refrescar textos cuando cambia el idioma
        I18n.instance().on_change(self._refresh_texts)

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    @contextmanager
    def _batch_refresh(self):
        """Agrupa los refrescos de las tablas de stages y banco: dentro del
        bloque solo se anotan y al salir se hace uno de cada. Cargar un juego
        los pedia hasta once veces seguidas."""
        self._batch_depth += 1
        try:
            yield
        finally:
            self._batch_depth -= 1
            if self._batch_depth == 0:
                pending, self._pending_refresh = self._pending_refresh, set()
                if "stages" in pending:
                    self._apply_filter()
                if "bank" in pending:
                    self._refresh_bank_table()

    def _defer_refresh(self, name: str) -> bool:
        """True si hay un _batch_refresh activo (el refresco queda anotado)."""
        if self._batch_depth:
            self._pending_refresh.add(name)
            return True
        return False

    def _show_write_error(self, path: Path, error: Exception) -> None:
        t = I18n.instance()
        messagebox.showerror(t.t("error"), t.t("write_error", str(path), str(error)))

    def _backup_or_warn(self, path: Path) -> bool:
        """Crea el backup de path. Si falla avisa y devuelve False: sin
        backup no se debe modificar el fichero."""
        try:
            ensure_backup(path, BACKUP_ROOT, self.mugen_root)
            return True
        except OSError as e:
            self._show_write_error(path, e)
            return False

    def _check_bank_health(self) -> None:
        """Comprueba si hay entradas del banco cuya ruta no apunta a un
        archivo valido y avisa al usuario."""
        t = I18n.instance()
        mugen = self.mugen_root
        if mugen is None and self.session.mugen_root:
            mugen = Path(self.session.mugen_root)

        missing = []
        for sid in self.bank.list_ids():
            entry = self.bank.get(sid)
            if entry is None:
                continue
            resolved = self._resolve_audio_path_with_mugen(entry.path, mugen)
            if resolved is None:
                missing.append((sid, entry.path))

        if missing:
            listing = "\n".join(f"  - {sid}: {p}" for sid, p in missing[:10])
            if len(missing) > 10:
                listing += f"\n  ... y {len(missing) - 10} mas"
            messagebox.showwarning(
                t.t("app_title"),
                t.t("bank_missing_info", len(missing), listing),
            )

    def _resolve_audio_path_with_mugen(
        self, path_str: str, mugen: Path | None
    ) -> Path | None:
        """Resuelve una ruta de audio probando: absoluta, relativa a mugen/sound,
        relativa a mugen, o subiendo niveles. Devuelve None si no existe."""
        p = Path(path_str)
        if p.is_file():
            return p
        if mugen:
            cand = mugen / path_str
            if cand.is_file():
                return cand
            sound_cand = mugen / "sound" / path_str
            if sound_cand.is_file():
                return sound_cand
        return None

    def _restore_session(self) -> None:
        """Restaura el estado desde session.json. Si la sesion es invalida
        o no existe, se queda en modo nuevo proyecto."""
        s = self.session

        # Restaurar backup_enabled
        if self.var_backup is not None:
            self.var_backup.set(s.backup_enabled)

        # Restaurar LocalCoord por defecto (global o sound/bgm_forge_session.json del juego)
        try:
            game_lc = ""
            if s.mugen_root:
                try:
                    from session import load_session as _load_game_session
                    gs = _load_game_session(Path(s.mugen_root))
                    game_lc = (gs.default_localcoord or "").strip()
                except Exception:
                    game_lc = ""
            raw_lc = game_lc or (getattr(s, "default_localcoord", "") or "")
            norm_lc = _normalize_localcoord(raw_lc) if raw_lc else "400,254"
            if hasattr(self, "var_import_default_lc") and self.var_import_default_lc is not None:
                self._import_lc_updating = True
                try:
                    self.var_import_default_lc.set(norm_lc if norm_lc else "400,254")
                finally:
                    self._import_lc_updating = False
        except Exception:
            pass

        # Restaurar filtro
        if s.filter_text:
            self.var_filter.set(s.filter_text)

        # Restaurar select.def path (si la sesion es valida). Si hay varios y
        # nunca se pregunto cual usar, se descarta para preguntarlo ahora.
        self._select_choice = s.select_choice or ""
        if s.mugen_root and not self._select_choice:
            from scanner_select import find_all_select_defs
            if len(find_all_select_defs(Path(s.mugen_root))) > 1:
                s.select_def_path = s.sm_path = None
        if s.select_def_path:
            p = Path(s.select_def_path)
            if p.is_file():
                self.select_data = parse_select_def(p)
                self.var_select_path.set(str(p))
                self._refresh_select_status_label()

        # Restaurar mugen_root (la sesion ya valido que existe)
        if s.mugen_root:
            self.mugen_root = Path(s.mugen_root)
            self.var_mugen.set(str(self.mugen_root))
            # Detectar stages
            candidate = self.mugen_root / "stages"
            if candidate.is_dir():
                self.stages_dir = candidate
                self.var_stages.set(str(self.stages_dir))
                # Auto-detectar select.def si la sesion no lo tenia
                if self.select_data is None:
                    self._auto_detect_select_def()
                # Restaurar use_select
                self.var_use_select.set(s.use_select)
                # Restaurar sub-filtro 'solo en select.def'
                if self.var_filter_only_in_select is not None:
                    self.var_filter_only_in_select.set(s.filter_only_in_select)
                # Restaurar modo del buscador (Stage/Music/Personaje) con
                # migracion desde sesiones antiguas (filter_only_char_stage)
                if hasattr(self, "var_filter_mode") and self.var_filter_mode is not None:
                    mode = getattr(s, "filter_mode", "") or ""
                    if mode not in ("stage", "music", "character"):
                        if getattr(s, "filter_only_char_stage", False):
                            mode = "character"
                        else:
                            mode = "stage"
                    self.var_filter_mode.set(mode)
                    if mode == "character":
                        old_char = (getattr(s, "filter_char_search", "") or "").strip()
                        if old_char and not self.var_filter.get().strip():
                            self.var_filter.set(old_char)
                # Restaurar filtro 'sin audios'
                if hasattr(self, "var_filter_only_missing_audio") and self.var_filter_only_missing_audio is not None:
                    self.var_filter_only_missing_audio.set(getattr(s, "filter_only_missing_audio", False))
                # Restaurar panel de aplicar
                self._restore_apply_panel(s)
                # Escanear
                self._rescan()
                # Auto-detectar system.def para cargar [Info] en la pestana stages
                self._auto_detect_system_def()
                # Auto-detectar common1.cns (stages programados)
                self._auto_detect_common1()
                # Auto-detectar mugenhook.ini
                self._auto_detect_mugenhook()
                # Auto-detectar select.def para Stage Manager
                self._auto_detect_stage_manager()
            else:
                # La raiz existe pero no tiene /stages/ - resetear
                self.mugen_root = None
                self.var_mugen.set("")
                self._update_backup_path_label()
                self._set_status(I18n.instance().t("no_stages_folder", str(s.mugen_root)))
                return
        else:
            # Modo nuevo proyecto
            self._set_status(I18n.instance().t("select_mugen_first"))

    def _restore_apply_panel(self, s: SessionData) -> None:
        """Restaura el estado del panel de aplicar desde la sesion."""
        if self.var_volume is not None:
            self.var_volume.set(s.apply_volume)
        if self.var_change_volume is not None:
            self.var_change_volume.set(s.apply_change_volume)
        if self.var_change_loopstart is not None:
            self.var_change_loopstart.set(s.apply_change_loopstart)
        if self.var_change_loopend is not None:
            self.var_change_loopend.set(s.apply_change_loopend)
        if self.var_loopstart is not None:
            self.var_loopstart.set(s.apply_loopstart)
        if self.var_loopend is not None:
            self.var_loopend.set(s.apply_loopend)
        if self.var_loopend_eof is not None:
            self.var_loopend_eof.set(s.apply_loopend_eof)
        if self.var_audio_source is not None:
            self.var_audio_source.set(s.apply_audio_source)
        if self.var_audio_file is not None:
            self.var_audio_file.set(s.apply_audio_file)
        if self.var_audio_bank_id is not None and s.apply_audio_bank_id:
            if s.apply_audio_bank_id in self.bank.entries:
                self.var_audio_bank_id.set(s.apply_audio_bank_id)
        
        if hasattr(s, "sm_path") and s.sm_path:
            p = Path(s.sm_path)
            if p.is_file() and hasattr(self, "var_sm_path"):
                self.var_sm_path.set(str(p))
                
        if hasattr(s, "system_path") and s.system_path:
            p = Path(s.system_path)
            if p.is_file() and hasattr(self, "var_system_path"):
                self.var_system_path.set(str(p))
                
        if hasattr(s, "hook_path") and s.hook_path:
            p = Path(s.hook_path)
            if p.is_file() and hasattr(self, "var_hook_path"):
                self.var_hook_path.set(str(p))
                
        self._refresh_apply_state()

    def _refresh_select_status_label(self) -> None:
        """Refresca el label de estado del select.def."""
        if not self.lbl_select_status:
            return
        t = I18n.instance()
        if self.select_data and self.select_data.file_path:
            n = len(self.select_data.extra_stages)
            m = len(self.select_data.char_stages)
            total = n + m
            text = (
                t.t("select_auto_detected", self.select_data.file_path.name)
                + f"  ({t.t('select_stages_count', total)})"
            )
            if self.select_data.parse_error:
                text += f"  [{self.select_data.parse_error}]"
                fg = "orange"
            else:
                fg = "green"
            self.lbl_select_status.configure(text=text, foreground=fg)

    def _new_project(self) -> None:
        """Resetea todo al estado de nuevo proyecto. Pregunta confirmacion."""
        t = I18n.instance()
        if not messagebox.askyesno(
            t.t("app_title"),
            t.t("new_project_confirm"),
        ):
            return
        clear_session()
        # Resetear todo
        self.mugen_root = None
        self.stages_dir = None
        self._all_stages = []
        self.select_data = None
        self._update_backup_path_label()
        if self.var_mugen:
            self.var_mugen.set("")
        if self.var_stages:
            self.var_stages.set("")
        if self.var_select_path:
            self.var_select_path.set("")
        if self.lbl_select_status:
            self.lbl_select_status.configure(text="")
        if self.var_use_select:
            self.var_use_select.set(False)
        if hasattr(self, "var_filter_mode") and self.var_filter_mode is not None:
            self.var_filter_mode.set("stage")
        if hasattr(self, "var_filter_only_missing_audio") and self.var_filter_only_missing_audio:
            self.var_filter_only_missing_audio.set(False)
        if hasattr(self, "var_filter_only_in_select") and self.var_filter_only_in_select:
            self.var_filter_only_in_select.set(False)
        if self.var_filter:
            self.var_filter.set("")
        if hasattr(self, "var_info_name"):
            self.var_info_name.set("")
            self.var_info_author.set("")
            self.var_info_versiondate.set("")
        if hasattr(self, "var_sm_path"):
            self.var_sm_path.set("")
        if hasattr(self, "var_cm_path"):
            self.var_cm_path.set("")
        if hasattr(self, "var_system_path"):
            self.var_system_path.set("")
        if hasattr(self, "var_hook_path"):
            self.var_hook_path.set("")
        if hasattr(self, "var_import_default_lc") and self.var_import_default_lc is not None:
            self._import_lc_updating = True
            try:
                self.var_import_default_lc.set("400,254")
            finally:
                self._import_lc_updating = False
        # Limpiar tabla
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._set_status(t.t("new_project_status"))
        # Re-crear session vacio
        self.session = SessionData()
        # Limpiar banco
        self.bank.entries.clear()
        self._refresh_bank_table()
        self._refresh_bank_combo()

    def _on_close(self) -> None:
        t = I18n.instance()
        # Verificar cambios sin guardar en Mugen-Hook
        if self._has_unsaved_hook_changes():
            resp = messagebox.askyesnocancel(
                t.t("unsaved_changes_title"),
                t.t("unsaved_changes_msg"),
            )
            if resp is None:  # Cancel
                return
            if resp:  # Yes -> guardar
                self._save_mugen_hook_all(silent=True)
        # Guardar sesion y banco antes de cerrar
        self._save_current_session()
        if self.bank.count() > 0:
            try:
                self.bank.save(bank_path(self.mugen_root))
            except OSError:
                pass
        self.audio.shutdown()
        self.root.destroy()

    def _save_current_session(self) -> None:
        """Recoge el estado actual y lo persiste."""
        s = SessionData()
        if self.mugen_root:
            s.mugen_root = str(self.mugen_root)
        if self.select_data and self.select_data.file_path:
            s.select_def_path = str(self.select_data.file_path)
        if hasattr(self, "var_cs_photos"):
            s.cs_photos = bool(self.var_cs_photos.get())
        s.select_choice = getattr(self, "_select_choice", "") or None
        if self.var_use_select is not None:
            s.use_select = self.var_use_select.get()
        if self.var_filter_only_in_select is not None:
            s.filter_only_in_select = self.var_filter_only_in_select.get()
        if hasattr(self, "var_filter_mode") and self.var_filter_mode is not None:
            mode = self.var_filter_mode.get()
            s.filter_mode = mode if mode in ("stage", "music", "character") else "stage"
        if hasattr(self, "var_filter_only_missing_audio") and self.var_filter_only_missing_audio is not None:
            s.filter_only_missing_audio = self.var_filter_only_missing_audio.get()
        if hasattr(self, "var_filter") and self.var_filter is not None:
            s.filter_text = self.var_filter.get()
        if hasattr(self, "var_backup") and self.var_backup is not None:
            s.backup_enabled = self.var_backup.get()
        try:
            s.active_tab = self.notebook.index(self.notebook.select())
        except (tk.TclError, AttributeError):
            s.active_tab = 0
        if self.var_volume is not None:
            s.apply_volume = int(self.var_volume.get())
        if self.var_change_volume is not None:
            s.apply_change_volume = self.var_change_volume.get()
        if self.var_change_loopstart is not None:
            s.apply_change_loopstart = self.var_change_loopstart.get()
        if self.var_change_loopend is not None:
            s.apply_change_loopend = self.var_change_loopend.get()
        if self.var_loopstart is not None:
            s.apply_loopstart = self.var_loopstart.get()
        if self.var_loopend is not None:
            s.apply_loopend = self.var_loopend.get()
        if self.var_loopend_eof is not None:
            s.apply_loopend_eof = self.var_loopend_eof.get()
        if self.var_audio_source is not None:
            s.apply_audio_source = self.var_audio_source.get()
        if self.var_audio_file is not None:
            s.apply_audio_file = self.var_audio_file.get()
        if self.var_audio_bank_id is not None:
            s.apply_audio_bank_id = self.var_audio_bank_id.get()
        if hasattr(self, "var_sm_path") and self.var_sm_path.get():
            s.sm_path = self.var_sm_path.get()
        if hasattr(self, "var_system_path") and self.var_system_path.get():
            s.system_path = self.var_system_path.get()
        if hasattr(self, "var_hook_path") and self.var_hook_path.get():
            s.hook_path = self.var_hook_path.get()
        if hasattr(self, "var_import_default_lc") and self.var_import_default_lc is not None:
            try:
                raw_lc = self.var_import_default_lc.get().strip()
            except (tk.TclError, AttributeError):
                raw_lc = ""
            norm_lc = _normalize_localcoord(raw_lc) if raw_lc else ""
            s.default_localcoord = norm_lc if norm_lc else "400,254"
        save_session(s, self.mugen_root)

    # ====================================================================
    # UI building
    # ====================================================================
    def _build_ui(self) -> None:
        # Top frame: banner centrado + idioma + about
        top_bar = ttk.Frame(self.root)
        top_bar.pack(fill="x", padx=10, pady=(10, 0))

        # Boton "Nuevo proyecto" a la izquierda
        btn_new = ttk.Button(
            top_bar, text=I18n.instance().t("new_project"),
            command=self._new_project,
        )
        btn_new.pack(side="left", padx=5)
        self._i18n(btn_new, "new_project")

        # Spacer izquierdo para centrar banner; dentro va el proyecto activo.
        # Con place() el texto no pide ancho y el banner no se mueve.
        self._project_box = ttk.Frame(top_bar)
        self._project_box.pack(side="left", fill="both", expand=True)
        self._project_font = tkfont.nametofont("TkDefaultFont").copy()
        self._project_font.configure(weight="bold")
        self.lbl_project = ttk.Label(self._project_box, font=self._project_font, anchor="w")
        self.lbl_project.place(x=5, rely=0.5, anchor="w")
        self.lbl_project.bind("<Enter>", self._show_project_tip)
        self.lbl_project.bind("<Leave>", lambda _e: self._hide_tooltip())
        self._project_box.bind("<Configure>", lambda _e: self._update_project_label())

        # Banner centrado
        from pathlib import Path
        banner_path = Path(__file__).parent / "assets" / "banner.png"
        self._banner_img = tk.PhotoImage(file=str(banner_path))
        lbl_banner = ttk.Label(top_bar, image=self._banner_img)
        lbl_banner.pack(side="left")
        self._show_widget_tooltip(lbl_banner, f"{APP_NAME} v{APP_VERSION}")
        # Reemplazar bindings del banner con version retardada (2 seg)
        banner_tip = [None]
        def _banner_enter(e):
            self._hide_tooltip()
            if banner_tip[0]:
                self.root.after_cancel(banner_tip[0])
            def _show():
                self._tooltip = tk.Toplevel(self.root)
                self._tooltip.wm_overrideredirect(True)
                self._tooltip.wm_geometry(f"+{e.x_root + 12}+{e.y_root + 8}")
                ttk.Label(self._tooltip, text=f"{APP_NAME} v{APP_VERSION}",
                          background="#ffffcc", foreground="#333",
                          relief="solid", borderwidth=1,
                          padding=(4, 2), font=("", 8)).pack()
            banner_tip[0] = self.root.after(2000, _show)
        def _banner_leave(e):
            if banner_tip[0]:
                self.root.after_cancel(banner_tip[0])
                banner_tip[0] = None
            self._hide_tooltip()
        lbl_banner.unbind("<Enter>")
        lbl_banner.unbind("<Leave>")
        lbl_banner.bind("<Enter>", _banner_enter)
        lbl_banner.bind("<Leave>", _banner_leave)

        # Spacer derecho: lo justo para que el banner quede en el centro de la
        # ventana; el resto del hueco es para el nombre del proyecto
        right_gap = ttk.Frame(top_bar, width=1)

        def _center_banner(_event=None) -> None:
            right = top_bar.winfo_width() - lbl_lang.winfo_x()  # idioma + acerca de
            side = (top_bar.winfo_width() - self._banner_img.width()) // 2
            right_gap.configure(width=max(1, side - right))

        btn_about = ttk.Button(
            top_bar, text=I18n.instance().t("about"),
            command=self._about_dialog,
        )
        btn_about.pack(side="right", padx=(0, 5))
        self._i18n(btn_about, "about")

        self.var_lang = tk.StringVar(value=I18n.instance().lang())
        lang_combo = ttk.Combobox(
            top_bar, textvariable=self.var_lang, values=AVAILABLE_LANGS,
            state="readonly", width=8,
        )
        lang_combo.pack(side="right")
        lbl_lang = ttk.Label(top_bar)
        lbl_lang.pack(side="right", padx=(0, 5))
        self._i18n(lbl_lang, "language")
        lang_combo.bind("<<ComboboxSelected>>", self._on_lang_change)
        # A la izquierda de idioma y acerca de, que se colocan desde la derecha
        right_gap.pack(side="right")
        top_bar.bind("<Configure>", _center_banner)
        lbl_lang.bind("<Configure>", _center_banner)  # cambia con el idioma

        # Notebook
        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=10, pady=(5, 5))

        self.tab_stages = ttk.Frame(self.notebook)
        self.tab_system = ttk.Frame(self.notebook)
        self.tab_bank = ttk.Frame(self.notebook)
        self.tab_import_stages = ttk.Frame(self.notebook)
        self.tab_mugen_hook = ttk.Frame(self.notebook)
        self.tab_stage_manager = ttk.Frame(self.notebook)
        self.tab_char_manager = ttk.Frame(self.notebook)
        self.tab_char_select = ttk.Frame(self.notebook)
        self.tab_grid_config = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_stages, text=I18n.instance().t("tab_stages"))
        self.notebook.add(self.tab_system, text=I18n.instance().t("tab_system"))
        self.notebook.add(self.tab_bank, text=I18n.instance().t("tab_bank"))
        self.notebook.add(self.tab_import_stages, text=I18n.instance().t("tab_import_stages"))
        self.notebook.add(self.tab_mugen_hook, text=I18n.instance().t("tab_mugen_hook"))
        self.notebook.add(self.tab_stage_manager, text=I18n.instance().t("tab_stage_manager"))
        self.notebook.add(self.tab_char_manager, text=I18n.instance().t("tab_char_manager"))
        self.notebook.add(self.tab_char_select, text=I18n.instance().t("tab_char_select"))
        self.notebook.add(self.tab_grid_config, text=I18n.instance().t("tab_grid_config"))

        self._build_stages_tab(self.tab_stages)
        self._build_system_tab(self.tab_system)
        self._build_bank_tab(self.tab_bank)
        self._build_import_stages_tab(self.tab_import_stages)
        self._build_mugen_hook_tab(self.tab_mugen_hook)
        self._build_stage_manager_tab(self.tab_stage_manager)
        self._build_character_manager_tab(self.tab_char_manager)
        self._build_grid_config_tab(self.tab_grid_config)
        self._build_char_select_tab(self.tab_char_select)

        self.notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        # Status bar
        self.var_status = tk.StringVar(value="")
        status_frame = ttk.Frame(self.root, relief="sunken")
        status_frame.pack(fill="x", side="bottom", padx=10, pady=(0, 5))
        ttk.Label(
            status_frame, textvariable=self.var_status, anchor="w"
        ).pack(side="left", fill="x", expand=True)
        self.var_bottom_counts = tk.StringVar(value="")
        ttk.Label(
            status_frame, textvariable=self.var_bottom_counts,
            anchor="e", foreground="gray"
        ).pack(side="right", padx=(10, 2))

        # ---- Grid Config tab data ----
        self._gc_data: list = []
        self._gc_widgets: dict[str, tuple[tk.BooleanVar, tk.StringVar]] = {}

    def _build_grid_config_tab(self, parent: ttk.Frame) -> None:
        """Pestana Grid Config: edicion de [Select Info] de system.def."""
        t = I18n.instance()

        top = ttk.Frame(parent)
        top.pack(fill="x", padx=5, pady=5)

        btn_edit_sys = tk.Button(top, text=t.t("edit_system_def"),
                                 command=self._open_system_def_editor,
                                 foreground="red")
        btn_edit_sys.pack(side="left", padx=5)
        self._i18n(btn_edit_sys, "edit_system_def")

        self.lbl_gc_status = ttk.Label(top, text="")
        self.lbl_gc_status.pack(side="left", padx=5)

        btn_gc_reload = ttk.Button(top, command=self._load_grid_config)
        self._i18n(btn_gc_reload, "sc_reload")
        btn_gc_reload.pack(side="right", padx=5)

        # Canvas + scrollbar para las filas
        canvas = tk.Canvas(parent, borderwidth=0, highlightthickness=0)
        sb = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        self._gc_inner = ttk.Frame(canvas)
        self._gc_inner.bind("<Configure>",
                            lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=self._gc_inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True, padx=(5, 0), pady=5)
        sb.pack(side="right", fill="y", pady=5)

    def _load_grid_config(self) -> None:
        """Carga [Select Info] desde system.def y reconstruye la UI."""
        from system_def import parse_select_config, KNOWN_SELECT_INFO_KEYS
        from backup import ensure_backup
        from config import BACKUP_ROOT
        t = I18n.instance()
        self._gc_data = []
        self._gc_widgets = {}

        sys_path_str = self.var_system_path.get() if hasattr(self, "var_system_path") else ""
        if not sys_path_str or not Path(sys_path_str).is_file():
            self.lbl_gc_status.configure(text=t.t("sc_no_file"), foreground="orange")
            return

        entries = parse_select_config(Path(sys_path_str))
        self._gc_data = entries

        # Limpiar inner frame
        for w in self._gc_inner.winfo_children():
            w.destroy()

        if not entries:
            ttk.Label(self._gc_inner, text=I18n.instance().t("select_info_missing")).pack()
            return

        self.lbl_gc_status.configure(
            text=f"system.def: {Path(sys_path_str).name}", foreground="green")

        known_lower = {k.lower() for k in KNOWN_SELECT_INFO_KEYS}

        for i, e in enumerate(entries):
            is_known = e.key.lower() in known_lower
            row = ttk.Frame(self._gc_inner)
            row.pack(fill="x", padx=5, pady=1)

            var_chk = tk.BooleanVar(value=not e.commented)
            chk = ttk.Checkbutton(row, variable=var_chk, width=2)
            chk.pack(side="left", padx=(0, 2))

            key_fg = "gray" if not is_known else "black"
            lbl = ttk.Label(row, text=e.key, font=("", 8, "bold"), foreground=key_fg)
            lbl.pack(side="left", padx=(0, 5))

            if not is_known:
                # Read-only display for unknown keys (checkbox + label disabled)
                chk.configure(state="disabled")
                lbl_val = ttk.Label(row, text=e.value, foreground="gray")
                lbl_val.pack(side="left", fill="x", expand=True)
                var_val = tk.StringVar(value=e.value)
                def _noop(*_a): pass
                self._gc_widgets[e.key] = (var_chk, var_val)
                continue

            SIMPLE_KEYS = {"fadein.time", "fadeout.time", "rows", "columns",
                           "wrapping", "showemptyboxes", "moveoveremptyboxes",
                           "cell.random.switchtime"}
            var_val = tk.StringVar(value=e.value)
            entry = ttk.Entry(row, textvariable=var_val, width=8)
            entry.pack(side="left", padx=(0, 2))
            if is_known and e.key.lower() in SIMPLE_KEYS:
                def _make_step(vv, delta):
                    def _step():
                        raw = vv.get().strip()
                        if raw == "":
                            if delta > 0:
                                vv.set("0")
                            return
                        try:
                            v = int(raw)
                        except ValueError:
                            return
                        if delta < 0:
                            if v <= 0:
                                vv.set("")
                            else:
                                vv.set(str(v + delta))
                        else:
                            vv.set(str(v + delta))
                    return _step
                ttk.Button(row, text="-", width=2,
                           command=_make_step(var_val, -1)).pack(side="left", padx=(0, 1))
                ttk.Button(row, text="+", width=2,
                           command=_make_step(var_val, 1)).pack(side="left")
            self._gc_widgets[e.key] = (var_chk, var_val)

            # State initial
            state = "normal" if not e.commented else "disabled"
            entry.configure(state=state)

            # Auto-save on change
            def _make_callback(k, vc, vv):
                def _cb(*_a):
                    state_cb = "normal" if vc.get() else "disabled"
                    # Update entry state
                    for w in self._gc_inner.winfo_children():
                        for child in w.winfo_children():
                            if isinstance(child, ttk.Entry) and child.cget("textvariable") == str(vv):
                                child.configure(state=state_cb)
                    self._gc_auto_save()
                return _cb

            cb = _make_callback(e.key, var_chk, var_val)
            var_chk.trace_add("write", cb)
            var_val.trace_add("write", cb)

    def _gc_auto_save(self) -> None:
        """Guarda [Select Info] con backup."""
        from system_def import write_select_config
        from backup import ensure_backup
        from config import BACKUP_ROOT
        sys_path_str = self.var_system_path.get() if hasattr(self, "var_system_path") else ""
        if not sys_path_str:
            return
        p = Path(sys_path_str)
        # Update _gc_data from widgets
        for e in self._gc_data:
            if e.key in self._gc_widgets:
                var_chk, var_val = self._gc_widgets[e.key]
                e.commented = not var_chk.get()
                e.value = var_val.get()
        if self._backup_or_warn(p):
            write_select_config(p, self._gc_data)

    # ====================================================================
    # Import Stages tab
    # ====================================================================
    def _build_import_stages_tab(self, parent: ttk.Frame) -> None:
        """Pestana para importar escenarios desde otra carpeta MUGEN."""
        t = I18n.instance()
        self.var_import_source = tk.StringVar(value="")

        # --- Top bar ---
        top = ttk.LabelFrame(parent, text="")
        top.pack(fill="x", padx=5, pady=5)
        top.columnconfigure(1, weight=1)

        self.var_import_source = tk.StringVar(value="")
        lbl_src = ttk.Label(top, text=t.t("import_source"))
        lbl_src.grid(row=0, column=0, sticky="w", padx=5, pady=5)
        self._i18n(lbl_src, "import_source")
        ttk.Entry(top, textvariable=self.var_import_source, state="readonly",
                  width=50).grid(row=0, column=1, sticky="ew", padx=5, pady=5)
        self.btn_import_browse = ttk.Button(top, text=t.t("import_browse"),
                                            command=self._pick_import_source)
        self.btn_import_browse.grid(row=0, column=2, padx=5, pady=5)
        self._i18n(self.btn_import_browse, "import_browse")

        self.var_import_dest = tk.StringVar(value="")
        lbl_dest = ttk.Label(top, text=t.t("import_dest"))
        lbl_dest.grid(row=1, column=0, sticky="w", padx=5, pady=5)
        self._i18n(lbl_dest, "import_dest")
        ttk.Entry(top, textvariable=self.var_import_dest,
                  state="readonly", width=50).grid(row=1, column=1, sticky="ew", padx=5, pady=5)

        # --- Two panes side by side ---
        panes = ttk.Frame(parent)
        panes.pack(fill="both", expand=True, padx=5, pady=5)
        panes.columnconfigure(0, weight=1)
        panes.columnconfigure(1, weight=2)
        panes.rowconfigure(0, weight=1)

        # Left: source (stages to import)
        left_frame = ttk.LabelFrame(panes, text=t.t("import_source"))
        left_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 3))
        left_frame.columnconfigure(1, weight=1)
        self._i18n(left_frame, "import_source")
        left_frame.rowconfigure(1, weight=1)

        self.var_import_source_filter = tk.StringVar(value="")
        self.var_import_source_filter.trace_add("write", lambda *_: self._filter_import_source())
        lbl_sf = ttk.Label(left_frame, text=t.t("import_filter"))
        lbl_sf.grid(row=0, column=0, sticky="w", padx=5, pady=2)
        self._i18n(lbl_sf, "import_filter")
        ttk.Entry(left_frame, textvariable=self.var_import_source_filter, width=25).grid(
            row=0, column=1, sticky="w", padx=(0, 5), pady=2)

        self._import_source_tree = ttk.Treeview(
            left_frame,
            columns=("check", "path", "date", "status", "localcoord"),
            show="headings", selectmode="extended",
        )
        self._import_source_headers = [
            ("path", "import_col_path"),
            ("date", "import_col_date"),
            ("status", "import_col_status"),
            ("localcoord", "import_col_localcoord"),
        ]
        self._import_source_tree.heading("check", text="")
        for col, key in self._import_source_headers:
            self._import_source_tree.heading(col, text=t.t(key),
                                             command=lambda c=col: self._sort_import_tree(c))
        self._import_source_tree.column("check", width=40, anchor="center")
        self._import_source_tree.column("path", width=220)
        self._import_source_tree.column("date", width=110, anchor="w")
        self._import_source_tree.column("status", width=70, anchor="center")
        self._import_source_tree.column("localcoord", width=90, anchor="center")
        self._import_source_tree.grid(row=1, column=0, columnspan=2, sticky="nsew")
        sb_r = ttk.Scrollbar(left_frame, orient="vertical",
                             command=self._import_source_tree.yview)
        self._import_source_tree.configure(yscrollcommand=sb_r.set)
        sb_r.grid(row=1, column=2, sticky="ns")
        self._import_source_tree.bind("<ButtonRelease-1>", self._on_import_source_click)
        self._import_source_tree.bind("<Button-3>", self._on_import_preview_right_click)
        self._import_source_tree.bind("<Button-2>", self._on_import_preview_right_click)
        self._import_source_tree.tag_configure("black", foreground="black")
        self._import_source_tree.tag_configure("orange", foreground="orange")
        self._import_source_tree.tag_configure("gray", foreground="gray")

        # Right: destination (current stages)
        right_frame = ttk.LabelFrame(panes, text=t.t("import_dest"))
        right_frame.grid(row=0, column=1, sticky="nsew", padx=(3, 0))
        right_frame.columnconfigure(1, weight=1)
        self._i18n(right_frame, "import_dest")
        right_frame.rowconfigure(1, weight=1)

        # Barra superior destino: buscador + selector LC pegados (sin columnas nuevas de grid)
        self.var_import_dest_filter = tk.StringVar(value="")
        self.var_import_dest_filter.trace_add("write", lambda *_: self._filter_import_dest())
        dest_topbar = ttk.Frame(right_frame)
        dest_topbar.grid(row=0, column=0, columnspan=2, sticky="ew")
        lbl_df = ttk.Label(dest_topbar, text=t.t("import_filter"))
        lbl_df.pack(side="left", padx=(5, 2), pady=2)
        self._i18n(lbl_df, "import_filter")
        ttk.Entry(dest_topbar, textvariable=self.var_import_dest_filter, width=12).pack(
            side="left", padx=(0, 5), pady=2)

        # Selector de LocalCoord por defecto (referencia del juego, por defecto 400,254)
        self.var_import_default_lc = tk.StringVar(value="400,254")
        self._import_lc_presets = ["400,254", "320,240", "640,480", "1280,720"]
        self._import_lc_updating = False
        lbl_lc = ttk.Label(dest_topbar, text=t.t("import_default_lc"))
        lbl_lc.pack(side="left", padx=(5, 2), pady=2)
        self._i18n(lbl_lc, "import_default_lc")
        self.combo_import_default_lc = ttk.Combobox(
            dest_topbar, textvariable=self.var_import_default_lc,
            values=self._import_lc_presets + [t.t("import_lc_custom")], width=12,
        )
        self.combo_import_default_lc.pack(side="left", padx=(0, 5), pady=2)
        self.var_import_default_lc.trace_add("write", lambda *_: self._on_default_lc_changed())

        self._import_dest_tree = ttk.Treeview(
            right_frame, columns=("check", "name", "date", "status", "inextra", "localcoord"), show="headings", selectmode="extended"
        )
        self._import_dest_headers = [
            ("name", "import_col_name"),
            ("date", "import_col_date"),
            ("status", "import_col_status"),
            ("inextra", "import_col_inextra"),
            ("localcoord", "import_col_localcoord"),
        ]
        self._import_dest_tree.heading("check", text="")
        for col, key in self._import_dest_headers:
            self._import_dest_tree.heading(col, text=t.t(key),
                                           command=lambda c=col: self._sort_dest_tree(c))
        self._import_dest_tree.column("check", width=40, anchor="center")
        self._import_dest_tree.column("name", width=120)
        self._import_dest_tree.column("date", width=110, anchor="w")
        self._import_dest_tree.column("status", width=60, anchor="center")
        self._import_dest_tree.column("inextra", width=80, anchor="center")
        self._import_dest_tree.column("localcoord", width=90, anchor="center")
        self._import_dest_tree.grid(row=1, column=0, columnspan=2, sticky="nsew")
        sb_l = ttk.Scrollbar(right_frame, orient="vertical",
                             command=self._import_dest_tree.yview)
        self._import_dest_tree.configure(yscrollcommand=sb_l.set)
        sb_l.grid(row=1, column=2, sticky="ns")
        self._import_dest_tree.tag_configure("black", foreground="black")
        self._import_dest_tree.tag_configure("orange", foreground="orange")
        self._import_dest_tree.tag_configure("gray", foreground="gray")
        self._import_dest_tree.tag_configure("char_stage", background="#006400", foreground="white")
        self._import_dest_tree.tag_configure("char_stage_warn", background="orange", foreground="black")
        self._import_dest_tree.tag_configure("normal", foreground="black")
        self._import_dest_tree.tag_configure("non_original", foreground="red")
        self._import_source_tree.tag_configure("char_stage", background="#006400", foreground="white")
        self._import_source_tree.tag_configure("char_stage_warn", background="orange", foreground="black")
        self._import_source_tree.tag_configure("normal", foreground="black")
        self._import_source_tree.tag_configure("non_original", foreground="red")
        self._import_dest_tree.bind("<ButtonRelease-1>", self._on_import_dest_click)
        self._import_dest_tree.bind("<Button-3>", self._on_import_dest_right_click)
        self._import_dest_tree.bind("<Button-2>", self._on_import_dest_right_click)
        self._import_dest_tree.bind("<Motion>", self._on_import_dest_motion)
        self._import_dest_tree.bind("<Leave>", lambda e: self._hide_tooltip())
        self._import_char_stage_map: dict[str, list[str]] = {}

        # --- Buttons ---
        btns = ttk.Frame(parent)
        btns.pack(fill="x", padx=5, pady=5)
        self.btn_import_copy = ttk.Button(btns, text=t.t("import_copy_sel"),
                                          command=self._import_copy_selected,
                                          state="disabled")
        self.btn_import_copy.pack(side="right")
        self._i18n(self.btn_import_copy, "import_copy_sel")

        # --- Info label ---
        self._import_info_var = tk.StringVar(value="")
        ttk.Label(parent, textvariable=self._import_info_var,
                  foreground="gray", wraplength=700, justify="left").pack(
            anchor="w", padx=10, pady=(0, 5))

        self._import_sort_key: str | None = None
        self._import_sort_rev = False
        self._import_source_meta: dict[str, tuple] = {}
        self._import_dest_meta: dict[str, tuple] = {}
        self._import_dest_status: dict[str, str] = {}
        self._import_dup_iids_source: set[str] = set()
        self._import_dup_iids_dest: set[str] = set()
        self._import_source_last_check_iid: str | None = None
        self._import_dest_last_check_iid: str | None = None
        self._load_import_origin()

    def _sort_import_tree(self, col: str) -> None:
        """Ordena el Treeview de importacion por la columna indicada.
        Alterna ascendente/descendente al hacer clic repetido."""
        if self._import_sort_key == col:
            self._import_sort_rev = not self._import_sort_rev
        else:
            self._import_sort_key = col
            self._import_sort_rev = False
        items = [(self._import_source_tree.set(kid, col), kid)
                 for kid in self._import_source_tree.get_children("")]
        items.sort(key=lambda t: t[0].lower(), reverse=self._import_sort_rev)
        for idx, (_, kid) in enumerate(items):
            self._import_source_tree.move(kid, "", idx)

    def _sort_dest_tree(self, col: str) -> None:
        """Ordena la lista de destino con toggle asc/desc."""
        if self._import_sort_key == col:
            self._import_sort_rev = not self._import_sort_rev
        else:
            self._import_sort_key = col
            self._import_sort_rev = False
        items = [(self._import_dest_tree.set(kid, col), kid)
                 for kid in self._import_dest_tree.get_children("")]
        items.sort(key=lambda t: t[0].lower(), reverse=self._import_sort_rev)
        for idx, (_, kid) in enumerate(items):
            self._import_dest_tree.move(kid, "", idx)

    def _filter_import_dest(self) -> None:
        """Filtra la lista de destino por nombre."""
        if not hasattr(self, "_import_dest_files") or not hasattr(self, "_import_dest_status"):
            return
        # asegurar mapa character actualizado
        try:
            self._update_import_char_stage_map()
        except Exception:
            pass
        t = I18n.instance()
        flt = self.var_import_dest_filter.get().lower().strip()
        self._import_dest_tree.delete(*self._import_dest_tree.get_children())
        for p in self._import_dest_files:
            if flt and flt not in p.name.lower():
                continue
            iid = str(p)
            date_str = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            raw_status = self._import_dest_status.get(iid, "")
            # determinar display_status por duplicado
            if raw_status == "⚠":
                display_status = "⚠"
            elif raw_status:
                display_status = t.t(raw_status)
            else:
                display_status = ""
            # prioridad: character verde > localcoord (solo 400,254 normal, resto rojo)
            is_char_stage = False
            try:
                if self._import_char_stage_map:
                    rel = ""
                    if self.mugen_root:
                        try:
                            rel = path_cache.relative_to(p, self.mugen_root).as_posix().lower()
                        except Exception:
                            rel = p.name.lower()
                    else:
                        rel = p.name.lower()
                    variants = {rel, rel.replace("stages/", ""), f"stages/{rel.replace('stages/', '')}", p.name.lower()}
                    is_char_stage = any(v in self._import_char_stage_map for v in variants)
            except Exception:
                is_char_stage = False
            lc_tmp = _read_localcoord(p)
            norm_tmp = _normalize_localcoord(lc_tmp) if lc_tmp else ""
            default_norm = self._get_default_lc_norm()
            if is_char_stage:
                if norm_tmp == default_norm:
                    tags = ("char_stage",)
                else:
                    tags = ("char_stage_warn",)
            elif norm_tmp == default_norm:
                tags = ("normal",)
            else:
                tags = ("non_original",)
            lc = lc_tmp
            inextra = "Sí" if self._is_in_extra(p) else "No"
            # preservar check desde meta
            check = "[ ]"
            if iid in getattr(self, "_import_dest_meta", {}):
                try:
                    # meta puede tener 5 o 6 elementos (con inextra)
                    old = self._import_dest_meta[iid]
                    check = old[0]
                except Exception:
                    check = "[ ]"
            else:
                # inicializar entrada meta si no existe
                if not hasattr(self, "_import_dest_meta"):
                    self._import_dest_meta = {}
                self._import_dest_meta[iid] = (check, date_str, raw_status, tags[0] if tags else "black", lc, inextra)
            # actualizar meta con inextra y lc actuales
            try:
                old = self._import_dest_meta[iid]
                # asegurar 6 elementos
                if len(old) == 5:
                    # viejo formato sin inextra
                    self._import_dest_meta[iid] = (check, date_str, raw_status, tags[0] if tags else "black", lc, inextra)
                else:
                    self._import_dest_meta[iid] = (check, date_str, raw_status, tags[0] if tags else "black", lc, inextra)
            except Exception:
                pass
            self._import_dest_tree.insert("", "end", iid=iid,
                                          values=(check, p.name, date_str, display_status, inextra, lc), tags=tags)

    def _filter_import_source(self) -> None:
        """Filtra la lista de origen sin perder checkboxes ni colores."""
        if not hasattr(self, "_import_source_files") or not hasattr(self, "_import_source_meta"):
            return
        t = I18n.instance()
        flt = self.var_import_source_filter.get().lower().strip()
        self._import_source_tree.delete(*self._import_source_tree.get_children())
        for p in self._import_source_files:
            iid = str(p)
            if flt and flt not in p.name.lower() and flt not in str(p).lower():
                continue
            if iid in self._import_source_meta:
                data = self._import_source_meta[iid]
                if len(data) == 5:
                    check, date_str, status, fg, lc = data
                else:
                    check, date_str, status, fg = data
                    lc = _read_localcoord(p)
                display_status = t.t(status) if status and status != "⚠" else status
                # solo default normal, resto rojo (incluye vacío)
                norm = _normalize_localcoord(lc) if lc else ""
                fg2 = "normal" if norm == self._get_default_lc_norm() else "non_original"
                self._import_source_tree.insert(
                    "", "end", iid=iid,
                    values=(check, str(p), date_str, display_status, lc),
                    tags=(fg2,),
                )
        self._update_import_copy_btn()

    def _pick_import_source(self) -> None:
        """Abre dialogo para seleccionar carpeta de origen."""
        t = I18n.instance()
        d = filedialog.askdirectory(
            title=t.t("import_source"),
            initialdir=str(self.mugen_root) if self.mugen_root else "",
        )
        if not d:
            return
        root = str(self.mugen_root) if self.mugen_root else ""
        dest = str(self.mugen_root / "stages") if self.mugen_root else ""
        nd = os.path.normpath(d)
        if nd == os.path.normpath(dest) or nd == os.path.normpath(root):
            messagebox.showwarning(t.t("warning"), t.t("import_same_folder"))
            return
        self.var_import_source.set(d)
        self._load_import_dest()

    def _is_stage_def(self, path: Path) -> bool:
        """Comprueba si un .def es de escenario (contiene [Camera] y [StageInfo])."""
        try:
            content = path.read_text(encoding="latin-1", errors="replace")
        except OSError:
            return False
        has_camera = re.search(r"^\s*\[Camera\]\s*$", content, re.MULTILINE)
        has_stageinfo = re.search(r"^\s*\[StageInfo\]\s*$", content, re.MULTILINE)
        return bool(has_camera and has_stageinfo)

    def _load_import_origin(self) -> None:
        """Carga los .def de la carpeta destino (proyecto actual)."""
        self._import_dest_tree.delete(*self._import_dest_tree.get_children())
        self.var_import_dest_filter.set("")
        if self.mugen_root:
            self.var_import_dest.set(str(self.mugen_root / "stages"))
        else:
            self.var_import_dest.set("")
            return
        stages_dir = self.mugen_root / "stages"
        if not stages_dir.is_dir():
            return
        all_defs = sorted(stages_dir.glob("**/*.def"))
        # excluir deleted_bakcup para no volver a listar borrados
        all_defs = [p for p in all_defs if "deleted_bakcup" not in p.parts and "deleted_backup" not in p.parts]
        self._import_dest_files = [p for p in all_defs if self._is_stage_def(p)]
        self._import_dest_meta.clear()
        for p in self._import_dest_files:
            date_str = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            lc = _read_localcoord(p)
            inextra = "Sí" if self._is_in_extra(p) else "No"
            iid = str(p)
            self._import_dest_meta[iid] = ("[ ]", date_str, "", "black", lc, inextra)
        self._filter_import_dest()
        self._update_import_char_stage_map()

    def _update_import_char_stage_map(self) -> None:
        """Construye mapa stage->personajes para pintar destino en verde oscuro."""
        self._import_char_stage_map.clear()
        try:
            sm_path_str = self.var_sm_path.get().strip() if hasattr(self, "var_sm_path") else ""
            if sm_path_str and Path(sm_path_str).is_file():
                from scanner_select import parse_select_def_detailed
                chars, _ = parse_select_def_detailed(Path(sm_path_str))
            elif self.mugen_root:
                from scanner_select import find_select_def, parse_select_def_detailed
                sel = find_select_def(self.mugen_root)
                if sel and sel.is_file():
                    chars, _ = parse_select_def_detailed(sel)
                else:
                    return
            else:
                return
            for c in chars:
                if not c.stage:
                    continue
                norm = c.stage.replace("\\", "/").strip().lower()
                # quitar comillas si las hubiera
                norm = norm.strip('"').strip("'")
                variants = {norm, norm.replace("stages/", ""), f"stages/{norm.replace('stages/', '')}", Path(norm).name.lower()}
                for v in variants:
                    if v:
                        self._import_char_stage_map.setdefault(v, []).append(c.name)
        except Exception:
            pass

    def _is_in_extra(self, p: Path) -> bool:
        """Devuelve True si el stage p está en ExtraStages del select.def actual."""
        try:
            # construir set normalizado de extras
            extras = getattr(self, "_sm_data_extra", None)
            if extras is None:
                # fallback: parsear select.def
                sm_path_str = self.var_sm_path.get().strip() if hasattr(self, "var_sm_path") else ""
                if sm_path_str and Path(sm_path_str).is_file():
                    from scanner_select import parse_select_def_detailed
                    _, extras = parse_select_def_detailed(Path(sm_path_str))
                elif self.mugen_root:
                    from scanner_select import find_select_def, parse_select_def_detailed
                    sel = find_select_def(self.mugen_root)
                    if sel and sel.is_file():
                        _, extras = parse_select_def_detailed(sel)
                    else:
                        return False
                else:
                    return False
            # normalizar p a relativo stages/
            try:
                rel = path_cache.relative_to(p, self.mugen_root).as_posix().lower() if self.mugen_root else p.name.lower()
            except Exception:
                rel = p.name.lower()
            variants = {rel, rel.replace("stages/", ""), f"stages/{rel.replace('stages/', '')}", p.name.lower()}
            for e in extras:
                norm = e.path.replace("\\", "/").lower()
                if norm in variants or f"stages/{norm.replace('stages/', '')}" in variants or norm.replace("stages/", "") in variants:
                    return True
            return False
        except Exception:
            return False

    def _get_default_lc_norm(self) -> str:
        """LocalCoord por defecto normalizado (referencia del juego).

        Fuente única: var_import_default_lc (Combobox en Import Stages destino),
        alimentada por sound/bgm_forge_session.json del juego o por el usuario.
        Fallback 400,254.
        """
        try:
            raw = self.var_import_default_lc.get().strip() if hasattr(self, "var_import_default_lc") else ""
        except (tk.TclError, AttributeError):
            raw = ""
        norm = _normalize_localcoord(raw) if raw else ""
        return norm if norm else _NORMALIZED_MKP

    def _get_default_lc_display(self) -> str:
        """LocalCoord por defecto para mostrar en tooltips (ej. 400,254)."""
        norm = self._get_default_lc_norm()
        return norm if norm else "400,254"

    def _on_default_lc_changed(self) -> None:
        """Valida el nuevo default, soporta Personalizado... y refresca vistas."""
        if getattr(self, "_import_lc_updating", False):
            return
        t = I18n.instance()
        try:
            raw = self.var_import_default_lc.get().strip()
        except (tk.TclError, AttributeError):
            return
        custom_label = t.t("import_lc_custom")
        if raw == custom_label:
            self._import_lc_updating = True
            try:
                from tkinter import simpledialog
                ans = simpledialog.askstring(
                    t.t("app_title"), t.t("import_lc_ask_custom"), parent=self.root,
                )
                if ans is None:
                    # cancelado: volver al valor normalizado actual
                    self.var_import_default_lc.set(self._get_default_lc_display())
                    return
                ans = ans.strip().replace("x", ",").replace("X", ",")
                if not re.match(r"^\d+\s*,\s*\d+$", ans):
                    messagebox.showwarning(t.t("warning"), t.t("import_lc_invalid"), parent=self.root)
                    self.var_import_default_lc.set(self._get_default_lc_display())
                    return
                norm = _normalize_localcoord(ans)
                if norm not in self._import_lc_presets:
                    vals = list(self.combo_import_default_lc.cget("values"))
                    if norm not in vals:
                        self.combo_import_default_lc.configure(values=[norm] + vals)
                self.var_import_default_lc.set(norm)
            finally:
                self._import_lc_updating = False
                self._refresh_import_lc_views()
                self._save_current_session()
            return
        # Validar formato N,N (tolerar espacios); si inválido, revertir
        if raw and not re.match(r"^\d+\s*,\s*\d+$", raw):
            self._import_lc_updating = True
            try:
                messagebox.showwarning(t.t("warning"), t.t("import_lc_invalid"), parent=self.root)
                self.var_import_default_lc.set(self._get_default_lc_display())
            finally:
                self._import_lc_updating = False
            return
        # Normalizar silenciosamente (400, 254 -> 400,254)
        norm = _normalize_localcoord(raw) if raw else ""
        if norm and norm != raw:
            self._import_lc_updating = True
            try:
                self.var_import_default_lc.set(norm)
            finally:
                self._import_lc_updating = False
                self._refresh_import_lc_views()
                self._save_current_session()
            return
        self._refresh_import_lc_views()
        self._save_current_session()

    def _refresh_import_lc_views(self) -> None:
        """Re-evalúa Import Stages + ExtraStages/Characters con el default actual."""
        try:
            self._filter_import_dest()
        except Exception:
            pass
        try:
            self._filter_import_source()
        except Exception:
            pass
        try:
            self._sm_rebuild_extras()
        except Exception:
            pass
        try:
            self._sm_rebuild_chars()
        except Exception:
            pass

    def _load_game_default_lc(self) -> None:
        """Carga sound/bgm_forge_session.json del juego actual en el selector.

        Si el juego no tiene archivo propio, mantiene el valor actual
        (o 400,254 si está vacío). No dispara guardado.
        """
        if not hasattr(self, "var_import_default_lc") or self.var_import_default_lc is None:
            return
        if not self.mugen_root:
            return
        try:
            from session import load_session as _load_game_session
            gs = _load_game_session(self.mugen_root)
            raw = (gs.default_localcoord or "").strip()
            if raw:
                norm = _normalize_localcoord(raw)
                if norm:
                    self._import_lc_updating = True
                    try:
                        cur_vals = list(self.combo_import_default_lc.cget("values")) if hasattr(self, "combo_import_default_lc") else list(self._import_lc_presets)
                        if norm not in cur_vals and norm not in self._import_lc_presets:
                            try:
                                self.combo_import_default_lc.configure(values=[norm] + cur_vals)
                            except (tk.TclError, AttributeError):
                                pass
                        self.var_import_default_lc.set(norm)
                    finally:
                        self._import_lc_updating = False
                    self._refresh_import_lc_views()
        except Exception:
            pass

    def _load_import_dest(self) -> None:
        """Carga los .def de la carpeta origen y los compara con destino."""
        t = I18n.instance()
        if not self._import_dest_files:
            self._load_import_origin()
        self._import_source_tree.delete(*self._import_source_tree.get_children())
        self._import_source_meta.clear()
        self._import_dest_status.clear()
        self._import_dup_iids_source.clear()
        self._import_dup_iids_dest.clear()
        src = self.var_import_source.get().strip()
        if not src:
            return
        src_dir = Path(src)
        if not src_dir.is_dir():
            return
        all_defs = sorted(src_dir.glob("**/*.def"))
        self._import_source_files = [p for p in all_defs if self._is_stage_def(p)]
        dest_names = {p.name.lower() for p in self._import_dest_files}
        dest_map = {p.name.lower(): p for p in self._import_dest_files}
        for p in self._import_source_files:
            iid = str(p)
            name = p.name
            if name.lower() in dest_map:
                dest_p = dest_map[name.lower()]
                dest_iid = str(dest_p)
                # Comparar .sff en vez de .def
                sff_src = self._resolve_sff_file(p)
                sff_dst = self._resolve_sff_file(dest_p)
                sff_diff = False
                if sff_src and sff_dst:
                    sff_diff = sff_src.stat().st_size != sff_dst.stat().st_size
                else:
                    sff_diff = dest_p.stat().st_size != p.stat().st_size
                if sff_diff:
                    status = "⚠"
                    check = "[ ]"
                    fg = "orange"
                    self._import_dup_iids_source.discard(iid)
                    self._import_dup_iids_dest.discard(dest_iid)
                    self._import_dest_status[dest_iid] = "⚠"
                else:
                    status = "import_status_dup"
                    check = "[ ]"
                    fg = "gray"
                    self._import_dup_iids_source.add(iid)
                    self._import_dup_iids_dest.add(dest_iid)
                    self._import_dest_status[dest_iid] = status
            else:
                status = ""
                check = "[ ]"
                fg = "black"
            date_str = datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            lc = _read_localcoord(p)
            self._import_source_meta[iid] = (check, date_str, status, fg, lc)
        # Reconstruir arboles desde los dicts
        self._filter_import_dest()
        self._filter_import_source()
        self._update_import_copy_btn()

    def _on_import_source_click(self, event) -> None:
        """Maneja click en la lista de origen: toggle checkbox + info. Soporta Shift+rango y fondo azul."""
        iid = self._import_source_tree.identify_row(event.y)
        if not iid:
            return
        col = self._import_source_tree.identify_column(event.x)
        is_shift = bool(event.state & 0x0001)
        if col == "#1":  # checkbox column
            tags = self._import_source_tree.item(iid, "tags")
            if "gray" in tags:
                return
            vals = list(self._import_source_tree.item(iid, "values"))
            cur = vals[0]
            new_val = "[X]" if cur == "[ ]" else "[ ]"
            if is_shift and self._import_source_last_check_iid and self._import_source_last_check_iid in self._import_source_tree.get_children():
                children = list(self._import_source_tree.get_children())
                try:
                    a = children.index(self._import_source_last_check_iid)
                    b = children.index(iid)
                except ValueError:
                    a = b = -1
                if a != -1 and b != -1:
                    lo, hi = (a, b) if a <= b else (b, a)
                    for idx in range(lo, hi + 1):
                        cid = children[idx]
                        if "gray" in self._import_source_tree.item(cid, "tags"):
                            continue
                        vals2 = list(self._import_source_tree.item(cid, "values"))
                        vals2[0] = new_val
                        self._import_source_tree.item(cid, values=vals2)
                        if cid in self._import_source_meta:
                            old = self._import_source_meta[cid]
                            self._import_source_meta[cid] = (new_val, old[1], old[2], old[3], old[4])
                    # fondo azul del rango
                    self._import_source_tree.selection_set(*[children[idx] for idx in range(lo, hi + 1)])
                    self._import_source_last_check_iid = iid
                    self._update_import_copy_btn()
                    self._show_import_info(iid)
                    return
            vals[0] = new_val
            self._import_source_tree.item(iid, values=vals)
            if iid in self._import_source_meta:
                old = self._import_source_meta[iid]
                self._import_source_meta[iid] = (new_val, old[1], old[2], old[3], old[4])
            self._import_source_tree.selection_set(iid)
            self._import_source_last_check_iid = iid
            self._update_import_copy_btn()
        else:
            # click fuera de checkbox: solo selección visual con Shift
            if is_shift and self._import_source_last_check_iid and self._import_source_last_check_iid in self._import_source_tree.get_children():
                children = list(self._import_source_tree.get_children())
                try:
                    a = children.index(self._import_source_last_check_iid)
                    b = children.index(iid)
                except ValueError:
                    a = b = -1
                if a != -1 and b != -1:
                    lo, hi = (a, b) if a <= b else (b, a)
                    self._import_source_tree.selection_set(*[children[idx] for idx in range(lo, hi + 1)])
                else:
                    self._import_source_tree.selection_set(iid)
            else:
                self._import_source_tree.selection_set(iid)
            self._import_source_last_check_iid = iid
        # Show info
        self._show_import_info(iid)

    def _on_import_dest_click(self, event) -> None:
        """Maneja click en la lista de destino: toggle checkbox y toggle En ExtraStages. Soporta Shift+rango y fondo azul."""
        iid = self._import_dest_tree.identify_row(event.y)
        if not iid:
            return
        col = self._import_dest_tree.identify_column(event.x)
        is_shift = bool(event.state & 0x0001)
        # columna inextra es #5 (check #1, name #2, date #3, status #4, inextra #5, localcoord #6)
        if col == "#5":  # En ExtraStages Sí/No
            vals = list(self._import_dest_tree.item(iid, "values"))
            # values: (check, name, date, status, inextra, lc)
            cur = vals[4]
            new_val = "No" if cur == "Sí" else "Sí"
            # toggle en ExtraStages sin cartel
            p = Path(iid)
            try:
                rel = path_cache.relative_to(p, self.mugen_root).as_posix() if self.mugen_root else p.name
            except Exception:
                rel = p.name
            rel = rel.replace("\\", "/")
            # normalizar para comparar
            norm_rel = rel.lower()
            # obtener extras actuales
            try:
                sm_path_str = self.var_sm_path.get().strip() if hasattr(self, "var_sm_path") else ""
                if sm_path_str and Path(sm_path_str).is_file():
                    sm_path = Path(sm_path_str)
                elif self.mugen_root:
                    from scanner_select import find_select_def
                    sm_path = find_select_def(self.mugen_root)
                else:
                    sm_path = None
                if sm_path and sm_path.is_file():
                    from scanner_select import parse_select_def_detailed, write_select_def, ExtraEntry
                    chars, extras = parse_select_def_detailed(sm_path)
                    # buscar si ya está
                    found_idx = -1
                    for idx, e in enumerate(extras):
                        if e.path.replace("\\", "/").lower() == norm_rel.lower() or e.path.replace("\\", "/").lower() == f"stages/{norm_rel.replace('stages/', '').lower()}" or norm_rel.lower() == e.path.replace("\\", "/").lower():
                            found_idx = idx
                            break
                        # también comparar solo nombre
                        if Path(e.path).name.lower() == Path(rel).name.lower() and e.path.replace("\\","/").lower().split("/")[-1] == Path(rel).name.lower():
                            # si el path es stages/X vs X, considerar igual si nombre coincide y uno es subpath del otro
                            pass
                    is_in = found_idx != -1
                    # si cur es Sí, está dentro, toggle a No -> quitar
                    # si cur es No, no está, toggle a Sí -> añadir
                    if cur == "Sí" and is_in:
                        # quitar
                        extras.pop(found_idx)
                    elif cur == "No" and not is_in:
                        # añadir con stages/ prefijo
                        rel_stages = rel
                        if not rel_stages.lower().startswith("stages/"):
                            rel_stages = f"stages/{rel_stages}"
                        extras.append(ExtraEntry(path=rel_stages, order=0, commented=False, raw="", tail=""))
                    else:
                        # estado inconsistente, no hacer nada
                        return
                    from backup import ensure_backup
                    from config import BACKUP_ROOT
                    if not self._backup_or_warn(sm_path):
                        return
                    if not write_select_def(sm_path, chars, extras):
                        return
                    # actualizar memoria Stage Manager
                    self._sm_data_char = chars
                    self._sm_data_extra = extras
                    try:
                        self._sm_rebuild_chars()
                    except Exception:
                        pass
                    try:
                        self._sm_rebuild_extras()
                    except Exception:
                        pass
                    # actualizar visual inextra y localcoord sigue igual
                    vals[4] = new_val
                    self._import_dest_tree.item(iid, values=vals)
                    # actualizar meta
                    if iid in self._import_dest_meta:
                        old = self._import_dest_meta[iid]
                        # old es (check, date, status, fg, lc, inextra) o (check, date, status, fg, lc)
                        try:
                            if len(old) == 6:
                                self._import_dest_meta[iid] = (old[0], old[1], old[2], old[3], old[4], new_val)
                            else:
                                # viejo formato, reconstruir
                                self._import_dest_meta[iid] = (old[0], old[1], old[2], old[3], old[4], new_val)
                        except Exception:
                            pass
                    return
            except Exception:
                return
        if col == "#1":  # checkbox column
            vals = list(self._import_dest_tree.item(iid, "values"))
            # values ahora: (check, name, date, status, inextra, lc)
            cur = vals[0]
            new_val = "[X]" if cur == "[ ]" else "[ ]"
            if is_shift and self._import_dest_last_check_iid and self._import_dest_last_check_iid in self._import_dest_tree.get_children():
                children = list(self._import_dest_tree.get_children())
                try:
                    a = children.index(self._import_dest_last_check_iid)
                    b = children.index(iid)
                except ValueError:
                    a = b = -1
                if a != -1 and b != -1:
                    lo, hi = (a, b) if a <= b else (b, a)
                    for idx in range(lo, hi + 1):
                        cid = children[idx]
                        vals2 = list(self._import_dest_tree.item(cid, "values"))
                        vals2[0] = new_val
                        self._import_dest_tree.item(cid, values=vals2)
                        if cid in self._import_dest_meta:
                            old = self._import_dest_meta[cid]
                            self._import_dest_meta[cid] = (new_val, old[1], old[2], old[3], old[4])
                    self._import_dest_tree.selection_set(*[children[idx] for idx in range(lo, hi + 1)])
                    self._import_dest_last_check_iid = iid
                    return
            vals[0] = new_val
            self._import_dest_tree.item(iid, values=vals)
            # actualizar meta
            if iid in self._import_dest_meta:
                old = self._import_dest_meta[iid]
                # old = (check, date, status, fg, lc)
                self._import_dest_meta[iid] = (new_val, old[1], old[2], old[3], old[4])
            self._import_dest_tree.selection_set(iid)
            self._import_dest_last_check_iid = iid
        else:
            if is_shift and self._import_dest_last_check_iid and self._import_dest_last_check_iid in self._import_dest_tree.get_children():
                children = list(self._import_dest_tree.get_children())
                try:
                    a = children.index(self._import_dest_last_check_iid)
                    b = children.index(iid)
                except ValueError:
                    a = b = -1
                if a != -1 and b != -1:
                    lo, hi = (a, b) if a <= b else (b, a)
                    self._import_dest_tree.selection_set(*[children[idx] for idx in range(lo, hi + 1)])
                else:
                    self._import_dest_tree.selection_set(iid)
            else:
                self._import_dest_tree.selection_set(iid)
            self._import_dest_last_check_iid = iid
            self._show_import_info(iid)

    def _on_import_dest_motion(self, event) -> None:
        """Muestra tooltip con personajes que usan el stage bajo el cursor."""
        iid = self._import_dest_tree.identify_row(event.y)
        if not iid:
            self._hide_tooltip()
            return
        try:
            p = Path(iid)
            rel = ""
            if self.mugen_root:
                try:
                    rel = path_cache.relative_to(p, self.mugen_root).as_posix().lower()
                except Exception:
                    rel = p.name.lower()
            else:
                rel = p.name.lower()
            variants = {rel, rel.replace("stages/", ""), f"stages/{rel.replace('stages/', '')}", p.name.lower()}
            names: list[str] = []
            for v in variants:
                if v in getattr(self, "_import_char_stage_map", {}):
                    names.extend(self._import_char_stage_map[v])
            if names:
                seen: set[str] = set()
                uniq: list[str] = []
                for n in names:
                    low = n.lower()
                    if low not in seen:
                        seen.add(low)
                        uniq.append(n)
                # warning si localcoord != default del juego
                try:
                    lc_w = _read_localcoord(p)
                    norm_w = _normalize_localcoord(lc_w) if lc_w else ""
                except Exception:
                    lc_w = ""
                    norm_w = ""
                default_norm = self._get_default_lc_norm()
                default_disp = self._get_default_lc_display()
                if norm_w != default_norm:
                    lc_disp = lc_w if lc_w else I18n.instance().t("empty_value")
                    tip = I18n.instance().t("lc_warning", lc_disp, default_disp) + " - " + I18n.instance().t("belongs_to", ", ".join(uniq))
                else:
                    tip = I18n.instance().t("belongs_to", ", ".join(uniq))
                # mostrar en posicion X del puntero para no salir de pantalla
                self._hide_tooltip()
                try:
                    self._tooltip = tk.Toplevel(self.root)
                    self._tooltip.wm_overrideredirect(True)
                    x = event.x_root + 12
                    y = event.y_root + 8
                    bg = "#ffcc99" if norm_w != default_norm else "#ffffcc"
                    lbl = ttk.Label(self._tooltip, text=tip, background=bg, foreground="#333", relief="solid", borderwidth=1, padding=(4, 2), font=("", 8))
                    lbl.pack()
                    self._tooltip.update_idletasks()
                    sw = self.root.winfo_screenwidth()
                    sh = self.root.winfo_screenheight()
                    w = self._tooltip.winfo_reqwidth()
                    h = self._tooltip.winfo_reqheight()
                    if x + w > sw:
                        x = max(0, sw - w - 5)
                    if y + h > sh:
                        y = max(0, event.y_root - h - 12)
                    self._tooltip.wm_geometry(f"+{x}+{y}")
                except Exception:
                    try:
                        self._tooltip.wm_geometry(f"+{event.x_root + 12}+{event.y_root + 8}")
                    except Exception:
                        pass
                return
        except Exception:
            pass
        self._hide_tooltip()

    def _on_import_dest_right_click(self, event) -> None:
        """Menu contextual en destino: marcar/desmarcar/borrar/enviar a ExtraStages + preview."""
        t = I18n.instance()
        iid = self._import_dest_tree.identify_row(event.y)
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label=t.t("import_dest_check_sel"),
                         command=lambda: self._import_dest_apply(False))
        menu.add_command(label=t.t("import_dest_uncheck_sel"),
                         command=lambda: self._import_dest_apply(True))
        menu.add_separator()
        menu.add_command(label=t.t("import_dest_delete"),
                         command=self._import_delete_dest_selected)
        menu.add_command(label=t.t("import_send_to_extra"),
                         command=self._import_send_to_extra)
        menu.add_separator()
        menu.add_command(label=t.t("ctx_preview_stage"),
                         command=lambda: self._on_import_preview_right_click(event) if iid else None)
        menu.tk_popup(event.x_root, event.y_root)
        menu.grab_release()

    def _import_dest_apply(self, uncheck: bool) -> None:
        """Marca/desmarca solo los seleccionados (fondo azul). No marca todo si no hay selección."""
        target_val = "[ ]" if uncheck else "[X]"
        sel = self._import_dest_tree.selection()
        if sel:
            targets = list(sel)
        else:
            # sin selección azul: para desmarcar usar los que ya están con [X], para marcar no hacer nada
            if uncheck:
                targets = [kid for kid in self._import_dest_tree.get_children() if list(self._import_dest_tree.item(kid, "values"))[0] == "[X]"]
                if not targets:
                    return
            else:
                return
        for kid in targets:
            vals = list(self._import_dest_tree.item(kid, "values"))
            vals[0] = target_val
            self._import_dest_tree.item(kid, values=vals)
            if kid in self._import_dest_meta:
                old = self._import_dest_meta[kid]
                self._import_dest_meta[kid] = (target_val, old[1], old[2], old[3], old[4])

    def _import_send_to_extra(self) -> None:
        """Envía los stages seleccionados (checks o azules) a ExtraStages del select.def sin duplicar."""
        t = I18n.instance()
        # recolectar seleccionados: checks [X] o selección azul
        targets: list[Path] = []
        for kid in self._import_dest_tree.get_children():
            vals = self._import_dest_tree.item(kid, "values")
            if vals and vals[0] == "[X]":
                p = Path(kid)
                if p.is_file():
                    targets.append(p)
        if not targets:
            sel = self._import_dest_tree.selection()
            for iid in sel:
                p = Path(iid)
                if p.is_file():
                    targets.append(p)
        if not targets:
            # si no hay checks ni azules, usar fila bajo cursor si hay
            # fallback: intentar con la fila bajo el mouse no disponible aquí, solo avisar
            messagebox.showwarning(t.t("warning"), t.t("ctx_no_selection"))
            return
        if not self.mugen_root:
            messagebox.showwarning(t.t("warning"), t.t("select_mugen_first"))
            return
        # resolver select.def actual (mismo formato que ExtraStages)
        sm_path: Path | None = None
        sm_path_str = self.var_sm_path.get().strip() if hasattr(self, "var_sm_path") else ""
        if sm_path_str and Path(sm_path_str).is_file():
            sm_path = Path(sm_path_str)
        elif self.mugen_root:
            from scanner_select import find_select_def
            sm_path = find_select_def(self.mugen_root)
        if not sm_path or not sm_path.is_file():
            messagebox.showwarning(t.t("warning"), t.t("import_no_select"))
            return
        from scanner_select import parse_select_def_detailed, write_select_def, ExtraEntry
        try:
            chars, extras = parse_select_def_detailed(sm_path)
        except Exception as e:
            messagebox.showerror(t.t("error"), str(e))
            return
        # construir set normalizado de extras existentes
        extra_set = {e.path.replace("\\", "/").lower() for e in extras}
        # también considerar variantes con/sin stages/
        extra_set_variants = set()
        for e in extras:
            norm = e.path.replace("\\", "/").lower()
            extra_set_variants.add(norm)
            extra_set_variants.add(norm.replace("stages/", ""))
            extra_set_variants.add(f"stages/{norm.replace('stages/', '')}")
        added = 0
        for p in targets:
            try:
                rel = path_cache.relative_to(p, self.mugen_root).as_posix()
            except Exception:
                rel = p.name
            rel = rel.replace("\\", "/")
            # formato tradicional de ExtraStages: stages/... con / y sin \,
            if not rel.lower().startswith("stages/"):
                rel_stages = f"stages/{rel}"
            else:
                rel_stages = rel
            norm_rel = rel_stages.replace("\\", "/").lower()
            # verificar duplicado (con variantes)
            variants = {norm_rel, norm_rel.replace("stages/", ""), f"stages/{norm_rel.replace('stages/', '')}", Path(rel_stages).name.lower()}
            if any(v in extra_set_variants for v in variants):
                continue
            # agregar al final con formato tradicional
            extras.append(ExtraEntry(path=rel_stages, order=0, commented=False, raw="", tail=""))
            extra_set.add(norm_rel)
            extra_set_variants.add(norm_rel)
            extra_set_variants.add(norm_rel.replace("stages/", ""))
            extra_set_variants.add(f"stages/{norm_rel.replace('stages/', '')}")
            added += 1
        if added == 0:
            messagebox.showinfo(t.t("app_title"), t.t("stage_dup_extra"))
            return
        from backup import ensure_backup
        from config import BACKUP_ROOT
        if not self._backup_or_warn(sm_path):
            return
        try:
            if not write_select_def(sm_path, chars, extras):
                return
        except OSError as e:
            messagebox.showerror(t.t("error"), str(e))
            return
        # refrescar Stage Manager y dest inextra
        self._sm_data_char = chars
        self._sm_data_extra = extras
        try:
            self._sm_rebuild_chars()
        except Exception:
            pass
        try:
            self._sm_rebuild_extras()
        except Exception:
            pass
        # refrescar inextra en dest
        self._filter_import_dest()
        messagebox.showinfo(t.t("app_title"), t.t("import_copied", added))

    def _import_delete_dest_selected(self) -> None:
        """Borra los stages marcados en destino: mueve a stages/deleted_bakcup y limpia select.def."""
        t = I18n.instance()
        # debug log
        try:
            with open(r"I:\MUGEN\BGM FORGE\delete_debug.log", "a", encoding="utf-8") as _dbg:
                _dbg.write(f"\n[DELETE] called at {datetime.now()} mugen_root={self.mugen_root}\n")
        except Exception:
            pass
        # recolectar marcados
        to_delete: list[Path] = []
        for kid in self._import_dest_tree.get_children():
            vals = self._import_dest_tree.item(kid, "values")
            if vals and vals[0] == "[X]":
                p = Path(kid)
                if p.is_file():
                    to_delete.append(p)
        try:
            with open(r"I:\MUGEN\BGM FORGE\delete_debug.log", "a", encoding="utf-8") as _dbg:
                _dbg.write(f"  checked [X] count={len(to_delete)} kids={len(list(self._import_dest_tree.get_children()))}\n")
                _dbg.write(f"  selection={self._import_dest_tree.selection()}\n")
                for kid in self._import_dest_tree.get_children():
                    vals = self._import_dest_tree.item(kid, "values")
                    if vals and vals[0] == "[X]":
                        _dbg.write(f"    checked kid={kid} vals={vals}\n")
        except Exception:
            pass
        if not to_delete:
            # si no hay marcados con [X], intentar usar seleccion visual (fallback)
            sel = self._import_dest_tree.selection()
            for iid in sel:
                p = Path(iid)
                if p.is_file():
                    to_delete.append(p)
        if not to_delete:
            messagebox.showwarning(t.t("warning"), t.t("ctx_no_selection"))
            return
        if not self.mugen_root:
            messagebox.showwarning(t.t("warning"), t.t("select_mugen_first"))
            return
        if not messagebox.askyesno(t.t("app_title"), t.t("import_delete_confirm", len(to_delete))):
            try:
                with open(r"I:\MUGEN\BGM FORGE\delete_debug.log", "a", encoding="utf-8") as _dbg:
                    _dbg.write(f"  first confirm No -> abort\n")
            except Exception:
                pass
            return
        try:
            with open(r"I:\MUGEN\BGM FORGE\delete_debug.log", "a", encoding="utf-8") as _dbg:
                _dbg.write(f"  first confirm Yes\n")
        except Exception:
            pass
        # Comprobar si estan en select.def / characters
        sm_path_str = self.var_sm_path.get().strip() if hasattr(self, "var_sm_path") else ""
        in_use_lines: list[str] = []
        chars = []
        extras = []
        sm_path: Path | None = None
        if sm_path_str and Path(sm_path_str).is_file():
            sm_path = Path(sm_path_str)
            from scanner_select import parse_select_def_detailed
            chars, extras = parse_select_def_detailed(sm_path)
            # construir sets normalizados
            extra_set = {e.path.replace("\\", "/").lower() for e in extras}
            char_stage_map: dict[str, list[str]] = {}
            for c in chars:
                if c.stage:
                    key = c.stage.replace("\\", "/").lower()
                    char_stage_map.setdefault(key, []).append(c.name)
            for p in to_delete:
                try:
                    rel = path_cache.relative_to(p, self.mugen_root)
                    rel_posix = rel.as_posix().lower()
                except Exception:
                    rel_posix = p.name.lower()
                    rel = Path(p.name)
                variants = {rel_posix, rel_posix.replace("stages/", ""), f"stages/{rel_posix.replace('stages/', '')}", p.name.lower()}
                for v in list(variants):
                    if v in extra_set:
                        in_use_lines.append(f"{p.name} -> [ExtraStages] {v}")
                        break
                for k, names in char_stage_map.items():
                    if any(v == k or v.replace("stages/", "") == k.replace("stages/", "") for v in variants):
                        in_use_lines.append(f"{p.name} -> character(s): {', '.join(names)}")
                        break
        if in_use_lines:
            try:
                with open(r"I:\MUGEN\BGM FORGE\delete_debug.log", "a", encoding="utf-8") as _dbg:
                    _dbg.write(f"  in_use_lines={in_use_lines}\n")
            except Exception:
                pass
            # resumido si son muchos para que se vean los botones
            if len(in_use_lines) > 12:
                try:
                    dlg = ConfirmDuplicatesDialog(self.root, t.t("warning"), t.t("import_delete_in_use", "{}"), in_use_lines)
                    do_clean = dlg.result
                except Exception:
                    summary = "\n".join(f"  - {l}" for l in in_use_lines[:10]) + f"\n  ... y {len(in_use_lines)-10} más"
                    do_clean = messagebox.askyesno(t.t("warning"), t.t("import_delete_in_use", summary))
            else:
                do_clean = messagebox.askyesno(t.t("warning"), t.t("import_delete_in_use", "\n".join(f"  - {l}" for l in in_use_lines)))
            try:
                with open(r"I:\MUGEN\BGM FORGE\delete_debug.log", "a", encoding="utf-8") as _dbg:
                    _dbg.write(f"  second confirm do_clean={do_clean} (total in_use={len(in_use_lines)})\n")
            except Exception:
                pass
            if do_clean and sm_path is not None:
                try:
                    # filtrar extras
                    del_set = set()
                    for p in to_delete:
                        try:
                            rel = path_cache.relative_to(p, self.mugen_root).as_posix().lower()
                        except Exception:
                            rel = p.name.lower()
                        del_set.add(rel)
                        del_set.add(rel.replace("stages/", ""))
                        del_set.add(f"stages/{rel.replace('stages/', '')}")
                        del_set.add(p.name.lower())
                    new_extras = [e for e in extras if e.path.replace("\\", "/").lower() not in del_set]
                    # limpiar stages de personajes
                    for c in chars:
                        if c.stage:
                            norm = c.stage.replace("\\", "/").lower()
                            if norm in del_set or f"stages/{norm.replace('stages/', '')}" in del_set or norm.replace("stages/", "") in del_set:
                                c.stage = ""
                                c.includestages = False
                    from backup import ensure_backup
                    from config import BACKUP_ROOT
                    from scanner_select import write_select_def
                    # Si select.def no se pudo limpiar, no mover los ficheros
                    if not self._backup_or_warn(sm_path):
                        return
                    if not write_select_def(sm_path, chars, new_extras):
                        return
                    # refrescar Stage Manager en memoria
                    self._sm_data_char = chars
                    self._sm_data_extra = new_extras
                    try:
                        self._sm_rebuild_chars()
                    except Exception:
                        pass
                    try:
                        self._sm_rebuild_extras()
                    except Exception:
                        pass
                except Exception as e:
                    try:
                        with open(r"I:\MUGEN\BGM FORGE\delete_debug.log", "a", encoding="utf-8") as _dbg:
                            _dbg.write(f"  ERROR cleaning select.def: {e}\n")
                    except Exception:
                        pass
        else:
            try:
                with open(r"I:\MUGEN\BGM FORGE\delete_debug.log", "a", encoding="utf-8") as _dbg:
                    _dbg.write(f"  no in_use_lines or do_clean=False, proceeding to move\n")
            except Exception:
                pass
        # mover ficheros a stages/deleted_bakcup (typo a proposito: deleted_bakcup)
        deleted_root = self.mugen_root / "stages" / "deleted_bakcup"
        try:
            with open(r"I:\MUGEN\BGM FORGE\delete_debug.log", "a", encoding="utf-8") as _dbg:
                _dbg.write(f"  moving to {deleted_root} to_delete={len(to_delete)}\n")
        except Exception:
            pass
        try:
            deleted_root.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            messagebox.showerror(t.t("error"), str(e))
            return
        moved = 0
        errors: list[str] = []
        for p in to_delete:
            # mover .def, .sff mismo basename, .snd mismo basename
            candidates: list[Path] = [p]
            # sff mismo basename
            sff_same = p.with_suffix(".sff")
            if sff_same.is_file() and sff_same != p:
                candidates.append(sff_same)
            # sff resuelto via spr=
            sff_resolved = self._resolve_sff_file(p)
            if sff_resolved and sff_resolved.is_file() and sff_resolved not in candidates:
                candidates.append(sff_resolved)
            # snd mismo basename
            snd_same = p.with_suffix(".snd")
            if snd_same.is_file() and snd_same not in candidates:
                candidates.append(snd_same)
            # tambien .snd resuelto? por si acaso, mismo basename ya cubre
            for src in candidates:
                if not src.is_file():
                    continue
                # preservar subdirectorio dentro de deleted_bakcup
                try:
                    stages_dir = (self.mugen_root / "stages").resolve()
                    rel = src.resolve().relative_to(stages_dir)
                    dest = deleted_root / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                except Exception:
                    dest = deleted_root / src.name
                # evitar colision
                if dest.exists():
                    base = dest.stem
                    suffix = dest.suffix
                    idx = 1
                    while dest.exists():
                        dest = dest.parent / f"{base}_{idx}{suffix}"
                        idx += 1
                try:
                    shutil.move(str(src), str(dest))
                    moved += 1
                except OSError as e:
                    errors.append(f"{src.name}: {e}")
        try:
            with open(r"I:\MUGEN\BGM FORGE\delete_debug.log", "a", encoding="utf-8") as _dbg:
                _dbg.write(f"  moved={moved} errors={errors} deleted_root exists={deleted_root.exists()}\n")
        except Exception:
            pass
        # refrescar listas
        self._load_import_origin()
        # si habia origen cargado, recargar comparacion
        if self.var_import_source.get().strip():
            self._load_import_dest()
        msg = t.t("import_moved", moved, deleted_root)
        if errors:
            msg += "\n" + "\n".join(errors)
        self._import_info_var.set(msg)
        messagebox.showinfo(t.t("app_title"), msg)

    def _update_import_copy_btn(self) -> None:
        """Habilita/deshabilita el boton Copiar segun si hay seleccionados."""
        has_sel = False
        for iid in self._import_source_tree.get_children():
            vals = self._import_source_tree.item(iid, "values")
            if vals[0] == "[X]":
                has_sel = True
                break
        self.btn_import_copy.configure(state="normal" if has_sel else "disabled")

    def _show_import_info(self, iid: str) -> None:
        """Muestra informacion del stage seleccionado."""
        t = I18n.instance()
        src_path = Path(iid)
        name = src_path.name
        dest_path = self.mugen_root / "stages" / name if self.mugen_root else None
        lines = [f"{name}"]
        lines.append(f"  Origen: {src_path} ({src_path.stat().st_size} bytes)")
        if dest_path and dest_path.is_file():
            lines.append(f"  Destino: {dest_path} ({dest_path.stat().st_size} bytes)")
            if src_path.stat().st_size == dest_path.stat().st_size:
                lines.append(f"  \u2192 {t.t('import_status_dup')}")
            else:
                lines.append(f"  \u2192 {t.t('import_status_diff')}")
        else:
            lines.append(f"  \u2192 {t.t('import_status_new')}")
        self._import_info_var.set("\n".join(lines))

    def _import_copy_selected(self) -> None:
        """Copia los stages seleccionados al destino."""
        t = I18n.instance()
        src_root = Path(self.var_import_source.get().strip())
        dest_stages = self.mugen_root / "stages" if self.mugen_root else Path()
        dest_map = {p.name.lower(): p for p in self._import_dest_files}
        copied = 0
        errors: list[str] = []
        copied_paths: list[Path] = []
        skipped: list[str] = []
        for iid in self._import_source_tree.get_children():
            vals = self._import_source_tree.item(iid, "values")
            if vals[0] != "[X]":
                continue
            src_path = Path(iid)
            name = src_path.name
            # Saltar solo si es duplicado exacto (mismo nombre y tamaño)
            if name.lower() in dest_map and dest_map[name.lower()].stat().st_size == src_path.stat().st_size:
                continue
            # Verificar si .def o .sff ya existen en el destino
            try:
                rel = src_path.resolve().relative_to(src_root.resolve())
            except (ValueError, OSError):
                rel = Path(src_path.name)
            rel_str = rel.as_posix()
            if rel_str.startswith("stages/"):
                rel = Path(rel_str[len("stages/"):])
            sub_dir = rel.parent
            dst_dir = dest_stages / sub_dir if sub_dir and str(sub_dir) != "." else dest_stages
            dst_def = dst_dir / src_path.name
            if dst_def.exists():
                skipped.append(name)
                continue
            sff_path = self._resolve_sff_file(src_path)
            if sff_path and sff_path.is_file():
                dst_sff = dst_dir / sff_path.name
                if dst_sff.exists():
                    skipped.append(name)
                    continue
            if not self._copy_stage_files(src_path):
                errors.append(t.t("import_copy_error", name, self._last_copy_error))
                continue
            copied += 1
            copied_paths.append(src_path)
            # Marcar como duplicado inmediatamente en la tabla de origen
            if self._import_source_tree.exists(iid):
                date_str = datetime.fromtimestamp(src_path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
                lc = _read_localcoord(src_path)
                self._import_source_tree.item(iid, values=("[ ]", str(src_path), date_str, t.t("import_status_dup"), lc), tags=("gray",))
        # Copiar archivos de audio de los stages copiados
        overwrite_audio: bool | None = None
        for src_def in copied_paths:
            # Calcular dst_def igual que en _copy_stage_files
            src_root = Path(self.var_import_source.get().strip())
            try:
                rel = src_def.resolve().relative_to(src_root.resolve())
            except (ValueError, OSError):
                rel = Path(src_def.name)
            rel_str = rel.as_posix()
            if rel_str.startswith("stages/"):
                rel = Path(rel_str[len("stages/"):])
            sub_dir = rel.parent
            dest_stages = self.mugen_root / "stages" if self.mugen_root else Path()
            dst_dir = dest_stages / sub_dir if sub_dir and str(sub_dir) != "." else dest_stages
            dst_def = dst_dir / src_def.name
            audio_ok, overwrite_audio = self._copy_stage_audio(src_def, dst_def, overwrite_audio)
            if not audio_ok:
                errors.append(t.t("import_copy_error", src_def.name, t.t("import_audio_failed")))
        if copied:
            # Preguntar si agregar a [ExtraStages]
            if messagebox.askyesno(t.t("app_title"), t.t("import_ask_extra", copied)):
                sm_path = self.var_sm_path.get().strip()
                if sm_path:
                    from scanner_select import parse_select_def_detailed, write_select_def, ExtraEntry
                    from backup import ensure_backup
                    try:
                        chars, extras = parse_select_def_detailed(Path(sm_path))
                        for src_def in copied_paths:
                            src_root = Path(self.var_import_source.get().strip())
                            try:
                                rel = src_def.resolve().relative_to(src_root.resolve())
                            except (ValueError, OSError):
                                rel = Path(src_def.name)
                            rel_str = rel.as_posix()
                            if rel_str.startswith("stages/"):
                                rel_str = rel_str[len("stages/"):]
                            path = f"stages/{rel_str}"
                            if not any(ex.path.lower() == path.lower() for ex in extras):
                                extras.append(ExtraEntry(
                                    path=path, order=0, commented=False, raw="", tail=""))
                        ensure_backup(Path(sm_path), BACKUP_ROOT, self.mugen_root)
                        write_select_def(Path(sm_path), chars, extras)
                        if hasattr(self, '_sm_data_char'):
                            self._sm_data_char = chars
                            self._sm_data_extra = extras
                            if hasattr(self, '_sm_rebuild_extras'):
                                self._sm_rebuild_extras()
                    except Exception:
                        pass
                else:
                    messagebox.showwarning(t.t("warning"), t.t("import_no_select"))
            self._load_import_origin()
            self._load_import_dest()
        if skipped:
            messagebox.showwarning(t.t("app_title"),
                t.t("import_skip_existing", "\n".join(f"  - {s}" for s in skipped)))
        msg = t.t("import_copied", copied) if copied else ""
        if errors:
            msg += "\n" + "\n".join(errors)
        self._import_info_var.set(msg)

    def _parse_sff_from_def(self, def_path: Path) -> str | None:
        """Extrae la ruta del .sff desde un .def (linea spr = ...).
        Ignora comentarios ';' e identifica mayusculas/minusculas.
        """
        if not def_path or not def_path.is_file():
            return None
        try:
            from scanner import read_text_with_encoding
            content, _, _ = read_text_with_encoding(def_path)
        except Exception:
            try:
                content = def_path.read_text(encoding="latin-1", errors="replace")
            except Exception:
                return None

        for line in content.splitlines():
            clean_line = line.split(";")[0].strip()
            if not clean_line or "=" not in clean_line:
                continue
            k, v = clean_line.split("=", 1)
            if k.strip().lower() == "spr":
                sff_val = v.strip().strip('"').strip("'")
                if sff_val:
                    return sff_val
        return None

    def _resolve_sff_file(self, def_path: Path) -> Path | None:
        """Encuentra el archivo .sff real leyendo el .def o probando rutas alternativas."""
        if not def_path or not def_path.is_file():
            return None

        def_dir = def_path.resolve().parent
        sff_rel = self._parse_sff_from_def(def_path)
        candidates: list[Path] = []

        if sff_rel:
            clean_rel = Path(sff_rel.replace("\\", "/"))

            # 1. Relativo al directorio del .def
            candidates.append(def_dir / clean_rel)

            # 2. Mismo directorio del .def usando solo el nombre del .sff
            candidates.append(def_dir / clean_rel.name)

            # 3. Relativo a mugen_root si esta configurado
            if hasattr(self, "mugen_root") and self.mugen_root and self.mugen_root.is_dir():
                m_root = self.mugen_root.resolve()
                candidates.append(m_root / clean_rel)
                candidates.append(m_root / "stages" / clean_rel)
                candidates.append(m_root / "stages" / clean_rel.name)

            # 4. Relativo a la carpeta fuente de importacion si existe
            if hasattr(self, "var_import_source"):
                src_val = self.var_import_source.get().strip()
                if src_val:
                    src_root = Path(src_val).resolve()
                    if src_root.is_dir():
                        candidates.append(src_root / clean_rel)
                        candidates.append(src_root / "stages" / clean_rel)
                        candidates.append(src_root / "stages" / clean_rel.name)

        # 5. Mismo nombre que el .def pero con extension .sff
        candidates.append(def_path.with_suffix(".sff"))
        candidates.append(def_dir / f"{def_path.stem}.sff")

        for cand in candidates:
            try:
                if cand.is_file():
                    return cand
            except Exception:
                pass

        # 6. Fallback final: si hay un unico .sff en el directorio del .def
        try:
            sff_files = list(def_dir.glob("*.sff"))
            if len(sff_files) == 1:
                return sff_files[0]
        except Exception:
            pass

        return None

    def _copy_stage_files(self, src_def: Path) -> bool:
        """Copia el .def y su .sff al destino preservando subcarpetas."""
        t = I18n.instance()
        dest_stages = self.mugen_root / "stages" if self.mugen_root else None
        if not dest_stages or not dest_stages.is_dir():
            self._last_copy_error = t.t("no_dest_folder")
            return False
        # Calcular subcarpeta relativa desde la raiz origen
        src_root = Path(self.var_import_source.get().strip())
        try:
            rel = src_def.resolve().relative_to(src_root.resolve())
        except (ValueError, OSError):
            rel = Path(src_def.name)
        # Si la ruta relativa empieza con "stages/", quitarlo
        rel_str = rel.as_posix()
        if rel_str.startswith("stages/"):
            rel = Path(rel_str[len("stages/"):])
        sub_dir = rel.parent
        dest_dir = dest_stages / sub_dir if sub_dir and str(sub_dir) != "." else dest_stages
        dest_dir.mkdir(parents=True, exist_ok=True)
        try:
            dst_def = dest_dir / src_def.name
            shutil.copy2(src_def, dst_def)
        except OSError as e:
            self._last_copy_error = str(e)
            return False
        # Parse and copy SFF
        sff_path = self._resolve_sff_file(src_def)
        if sff_path and sff_path.is_file():
            try:
                dst_sff = dest_dir / sff_path.name
                shutil.copy2(sff_path, dst_sff)
                # Update spr line in copied def
                if sub_dir and str(sub_dir) != ".":
                    new_spr = f"stages/{sub_dir.as_posix()}/{sff_path.name}"
                else:
                    new_spr = f"stages/{sff_path.name}"
                raw = dst_def.read_bytes()
                content, enc, _le = decode_with_encoding(raw)
                content = re.sub(
                    r"^[ \t]*spr[ \t]*=[^\r\n]*",
                    lambda _m: f"spr = {new_spr}",
                    content,
                    count=1, flags=re.MULTILINE | re.IGNORECASE
                )
                safe_write.write_text(dst_def, content, enc, expected=raw)
            except (OSError, UnicodeError) as e:
                self._last_copy_error = str(e)
                return False
        else:
            self._last_copy_error = t.t("import_parse_sff_error", src_def.name)
        return True

    def _copy_stage_audio(self, src_def: Path, dst_def: Path,
                           overwrite: bool | None) -> tuple[bool, bool | None]:
        """Copia el audio referenciado en bgm= del .def al destino.
        overwrite: None=no preguntado, True=si, False=no.
        Devuelve (éxito, overwrite_actualizado)."""
        from scanner import parse_music_block
        music, _, _, _, _ = parse_music_block(src_def)
        if not music or not music.bgmusic:
            return True, overwrite

        bgm = music.bgmusic
        bgm_clean = bgm.replace("\\", "/")

        # Determinar ruta relativa dentro de sound/
        if bgm_clean.startswith("sound/"):
            bgm_rel = bgm_clean[len("sound/"):]
        elif bgm_clean.startswith("stages/"):
            bgm_rel = bgm_clean[len("stages/"):]
        else:
            bgm_rel = bgm_clean

        # Resolver archivo fuente
        src_parent = src_def.resolve().parent
        candidates = [
            src_parent / bgm,
            src_parent / bgm_rel,
            src_parent / bgm_rel.split("/")[-1],
        ]
        src_root = Path(self.var_import_source.get().strip())
        candidates.append(src_root / bgm)
        candidates.append(src_root / f"sound/{bgm_rel}")

        audio_src = None
        for c in candidates:
            if c.is_file():
                audio_src = c
                break

        if not audio_src:
            return True, overwrite  # audio no encontrado, no es error fatal

        if not self.mugen_root:
            return True, overwrite
        dst_sound = self.mugen_root / "sound"
        dst_dir = dst_sound
        if "/" in bgm_rel:
            dst_dir = dst_sound / Path(bgm_rel).parent
        dst_dir.mkdir(parents=True, exist_ok=True)
        dst_audio = dst_dir / Path(bgm_rel).name

        if dst_audio.exists():
            if overwrite is None:
                if not messagebox.askyesno(
                    I18n.instance().t("app_title"),
                    I18n.instance().t("import_audio_exists", dst_audio.name),
                ):
                    return True, False  # saltear todos
                overwrite = True

        try:
            shutil.copy2(audio_src, dst_audio)
        except OSError:
            return False, overwrite

        # Actualizar bgm en .def copiado solo si no empezaba con sound/
        if not bgm_clean.startswith("sound/"):
            new_bgm = f"sound/{bgm_rel}"
            try:
                raw = dst_def.read_bytes()
                content, enc, _le = decode_with_encoding(raw)
                content = re.sub(
                    r"^[ \t]*(bgm(?:usic)?)[ \t]*=[^\r\n]*",
                    lambda m: f"{m.group(1)} = {new_bgm}",
                    content, count=1, flags=re.MULTILINE | re.IGNORECASE,
                )
                safe_write.write_text(dst_def, content, enc, expected=raw)
            except (OSError, UnicodeError) as e:
                self._show_write_error(dst_def, e)

        return True, overwrite

    def _on_tab_changed(self, event=None) -> None:
        """Auto-detecta y refresca al cambiar de pestana."""
        idx = self.notebook.index(self.notebook.select())
        previous, self._last_tab = self._last_tab, idx
        # Al arrancar llega un evento sin cambio real: la sesion ya escaneo
        if idx == 0 and previous != 0 and self.mugen_root:  # Stages tab - refresh data
            self.root.after(100, self._refresh_stages_tab)
        if idx == 1 and not self.var_system_path.get():
            self._auto_detect_system_def()
        if idx == 2 and self.mugen_root:  # Bank tab - auto-escanear audios nuevos
            self.root.after(100, self._auto_scan_bank)
        if idx == 3:  # Import Stages tab
            self.root.after(100, self._load_import_origin)
            if self.var_import_source.get().strip():
                self.root.after(200, self._load_import_dest)
        if idx == 4:  # Mugen-Hook tab
            self._auto_detect_mugenhook()
        if idx == 5 and not self.var_sm_path.get():  # Stage Manager tab
            self._auto_detect_stage_manager()
        if idx == 6 and self.var_sm_path.get():  # Character Manager tab
            self._load_character_manager()
        if idx == 7:  # Character Select tab
            self._load_char_select()
        if idx == 8:  # Grid Config tab
            self._load_grid_config()

    def _refresh_stages_tab(self) -> None:
        """Refresca la pestaña Lista de stages como el boton Auto."""
        if self.mugen_root and not self._scanning:
            candidate = self.mugen_root / "stages"
            if candidate.is_dir():
                self._auto_stages()

    def _about_dialog(self) -> None:
        """Muestra el dialogo Acerca de."""
        t = I18n.instance()
        d = tk.Toplevel(self.root)
        d.transient(self.root)
        d.grab_set()
        d.resizable(False, False)
        d.title(t.t("about"))

        # Logo 256x256 (app-8.png)
        logo_png = _find_logo_path()
        if logo_png:
            try:
                photo = tk.PhotoImage(file=str(logo_png))
                logo = ttk.Label(d, image=photo)
                logo.image = photo
                logo.pack(pady=(15, 0))
            except tk.TclError:
                pass

        ttk.Label(d, text=t.t("about_text"), justify="center", padding=20).pack()

        ttk.Label(d, text=f"(c) 2026 {APP_NAME} v{APP_VERSION} - GPL-3.0",
                  font=("", 8), foreground="gray").pack(pady=(0, 5))

        link = tk.Label(d, text="Donate.",
                        fg="blue", cursor="hand2", font=("", 9, "underline"))
        link.pack()
        link.bind("<Button-1>", lambda e: webbrowser.open("https://www.paypal.com/paypalme/dnbstartrek"))

        link2 = tk.Label(d, text="https://github.com/deenbee/bgm_forge",
                         fg="blue", cursor="hand2", font=("", 9, "underline"))
        link2.pack(pady=(2, 0))
        link2.bind("<Button-1>", lambda e: webbrowser.open("https://github.com/deenbee/bgm_forge"))

        ttk.Button(d, text=t.t("ok"), command=d.destroy).pack(pady=(10, 10))

        d.update_idletasks()
        pw, ph = self.root.winfo_width(), self.root.winfo_height()
        px, py = self.root.winfo_x(), self.root.winfo_y()
        dw, dh = d.winfo_width(), d.winfo_height()
        d.geometry(f"+{px + (pw - dw)//2}+{py + (ph - dh)//2}")
        d.wait_window()

    def _on_lang_change(self, event=None) -> None:
        lang = self.var_lang.get()
        if lang == I18n.instance().lang():
            return
        self._prev_lang = I18n.instance().lang()
        I18n.instance().set_lang(lang)
        self.settings["lang"] = lang
        _save_settings(self.settings)

    def _refresh_texts(self) -> None:
        """Actualiza todos los textos traducibles."""
        t = I18n.instance()
        self.root.title(f"{APP_NAME} v{APP_VERSION}")
        # Tabs
        self.notebook.tab(0, text=t.t("tab_stages"))
        self.notebook.tab(1, text=t.t("tab_system"))
        self.notebook.tab(2, text=t.t("tab_bank"))
        self.notebook.tab(3, text=t.t("tab_import_stages"))
        self.notebook.tab(4, text=t.t("tab_mugen_hook"))
        self.notebook.tab(5, text=t.t("tab_stage_manager"))
        self.notebook.tab(6, text=t.t("tab_char_manager"))
        self.notebook.tab(7, text=t.t("tab_char_select"))
        self.notebook.tab(8, text=t.t("tab_grid_config"))
        # Refrescar widgets marcados
        for widget, key, args in self._i18n_widgets:
            try:
                if args:
                    widget["text"] = t.t(key, *args)
                else:
                    widget["text"] = t.t(key)
            except tk.TclError:
                pass
        self._refresh_status_labels()
        for col, key, _w, _a in self._system_headings:
            self.system_tree.heading(col, text=t.t(key))
        self.ann_tree.heading("name", text=t.t("char_col_character"))
        # Refrescar tablas
        self._apply_filter()
        self._refresh_bank_table()
        # Refrescar Stage Manager
        self._sm_refresh_texts()
        # Refrescar Character Manager
        self._cm_refresh_texts()
        # Refrescar headings del tree de stages
        for col, key, _w, _a in self._i18n_tree_headings:
            self.tree.heading(col, text=t.t(key),
                              command=lambda c=col: self._sort_stages_tree(c))
        # Refrescar headings de Import Stages
        for col, key in getattr(self, "_import_dest_headers", []):
            self._import_dest_tree.heading(col, text=t.t(key),
                                           command=lambda c=col: self._sort_dest_tree(c))
        for col, key in getattr(self, "_import_source_headers", []):
            self._import_source_tree.heading(col, text=t.t(key),
                                             command=lambda c=col: self._sort_import_tree(c))
        # Refrescar valores del combo de LocalCoord por defecto (preserva el actual)
        if hasattr(self, "combo_import_default_lc"):
            try:
                cur = self.var_import_default_lc.get() if hasattr(self, "var_import_default_lc") else "400,254"
                vals = list(getattr(self, "_import_lc_presets", ["400,254", "320,240", "640,480", "1280,720"]))
                if cur and cur not in vals and cur != t.t("import_lc_custom"):
                    vals = [cur] + vals
                self.combo_import_default_lc.configure(values=vals + [t.t("import_lc_custom")])
            except (tk.TclError, AttributeError):
                pass
        # Refrescar arboles de Import Stages (traduce "Duplicado" al vuelo)
        if hasattr(self, "_filter_import_dest"):
            self._filter_import_dest()
        if hasattr(self, "_filter_import_source"):
            self._filter_import_source()

    def _refresh_status_labels(self) -> None:
        """Traduce las etiquetas de estado, que no tienen una clave fija."""
        i18n = I18n.instance()
        old = getattr(self, "_prev_lang", i18n.lang())
        labels = [self.lbl_system_status, self.lbl_gc_status, self.lbl_hook_status,
                  self.lbl_sm_status, self.lbl_cm_status, self.lbl_select_status,
                  self.lbl_var_status]
        for frame in (self._hook_inner, self._sm_char_inner, self._gc_inner):
            labels.extend(w for w in frame.winfo_children() if isinstance(w, ttk.Label))
        for lbl in labels:
            text = str(lbl.cget("text"))
            if text:
                lbl.configure(text=i18n.retranslate(text, old))
        for var in (self.var_status, self._import_info_var):
            var.set(i18n.retranslate(var.get(), old))

    def _i18n(self, widget: tk.Widget, key: str, *args) -> None:
        """Marca un widget para refresco de texto automatico al cambiar idioma."""
        t = I18n.instance()
        if args:
            widget["text"] = t.t(key, *args)
        else:
            widget["text"] = t.t(key)
        self._i18n_widgets.append((widget, key, args))

    # ====================================================================
    # Stages tab
    # ====================================================================
    def _build_stages_tab(self, parent: ttk.Frame) -> None:
        t = I18n.instance()

        # ---- Marco superior: seleccion de carpetas ----
        top = ttk.LabelFrame(parent)
        self._i18n(top, "folders")
        top.pack(fill="x", padx=5, pady=5)

        self.var_info_name = tk.StringVar()
        self.var_info_author = tk.StringVar()
        self.var_info_versiondate = tk.StringVar()

        # Sub-frame compacto para [Info] alineado a la izquierda
        info_frame = ttk.Frame(top)
        info_frame.grid(row=0, column=0, columnspan=7, sticky="w", padx=5, pady=(5, 2))
        ttk.Label(info_frame, text="[Info]", font=("", 9, "bold")).pack(
            side="left", padx=(0, 4)
        )
        ttk.Label(info_frame, text="name:").pack(side="left")
        ttk.Entry(info_frame, textvariable=self.var_info_name,
                  width=29, state="readonly").pack(side="left", padx=(2, 6))
        ttk.Label(info_frame, text="author:").pack(side="left")
        ttk.Entry(info_frame, textvariable=self.var_info_author,
                  width=18, state="readonly").pack(side="left", padx=(2, 6))
        ttk.Label(info_frame, text="ver:").pack(side="left")
        ttk.Entry(info_frame, textvariable=self.var_info_versiondate,
                  width=10, state="readonly").pack(side="left", padx=(2, 0))

        lbl_root = ttk.Label(top, text=t.t("mugen_root"))
        lbl_root.grid(row=1, column=0, sticky="w", padx=5, pady=5)
        self._i18n(lbl_root, "mugen_root")
        self.var_mugen = tk.StringVar()
        self.var_mugen.trace_add("write", lambda *_: self._update_project_label())
        ttk.Entry(top, textvariable=self.var_mugen).grid(
            row=1, column=1, columnspan=3, sticky="ew", padx=5, pady=5
        )
        btn_browse_root = ttk.Button(top, text=t.t("browse"), command=self._pick_mugen)
        btn_browse_root.grid(row=1, column=4, padx=5, pady=5)
        self._i18n(btn_browse_root, "browse")

        btn_edit_sys = tk.Button(top, text=t.t("edit_system_def"),
                                 command=self._open_system_def_editor,
                                 foreground="red")
        btn_edit_sys.grid(row=1, column=5, columnspan=2, padx=5, pady=5, sticky="w")
        self._i18n(btn_edit_sys, "edit_system_def")

        lbl_stages = ttk.Label(top, text=t.t("stages_folder"))
        lbl_stages.grid(row=2, column=0, sticky="w", padx=5, pady=5)
        self._i18n(lbl_stages, "stages_folder")
        self.var_stages = tk.StringVar()
        ttk.Entry(top, textvariable=self.var_stages).grid(
            row=2, column=1, columnspan=5, sticky="ew", padx=5, pady=5
        )
        btn_auto = ttk.Button(top, text=t.t("auto_refresh"), command=self._auto_stages)
        btn_auto.grid(row=2, column=6, padx=5, pady=5)
        self._i18n(btn_auto, "auto_refresh")
        top.columnconfigure(1, weight=1)

        # ---- Marco de acciones ----
        actions = ttk.Frame(parent)
        actions.pack(fill="x", padx=5, pady=5)

        btn_rescan = ttk.Button(actions, text=t.t("rescan"), command=self._rescan)
        btn_rescan.pack(side="left", padx=5)
        self._i18n(btn_rescan, "rescan")

        lbl_filter = ttk.Label(actions, text=t.t("filter"))
        lbl_filter.pack(side="left", padx=(20, 5))
        self._i18n(lbl_filter, "filter")
        self.var_filter = tk.StringVar()
        self.var_filter.trace_add("write", lambda *_: self._on_filter_change())
        self.entry_filter = ttk.Entry(actions, textvariable=self.var_filter, width=30)
        self.entry_filter.pack(side="left", padx=5)
        self.lbl_filter = lbl_filter

        # Modo del buscador: Stage | Music (bgm del stage) | Personaje
        self.var_filter_mode = tk.StringVar(value="stage")
        self.var_filter_mode.trace_add("write", lambda *_: self._apply_filter())
        self.filter_mode_frame = ttk.Frame(actions)
        self.filter_mode_frame.pack(side="left", padx=(2, 5))
        self.rb_filter_stage = ttk.Radiobutton(
            self.filter_mode_frame, text=t.t("filter_mode_stage"),
            variable=self.var_filter_mode, value="stage",
        )
        self.rb_filter_stage.pack(side="left", padx=1)
        self._i18n(self.rb_filter_stage, "filter_mode_stage")
        self.rb_filter_music = ttk.Radiobutton(
            self.filter_mode_frame, text=t.t("filter_mode_music"),
            variable=self.var_filter_mode, value="music",
        )
        self.rb_filter_music.pack(side="left", padx=1)
        self._i18n(self.rb_filter_music, "filter_mode_music")
        self.rb_filter_character = ttk.Radiobutton(
            self.filter_mode_frame, text=t.t("filter_mode_character"),
            variable=self.var_filter_mode, value="character",
        )
        self.rb_filter_character.pack(side="left", padx=1)
        self._i18n(self.rb_filter_character, "filter_mode_character")

        # Botones de seleccion masiva de checkboxes
        ttk.Separator(actions, orient="vertical").pack(side="left", padx=10, fill="y")
        btn_all = ttk.Button(actions, text=t.t("sel_all"), command=self._check_all)
        btn_all.pack(side="left", padx=2)
        self._i18n(btn_all, "sel_all")
        btn_none = ttk.Button(actions, text=t.t("sel_none"), command=self._uncheck_all)
        btn_none.pack(side="left", padx=2)
        self._i18n(btn_none, "sel_none")
        btn_inv = ttk.Button(actions, text=t.t("sel_invert"), command=self._invert_checks)
        btn_inv.pack(side="left", padx=2)
        self._i18n(btn_inv, "sel_invert")

        self.var_backup = tk.BooleanVar(value=True)
        chk_bak = ttk.Checkbutton(
            actions, text=t.t("backup_check"), variable=self.var_backup
        )
        chk_bak.pack(side="right", padx=5)
        self._i18n(chk_bak, "backup_check")

        # --- select.def cross-check ---
        self.var_use_select = tk.BooleanVar(value=False)
        self.var_use_select.trace_add("write", lambda *_: self._on_use_select_change())
        chk_select = ttk.Checkbutton(
            actions, text=t.t("show_select_check"), variable=self.var_use_select
        )
        chk_select.pack(side="right", padx=5)
        self._i18n(chk_select, "show_select_check")

        # --- sub-filtro: solo stages que SI estan en select.def ---
        self.var_filter_only_in_select = tk.BooleanVar(value=False)
        self.var_filter_only_in_select.trace_add(
            "write", lambda *_: self._apply_filter()
        )
        self.chk_only_sel = ttk.Checkbutton(
            actions, text=t.t("filter_only_in_select"),
            variable=self.var_filter_only_in_select,
            state="disabled",
        )
        self.chk_only_sel.pack(side="right", padx=5)
        self._i18n(self.chk_only_sel, "filter_only_in_select")

        self.chk_select = chk_select

        # --- filtro: sin audios (solo stages sin audio encontrado) ---
        self.var_filter_only_missing_audio = tk.BooleanVar(value=False)
        self.var_filter_only_missing_audio.trace_add(
            "write", lambda *_: self._on_missing_filter_change()
        )
        self.chk_only_missing = ttk.Checkbutton(
            actions, text=t.t("filter_only_missing_audio"),
            variable=self.var_filter_only_missing_audio,
        )
        self.chk_only_missing.pack(side="right", padx=5)
        self._i18n(self.chk_only_missing, "filter_only_missing_audio")

        # --- Sub-frame para ruta de select.def ---
        select_bar = ttk.Frame(parent)
        select_bar.pack(fill="x", padx=5, pady=(0, 5))
        lbl_sel = ttk.Label(select_bar, text=t.t("select_file_label"))
        lbl_sel.pack(side="left", padx=(5, 5))
        self._i18n(lbl_sel, "select_file_label")
        self.var_select_path = tk.StringVar(value="")
        ttk.Entry(select_bar, textvariable=self.var_select_path, state="readonly").pack(
            side="left", fill="x", expand=True, padx=5
        )
        btn_browse_sel = ttk.Button(
            select_bar, text=t.t("select_browse"), command=self._pick_select_def
        )
        btn_browse_sel.pack(side="left", padx=4)
        self._i18n(btn_browse_sel, "select_browse")
        btn_clear_sel = ttk.Button(
            select_bar, text=t.t("select_clear"), command=self._clear_select_def
        )
        btn_clear_sel.pack(side="left", padx=4)
        self._i18n(btn_clear_sel, "select_clear")
        self.lbl_select_status = ttk.Label(select_bar, text="", foreground="gray")
        self.lbl_select_status.pack(side="left", padx=10)

        # ---- Barra de backups ----
        backup_bar = ttk.Frame(parent)
        backup_bar.pack(fill="x", padx=5, pady=(0, 5))
        lbl_bak = ttk.Label(backup_bar, text=t.t("backup_folder_label"))
        lbl_bak.pack(side="left", padx=(5, 5))
        self._i18n(lbl_bak, "backup_folder_label")
        self.var_backup_path = tk.StringVar(value="")
        ttk.Entry(backup_bar, textvariable=self.var_backup_path, state="readonly").pack(
            side="left", fill="x", expand=True, padx=5
        )
        btn_open_bak = ttk.Button(
            backup_bar, text=t.t("backup_open"),
            command=self._open_backup_folder
        )
        btn_open_bak.pack(side="left", padx=4)
        self._i18n(btn_open_bak, "backup_open")
        btn_mig_bak = ttk.Button(
            backup_bar, text=t.t("backup_migrate"),
            command=self._migrate_legacy_backups
        )
        btn_mig_bak.pack(side="left", padx=4)
        self._i18n(btn_mig_bak, "backup_migrate")
        # Inicializar la ruta mostrada
        self._update_backup_path_label()

        # ---- Tabla ----
        table_frame = ttk.LabelFrame(parent, text=t.t("stages_list"))
        table_frame.pack(fill="both", expand=True, padx=5, pady=5)
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)
        self._i18n_widgets_for_label = table_frame  # no se traduce dinamicamente, OK

        cols = ("check", "stage", "bgmusic", "bgmdate", "vol", "lS", "lE", "bak", "sel")
        self.tree = ttk.Treeview(
            table_frame, columns=cols, show="headings", selectmode="extended"
        )
        headings = [
            ("check",   "col_check",    40, "center"),
            ("stage",   "col_stage",   320, "w"),
            ("bgmusic", "col_bgmusic", 260, "w"),
            ("bgmdate", "col_bgmdate", 130, "w"),
            ("vol",     "col_vol",      55, "center"),
            ("lS",      "col_ls",       70, "center"),
            ("lE",      "col_le",       70, "center"),
            ("bak",     "col_bak",      35, "center"),
            ("sel",     "col_select",   180, "center"),
        ]
        self._tree_sort_key: str | None = None
        self._tree_sort_rev = False
        for col, key, width, anchor in headings:
            self.tree.heading(col, text=I18n.instance().t(key),
                              command=lambda c=col: self._sort_stages_tree(c))
            self.tree.column(col, width=width, anchor=anchor)
        self._i18n_tree_headings = headings
        self.tree.column("sel", width=180, minwidth=180, stretch=False)
        self.tree.grid(row=0, column=0, sticky="nsew")
        # Tag para stages referenciados desde common1.cns (programados)
        self.tree.tag_configure("common1_ref", foreground="red")
        self.tree.tag_configure("char_stage_ref", foreground="green")
        self.tree.tag_configure("common1_and_char_stage", foreground="orange")
        self.tree.tag_configure("missing_audio", foreground="orange")
        self.tree.tag_configure("bad_loopend", background="red", foreground="white")
        # Estado inicial: si el checkbox 'Cruzado con select.def' arranca
        # desactivado, ocultar la columna 'sel' de una vez.
        self._update_select_column_visibility()

        # Bind click en la columna check para togglear
        self.tree.bind("<Button-1>", self._on_tree_click)
        # Track del estado de check por iid
        self._check_state: dict[str, bool] = {}
        self._tooltip: tk.Toplevel | None = None

        # Tooltip para stages marcados en rojo (common1)
        self.tree.bind("<Motion>", self._on_tree_motion)
        self.tree.bind("<Leave>", lambda e: self._hide_tooltip())
        self.tree.bind("<Button>", lambda e: self._hide_tooltip())

        # Actualizar conteo inferior al cambiar seleccion
        self.tree.bind("<<TreeviewSelect>>", lambda e: (self._update_bottom_counts(), self._refresh_apply_state()))

        # Menu contextual con click derecho
        self.tree.bind("<Button-3>", self._show_context_menu)   # Windows / Linux
        self.tree.bind("<Button-2>", self._show_context_menu)   # Mac (alternativo)
        self.tree.bind("<Control-Button-1>", self._show_context_menu)  # Mac
        # Construir el menu (se reusa en cada click)
        self._context_menu = self._build_context_menu()

        sb = ttk.Scrollbar(table_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        sb.grid(row=0, column=1, sticky="ns")

        # Apply panel
        self._build_apply_panel(parent)

    # ====================================================================
    # Apply panel
    # ====================================================================
    def _build_apply_panel(self, parent: ttk.Frame) -> None:
        t = I18n.instance()
        frame = ttk.LabelFrame(parent)
        self._i18n(frame, "apply_panel_title")
        frame.pack(fill="x", padx=5, pady=(0, 5))
        self._i18n_widgets_apply_frame = frame

        self.var_audio_source = tk.StringVar(value="file")
        self.var_audio_file = tk.StringVar(value="")
        self.var_audio_bank_id = tk.StringVar(value="")
        self.var_volume = tk.IntVar(value=VOLUME_DEFAULT)
        self.var_change_volume = tk.BooleanVar(value=True)
        self.var_loopstart = tk.StringVar(value="")
        self.var_change_loopstart = tk.BooleanVar(value=False)
        self.var_loopend = tk.StringVar(value="-1")
        self.var_loopend_eof = tk.BooleanVar(value=True)
        self.var_change_loopend = tk.BooleanVar(value=False)

        # --- Fuente del audio ---
        src_frame = ttk.Frame(frame)
        src_frame.pack(fill="x", padx=5, pady=(5, 0))
        lbl_src = ttk.Label(src_frame, text=t.t("audio_source"))
        lbl_src.pack(side="left", padx=(0, 5))
        self._i18n(lbl_src, "audio_source")

        rb_file = ttk.Radiobutton(
            src_frame, text=t.t("source_file"),
            variable=self.var_audio_source, value="file",
            command=self._on_source_change,
        )
        rb_file.pack(side="left")
        self._i18n(rb_file, "source_file")
        self.entry_audio_file = ttk.Entry(src_frame, textvariable=self.var_audio_file, width=30)
        self.entry_audio_file.pack(side="left", padx=5)
        self.btn_browse_audio = ttk.Button(src_frame, text=t.t("browse"), command=self._pick_audio_file)
        self.btn_browse_audio.pack(side="left", padx=4)
        self._i18n(self.btn_browse_audio, "browse")

        rb_bank = ttk.Radiobutton(
            src_frame, text=t.t("source_bank"),
            variable=self.var_audio_source, value="bank",
            command=self._on_source_change,
        )
        rb_bank.pack(side="left", padx=(15, 5))
        self._i18n(rb_bank, "source_bank")
        self.combo_bank = ttk.Combobox(
            src_frame, textvariable=self.var_audio_bank_id,
            values=self.bank.list_ids(), state="readonly", width=35,
        )
        self.combo_bank.pack(side="left", padx=5)
        if self.bank.count() == 0:
            rb_bank.configure(state="disabled")
            self.combo_bank.configure(state="disabled")
        self._rb_bank = rb_bank
        self._combo_bank = self.combo_bank

        rb_group = ttk.Radiobutton(
            src_frame, text=t.t("source_group"),
            variable=self.var_audio_source, value="group",
            command=self._on_source_change,
        )
        rb_group.pack(side="left", padx=(15, 5))
        self._i18n(rb_group, "source_group")
        self._rb_group = rb_group

        self.var_group_id = tk.StringVar(value="")
        self.var_group_mode = tk.StringVar(value="asc")
        lbl_group = ttk.Label(src_frame, text=t.t("group_label"))
        lbl_group.pack(side="left", padx=(5, 2))
        self._i18n(lbl_group, "group_label")
        self.combo_group = ttk.Combobox(
            src_frame, textvariable=self.var_group_id,
            values=[], state="readonly", width=5,
        )
        self.combo_group.pack(side="left", padx=2)
        self.combo_group.bind("<<ComboboxSelected>>", lambda e: self._refresh_apply_state())

        # Radios de modo en la misma fila
        lbl_mode = ttk.Label(src_frame, text=t.t("group_mode_label"))
        lbl_mode.pack(side="left", padx=(10, 2))
        self._i18n(lbl_mode, "group_mode_label")
        self.rb_group_asc = ttk.Radiobutton(
            src_frame, text=t.t("group_mode_asc"),
            variable=self.var_group_mode, value="asc",
        )
        self.rb_group_asc.pack(side="left", padx=(8, 2))
        self._i18n(self.rb_group_asc, "group_mode_asc")
        self.rb_group_desc = ttk.Radiobutton(
            src_frame, text=t.t("group_mode_desc"),
            variable=self.var_group_mode, value="desc",
        )
        self.rb_group_desc.pack(side="left", padx=2)
        self._i18n(self.rb_group_desc, "group_mode_desc")
        self.rb_group_random = ttk.Radiobutton(
            src_frame, text=t.t("group_mode_random"),
            variable=self.var_group_mode, value="random",
        )
        self.rb_group_random.pack(side="left", padx=2)
        self._i18n(self.rb_group_random, "group_mode_random")

        # --- Campos ---
        fields_frame = ttk.Frame(frame)
        fields_frame.pack(fill="x", padx=5, pady=5)

        chk_vol = ttk.Checkbutton(
            fields_frame, text=t.t("change_volume"),
            variable=self.var_change_volume, command=self._refresh_apply_state,
        )
        chk_vol.grid(row=1, column=0, sticky="w", padx=5, pady=2)
        self._i18n(chk_vol, "change_volume")
        vol_frame = ttk.Frame(fields_frame)
        vol_frame.grid(row=0, column=1, columnspan=2, sticky="w", padx=5)
        self.scale_volume = ttk.Scale(
            vol_frame, from_=VOLUME_MIN, to=VOLUME_MAX, orient="horizontal",
            variable=self.var_volume, length=400,
        )
        self.scale_volume.pack(side="left")
        def _reset_vol(e: object) -> str:
            self.var_volume.set(VOLUME_DEFAULT)
            return "break"
        self.scale_volume.bind("<Button-3>", _reset_vol)
        self.scale_volume.bind("<B3-Motion>", lambda e: "break")
        self.lbl_volume_val = ttk.Label(vol_frame, text=str(VOLUME_DEFAULT), width=4)
        self.lbl_volume_val.pack(side="left", padx=(2, 0))
        def _vol_step(delta: int) -> None:
            v = max(VOLUME_MIN, min(VOLUME_MAX, self.var_volume.get() + delta))
            self.var_volume.set(v)
        ttk.Button(vol_frame, text="-", width=2,
                   command=lambda: _vol_step(-1)).pack(side="left", padx=(2, 0))
        ttk.Button(vol_frame, text="+", width=2,
                   command=lambda: _vol_step(1)).pack(side="left", padx=(1, 0))
        def _update_vol_label(*_a: object) -> None:
            v = self.var_volume.get()
            fg = "red" if v > VOLUME_DEFAULT else "black"
            self.lbl_volume_val.configure(text=str(v), foreground=fg)
        self.var_volume.trace_add("write", _update_vol_label)
        _update_vol_label()

        chk_ls = ttk.Checkbutton(
            fields_frame, text=t.t("change_loopstart"),
            variable=self.var_change_loopstart, command=self._refresh_apply_state,
        )
        chk_ls.grid(row=1, column=0, sticky="w", padx=5, pady=2)
        self._i18n(chk_ls, "change_loopstart")
        self.entry_loopstart = ttk.Entry(fields_frame, textvariable=self.var_loopstart, width=12)
        self.entry_loopstart.grid(row=1, column=1, sticky="w", padx=5)

        chk_le = ttk.Checkbutton(
            fields_frame, text=t.t("change_loopend"),
            variable=self.var_change_loopend, command=self._refresh_apply_state,
        )
        chk_le.grid(row=2, column=0, sticky="w", padx=5, pady=2)
        self._i18n(chk_le, "change_loopend")
        le_frame = ttk.Frame(fields_frame)
        le_frame.grid(row=2, column=1, columnspan=2, sticky="w", padx=5)
        self.entry_loopend = ttk.Entry(le_frame, textvariable=self.var_loopend, width=12)
        self.entry_loopend.pack(side="left")
        self.chk_loopend_eof = ttk.Checkbutton(
            le_frame, text=t.t("loopend_eof"),
            variable=self.var_loopend_eof, command=self._on_loopend_eof_change,
        )
        self._i18n(self.chk_loopend_eof, "loopend_eof")
        self.chk_loopend_eof.pack(side="left", padx=(2, 0))

        fields_frame.columnconfigure(1, weight=1)

        # --- Botones ---
        btns = ttk.Frame(frame)
        btns.pack(fill="x", padx=5, pady=(5, 5))

        # Cancelar a la DERECHA del boton Aplicar (ambos a la derecha)
        self.btn_cancel = ttk.Button(btns, text=t.t("cancel_apply"), command=self._cancel_apply)
        self.btn_cancel.pack(side="right", padx=4)
        self._i18n(self.btn_cancel, "cancel_apply")

        self.btn_apply = ttk.Button(btns, text=t.t("apply_selected"), command=self._apply_selected)
        self.btn_apply.pack(side="right", padx=4)
        self._i18n(self.btn_apply, "apply_selected")

        # Contador + separador a la izquierda
        self._apply_count_label = ttk.Label(btns, text="", foreground="gray")
        self._apply_count_label.pack(side="left", padx=5)
        ttk.Separator(btns, orient="vertical").pack(side="left", padx=8, fill="y")

        self._refresh_apply_state()

    def _on_source_change(self) -> None:
        self._refresh_apply_state()

    def _refresh_apply_state(self) -> None:
        if not self.var_audio_source:
            return
        src = self.var_audio_source.get()
        is_file = src == "file"
        is_bank = src == "bank"
        is_group = src == "group"

        state_file = ("normal" if is_file else "disabled")
        self.entry_audio_file.configure(state=state_file)
        self.btn_browse_audio.configure(state=state_file)

        state_v = ("normal" if self.var_change_volume.get() else "disabled")
        self.scale_volume.configure(state=state_v)

        state_ls = ("normal" if self.var_change_loopstart.get() else "disabled")
        self.entry_loopstart.configure(state=state_ls)

        state_le = ("normal" if self.var_change_loopend.get() else "disabled")
        self.chk_loopend_eof.configure(state=state_le)
        if self.var_loopend_eof.get() or not self.var_change_loopend.get():
            self.entry_loopend.configure(state="disabled")
        else:
            self.entry_loopend.configure(state="normal")

        # Banco: habilitado si source=bank y hay entradas
        bank_ok = is_bank and self.bank.count() > 0
        self._rb_bank.configure(state="normal" if self.bank.count() > 0 else "disabled")
        self._combo_bank.configure(state="readonly" if bank_ok else "disabled")

        # Grupo source: habilitar radio
        self._rb_group.configure(state="normal" if self.bank.count() > 0 else "disabled")

        # Grupo combo + radios de modo: solo si source=group y hay grupos
        has_groups = hasattr(self, "combo_group") and len(self.combo_group["values"]) > 0
        is_group_active = is_group and has_groups
        self.combo_group.configure(state="readonly" if is_group_active else "disabled")
        if not is_group_active:
            self.var_group_id.set("")
        has_sel_group = is_group and self.var_group_id.get().strip() != ""
        state_radio = "normal" if has_sel_group else "disabled"
        self.rb_group_asc.configure(state=state_radio)
        self.rb_group_desc.configure(state=state_radio)
        self.rb_group_random.configure(state=state_radio)

        # Boton aplicar: habilitado solo si hay stages seleccionados/checkeados
        has_sel = bool(self._get_checked_paths() or self.tree.selection())
        if is_group:
            has_sel = has_sel and has_sel_group
        self.btn_apply.configure(state="normal" if has_sel else "disabled")

    def _refresh_bank_combo(self) -> None:
        if not hasattr(self, "_combo_bank"):
            return
        self._combo_bank["values"] = self.bank.list_ids()
        if self.bank.count() > 0:
            current = self.var_audio_bank_id.get()
            if not current or current not in self.bank.entries:
                self.var_audio_bank_id.set(self.bank.list_ids()[0])
        else:
            self.var_audio_bank_id.set("")
        self._refresh_apply_state()
        # Actualizar tambien el combo del system tab
        if hasattr(self, "_sys_combo_bank"):
            self._sys_combo_bank["values"] = self.bank.list_ids()
            if self.bank.count() > 0:
                cur = self.var_sys_audio_bank_id.get()
                if not cur or cur not in self.bank.entries:
                    self.var_sys_audio_bank_id.set(self.bank.list_ids()[0])
            else:
                self.var_sys_audio_bank_id.set("")
            self._update_system_apply_btn()

    def _refresh_group_combo(self) -> None:
        if not hasattr(self, "combo_group"):
            return
        groups = sorted({e.group for e in self.bank.entries.values() if e.group})
        self.combo_group["values"] = groups
        cur = self.var_group_id.get()
        if cur not in groups:
            self.var_group_id.set(groups[0] if groups else "")
        self._refresh_apply_state()

    def _on_loopend_eof_change(self) -> None:
        if self.var_loopend_eof.get():
            self.var_loopend.set("-1")
        self._refresh_apply_state()

    def _pick_audio_file(self) -> None:
        initial = ""
        if self.mugen_root and (self.mugen_root / "sound").is_dir():
            initial = str(self.mugen_root / "sound")
        f = filedialog.askopenfilename(
            title=I18n.instance().t("browse"),
            initialdir=initial,
            filetypes=[("Audio", "*.mp3 *.ogg *.wav"), (I18n.instance().t("files_all"), "*.*")],
        )
        if f:
            p = Path(f)
            if self.mugen_root:
                try:
                    rel = p.resolve().relative_to((self.mugen_root / "sound").resolve())
                    self.var_audio_file.set(f"sound/{rel.as_posix()}")
                    return
                except (ValueError, OSError):
                    pass
            # Si no se puede relativizar, intentar relativizar a mugen_root
            if self.mugen_root:
                try:
                    rel = path_cache.relative_to(p, self.mugen_root)
                    self.var_audio_file.set(rel.as_posix())
                    return
                except (ValueError, OSError):
                    pass
            self.var_audio_file.set(f)

    # ---------- Recoleccion de config ----------
    def _build_apply_config(self) -> ApplyConfig | None:
        t = I18n.instance()
        src = self.var_audio_source.get()
        # Si es "file", necesita al menos un checkbox. Si es "bank", los datos vienen del banco
        if src == "file" and not (self.var_change_volume.get() or
                self.var_change_loopstart.get() or
                self.var_change_loopend.get()):
            return None

        cfg = ApplyConfig()
        src = self.var_audio_source.get()
        if src == "file":
            path = self.var_audio_file.get().strip()
            if path:
                cfg.audio_path = path
        else:
            bid = self.var_audio_bank_id.get().strip()
            if bid:
                entry = self.bank.get(bid)
                if entry is None:
                    messagebox.showwarning(t.t("warning"), t.t("bank_id_missing", bid))
                    return None
                cfg.audio_path = entry.path
                # Loop desde la entrada del banco
                ls_val = entry.loopstart.strip()
                if ls_val == "":
                    cfg.loopstart = ""
                else:
                    try:
                        cfg.loopstart = int(ls_val)
                    except ValueError:
                        pass
                le_val = entry.loopend.strip()
                if le_val == "":
                    cfg.loopend = ""
                    cfg.loopend_is_eof = False
                else:
                    try:
                        cfg.loopend = int(le_val)
                        cfg.loopend_is_eof = (cfg.loopend == -1)
                    except ValueError:
                        pass

        if self.var_change_volume.get():
            cfg.volume = int(self.var_volume.get())

        if src != "bank" and self.var_change_loopstart.get():
            txt = self.var_loopstart.get().strip()
            cfg.loopstart = "" if txt == "" else int(txt)

        if src != "bank" and self.var_change_loopend.get():
            cfg.loopend_is_eof = self.var_loopend_eof.get()
            if not cfg.loopend_is_eof:
                txt = self.var_loopend.get().strip()
                if txt == "":
                    cfg.loopend = ""
                else:
                    try:
                        cfg.loopend = int(txt)
                    except ValueError:
                        messagebox.showwarning(t.t("warning"), t.t("loopend_invalid"))
                        return None

        return cfg

    def _get_selected_n(self) -> list[Path]:
        """Devuelve los stages a aplicar: primero los marcados con checkbox,
        si no hay ninguno, los seleccionados con Ctrl/Shift+Click."""
        checked = self._get_checked_paths()
        if checked:
            return checked
        sel = self.tree.selection()
        if not sel:
            return []
        return [Path(s) for s in sel]

    # ---------- Confirmacion y resultados ----------
    def _confirm_apply(self, paths: list[Path], cfg: ApplyConfig, all_mode: bool) -> bool:
        """Muestra dialogo de confirmacion con 3 checkboxes para que el
        usuario elija que categorias aplicar. Modifica `cfg` in-place:
        pone a None las categorias que el usuario desmarque. Devuelve
        True solo si el usuario acepta (y al menos una categoria queda
        activa)."""
        t = I18n.instance()
        parent = self.root

        dlg = tk.Toplevel(parent)
        dlg.title(t.t("app_title"))
        dlg.transient(parent)
        dlg.resizable(False, False)

        body = ttk.Frame(dlg, padding=10)
        body.pack(fill="both", expand=True)

        lines: list[str] = []
        if all_mode:
            lines.append(t.t("confirm_modify_all", len(paths)))
        elif len(paths) == 1:
            lines.append(t.t("confirm_modify_one"))
        else:
            lines.append(t.t("confirm_modify_n", len(paths)))
        if not all_mode:
            for p in paths[:8]:
                lines.append(f"  - {p}")
            if len(paths) > 8:
                lines.append(t.t("and_more", len(paths) - 8))
        ttk.Label(body, text="\n".join(lines), justify="left").pack(anchor="w")

        ttk.Separator(body, orient="horizontal").pack(fill="x", pady=(8, 6))

        ttk.Label(body, text=t.t("select_what_apply"),
                  font=("", 10, "bold")).pack(anchor="w")

        var_bank = tk.BooleanVar(value=cfg.audio_path is not None)
        var_volume = tk.BooleanVar(value=cfg.volume is not None)
        var_loop = tk.BooleanVar(
            value=(cfg.loopstart is not None or cfg.loopend is not None
                   or cfg.loopend_is_eof)
        )

        def _bank_line() -> str:
            if cfg.audio_path is None:
                return t.t("no_audio_selected")
            return t.t("field_bgmusic", cfg.audio_path)

        def _volume_line() -> str:
            if cfg.volume is None:
                return ""
            return t.t("field_volume", cfg.volume)

        def _loop_line() -> str:
            if cfg.loopstart is None and cfg.loopend is None and not cfg.loopend_is_eof:
                return ""
            if cfg.loopend_is_eof:
                return t.t("field_loopend_eof")
            parts: list[str] = []
            if cfg.loopstart is not None:
                parts.append(t.t("field_loopstart", cfg.loopstart))
            if cfg.loopend is not None:
                parts.append(t.t("field_loopend", cfg.loopend))
            return "\n".join(parts)

        for txt, var, get_line in (
            (t.t("apply_bank"), var_bank, _bank_line),
            (t.t("apply_volume"), var_volume, _volume_line),
            (t.t("apply_loop"), var_loop, _loop_line),
        ):
            row = ttk.Frame(body)
            row.pack(anchor="w", fill="x", pady=2)
            ttk.Checkbutton(row, text=txt, variable=var).pack(side="left", anchor="w")
            info = get_line()
            if info:
                no_audio = t.t("no_audio_selected")
                fg = "red" if info == no_audio else "#555"
                ttk.Label(row, text=info, foreground=fg).pack(
                    side="left", padx=(20, 0)
                )

        ttk.Separator(body, orient="horizontal").pack(fill="x", pady=(8, 6))

        if self.var_backup.get():
            ttk.Label(body, text=t.t("backup_on")).pack(anchor="w")
        else:
            ttk.Label(body, text=t.t("backup_off")).pack(anchor="w")

        result: dict = {"ok": False}

        def _ok() -> None:
            if not (var_bank.get() or var_volume.get() or var_loop.get()):
                messagebox.showwarning(
                    t.t("warning"), t.t("no_field_selected"),
                    parent=dlg,
                )
                return
            if not var_bank.get():
                cfg.audio_path = None
            if not var_volume.get():
                cfg.volume = None
            if not var_loop.get():
                cfg.loopstart = None
                cfg.loopend = None
                cfg.loopend_is_eof = True
            result["ok"] = True
            dlg.destroy()

        def _cancel() -> None:
            dlg.destroy()

        btns = ttk.Frame(body)
        btns.pack(fill="x", pady=(10, 0))
        ttk.Button(btns, text=t.t("apply_now"),
                   command=_ok).pack(side="right", padx=(5, 0))
        ttk.Button(btns, text=t.t("cancel"),
                   command=_cancel).pack(side="right")

        dlg.bind("<Return>", lambda _e: _ok())
        dlg.bind("<Escape>", lambda _e: _cancel())

        dlg.update_idletasks()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        dw, dh = dlg.winfo_width(), dlg.winfo_height()
        dlg.geometry(f"+{px + (pw - dw)//2}+{py + (ph - dh)//2}")
        dlg.grab_set()
        parent.wait_window(dlg)

        return result["ok"]

    def _show_results(self, results: list[tuple[Path, object]], total: int) -> None:
        t = I18n.instance()
        applied = [(p, r) for p, r in results if r.status == "applied"]
        already = [r for _, r in results if r.status == "already_applied"]
        created = [r for _, r in results if getattr(r, "created_block", False)]
        errors = [(p, r) for p, r in results if r.status == "error"]

        if not applied and not already and not errors:
            return

        if not applied and not errors and already:
            messagebox.showinfo(t.t("app_title"), t.t("res_all_already", total))
            return

        lines: list[str] = []
        if applied:
            lines.append(t.t("res_applied", len(applied)))
            for p, r in applied[:5]:
                tag = " [+Music]" if getattr(r, "created_block", False) else ""
                if getattr(r, "commented_blocks", 0):
                    tag += f" [{t.t('music_dup_commented', r.commented_blocks)}]"
                lines.append(f"   - {p.name}: {', '.join(r.fields_changed)}{tag}")
            if len(applied) > 5:
                lines.append(t.t("and_more", len(applied) - 5))
        if created:
            lines.append(t.t("res_created", len(created)))
        if already:
            lines.append(t.t("res_already", len(already)))
        if errors:
            lines.append(t.t("res_errors", len(errors)))
            for p, r in errors[:5]:
                lines.append(f"   - {p.name}: {r.message}")
            if len(errors) > 5:
                lines.append(t.t("and_more", len(errors) - 5))
        msg = "\n".join(lines)
        if errors:
            messagebox.showerror(t.t("error"), msg)
        else:
            messagebox.showinfo(t.t("app_title"), msg)
        self._set_status(msg.replace("\n", " | "))

    # ---------- Acciones de aplicar ----------
    def _apply_selected(self) -> None:
        """Boton unico de aplicar. Si source=grupo aplica por grupo,
        si no, comportamiento normal (una config a todos)."""
        t = I18n.instance()
        if not self._check_mugen_root():
            return
        if self.var_audio_source.get() == "group":
            self._apply_group_to_stages()
            return
        cfg = self._build_apply_config()
        if cfg is None:
            messagebox.showwarning(t.t("warning"), t.t("no_field_selected"))
            return

        targets = self._get_checked_paths()
        all_mode = False
        if not targets:
            sel = self.tree.selection()
            if sel:
                targets = [Path(s) for s in sel]
            else:
                return

        if not targets:
            return

        if not self._confirm_apply(targets, cfg, all_mode=all_mode):
            return
        results = apply_to_many(
            targets, cfg,
            do_backup=self.var_backup.get(),
            backup_root=BACKUP_ROOT,
            mugen_root=self.mugen_root,
        )
        self._show_results(results, len(targets))
        self._refresh_after_apply(targets)
        self._cancel_apply()

    def _apply_group_to_stages(self) -> None:
        """Aplica musica del grupo seleccionado a los stages objetivo."""
        from music_replacer import apply_to_def
        t = I18n.instance()
        group = self.var_group_id.get().strip()
        mode = self.var_group_mode.get()
        mode_names = {"asc": t.t("group_mode_asc"),
                      "desc": t.t("group_mode_desc"),
                      "random": t.t("group_mode_random")}
        mode_name = mode_names.get(mode, mode)

        # Obtener entradas del banco filtradas por grupo
        entries = [e for e in self.bank.entries.values() if e.group == group]
        if not entries:
            messagebox.showwarning(t.t("warning"), t.t("group_empty", group))
            return

        # Ordenar segun modo
        if mode == "asc":
            sorted_entries = sorted(entries, key=lambda e: e.id)
        elif mode == "desc":
            sorted_entries = sorted(entries, key=lambda e: e.id, reverse=True)
        else:  # random
            import random as _random
            sorted_entries = list(entries)
            _random.shuffle(sorted_entries)

        # Obtener targets
        targets = self._get_checked_paths()
        if not targets:
            sel = self.tree.selection()
            if sel:
                targets = [Path(s) for s in sel]
        if not targets:
            return

        # Mostrar resumen
        if not self._confirm_group_apply(group, mode_name, targets, sorted_entries):
            return

        # Aplicar con wrap
        vol = self.var_volume.get()
        vol_enabled = self.var_change_volume.get()
        results: list = []
        for i, target_path in enumerate(targets):
            entry = sorted_entries[i % len(sorted_entries)]
            ls_str = entry.loopstart.strip()
            le_str = entry.loopend.strip()
            ls_int: int | None = None
            if ls_str != "":
                try:
                    ls_int = int(ls_str)
                except ValueError:
                    ls_int = None
            le_int: int | None = None
            le_eof = False
            if le_str == "-1":
                le_int = -1
                le_eof = True
            elif le_str != "":
                try:
                    le_int = int(le_str)
                except ValueError:
                    le_int = None
                le_eof = False
            else:
                le_int = None
                le_eof = False
            cfg = ApplyConfig(
                audio_path=entry.path,
                volume=vol if vol_enabled else None,
                loopstart=ls_int,
                loopend=le_int,
                loopend_is_eof=le_eof,
            )
            r = apply_to_def(
                target_path, cfg,
                do_backup=self.var_backup.get(),
                backup_root=BACKUP_ROOT,
                mugen_root=self.mugen_root,
            )
            results.append((target_path, r))
        self._show_results(results, len(targets))
        self._refresh_after_apply([p for p, _ in results])
        self._cancel_apply()

    def _confirm_group_apply(self, group: str, mode_name: str,
                              targets: list[Path],
                              entries: list) -> bool:
        """Dialogo de confirmacion para aplicar grupo."""
        t = I18n.instance()
        parent = self.root
        dlg = tk.Toplevel(parent)
        dlg.title(t.t("group_confirm_title"))
        dlg.transient(parent)
        dlg.resizable(False, False)
        body = ttk.Frame(dlg, padding=10)
        body.pack(fill="both", expand=True)
        lines = [t.t("group_confirm_line", group, mode_name, len(targets))]
        # Mostrar mapeo stage -> entry (hasta 12)
        n = len(entries)
        for i, p in enumerate(targets[:12]):
            e = entries[i % n]
            info = f"{e.path} (LS:{e.loopstart}, LE:{e.loopend})"
            lines.append(f"  {p.name}  \u2192  {info}")
        if len(targets) > 12:
            lines.append(t.t("and_more", len(targets) - 12))
        ttk.Label(body, text="\n".join(lines), justify="left").pack(anchor="w")
        ttk.Separator(body, orient="horizontal").pack(fill="x", pady=(8, 6))
        if self.var_backup.get():
            ttk.Label(body, text=t.t("backup_on")).pack(anchor="w")
        else:
            ttk.Label(body, text=t.t("backup_off")).pack(anchor="w")
        result: dict = {"ok": False}
        def _ok() -> None:
            result["ok"] = True
            dlg.destroy()
        def _cancel() -> None:
            dlg.destroy()
        btns = ttk.Frame(body)
        btns.pack(fill="x", pady=(10, 0))
        ttk.Button(btns, text=t.t("apply_now"), command=_ok).pack(side="right", padx=(5, 0))
        ttk.Button(btns, text=t.t("cancel"), command=_cancel).pack(side="right")
        dlg.bind("<Return>", lambda _e: _ok())
        dlg.bind("<Escape>", lambda _e: _cancel())
        dlg.update_idletasks()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        dw, dh = dlg.winfo_width(), dlg.winfo_height()
        dlg.geometry(f"+{px + (pw - dw)//2}+{py + (ph - dh)//2}")
        dlg.grab_set()
        parent.wait_window(dlg)
        return result["ok"]

    def _cancel_apply(self) -> None:
        """Cancela/limpia la seleccion actual: desmarca checkboxes,
        limpia la seleccion del treeview y resetea el contador."""
        self._uncheck_all()
        try:
            for item in self.tree.selection():
                self.tree.selection_remove(item)
        except tk.TclError:
            pass
        self._update_apply_count_label()
        t = I18n.instance()
        self._set_status(t.t("apply_cancelled"))

    def _check_mugen_root(self) -> bool:
        if not self.mugen_root or not self.stages_dir:
            messagebox.showwarning(
                I18n.instance().t("warning"),
                I18n.instance().t("select_mugen_first"),
            )
            return False
        return True

    # ====================================================================
    # Stages helpers
    # ====================================================================
    def _set_status(self, msg: str) -> None:
        self.var_status.set(msg)

    def _pick_mugen(self) -> None:
        d = filedialog.askdirectory(title=I18n.instance().t("browse"))
        if not d:
            return
        self.mugen_root = Path(d)
        self.var_mugen.set(str(self.mugen_root))
        # Clear old paths
        self._select_choice = ""
        self.stages_dir = None
        if hasattr(self, "var_stages"):
            self.var_stages.set("")
        if hasattr(self, "var_select_path"):
            self.var_select_path.set("")
        if hasattr(self, "var_sm_path"):
            self.var_sm_path.set("")
        if hasattr(self, "var_cm_path"):
            self.var_cm_path.set("")
        if hasattr(self, "var_system_path"):
            self.var_system_path.set("")
        if hasattr(self, "var_hook_path"):
            self.var_hook_path.set("")
        # Always try to detect files even if stages folder is missing
        self._auto_detect_select_def()
        self._auto_detect_common1()
        self._auto_detect_mugenhook()
        self._auto_detect_system_def()
        self._auto_detect_stage_manager()
        # Cargar LocalCoord por defecto del juego (sound/bgm_forge_session.json)
        self._load_game_default_lc()
        # Recargar banco para la nueva raiz
        self.bank.load(bank_path(self.mugen_root))
        self._refresh_bank_table()
        self._refresh_bank_combo()
        self._auto_stages()

    def _auto_stages(self) -> None:
        t = I18n.instance()
        if not self.mugen_root:
            messagebox.showwarning(t.t("warning"), t.t("select_mugen_first"))
            return
        candidate = self.mugen_root / "stages"
        if not candidate.is_dir():
            messagebox.showwarning(
                t.t("warning"), t.t("no_stages_folder", str(self.mugen_root))
            )
            return
        self.stages_dir = candidate
        self.var_stages.set(str(self.stages_dir))
        # Cargar LocalCoord por defecto del juego (sound/bgm_forge_session.json)
        self._load_game_default_lc()
        with self._batch_refresh():
            # Auto-detectar select.def
            self._auto_detect_select_def()
            # Auto-detectar common1.cns (stages programados)
            self._auto_detect_common1()
            # Auto-detectar mugenhook.ini
            self._auto_detect_mugenhook()
            # Auto-detectar select.def para Stage Manager
            self._auto_detect_stage_manager()
            # Auto-detectar system.def
            self._auto_detect_system_def()
            # Si el checkbox esta activo, refrescar filtro
            self._rescan()

    def _show_loading(self, message: str = "") -> None:
        """Muestra un dialogo modal de carga."""
        if not message:
            message = I18n.instance().t("loading")
        dlg = tk.Toplevel(self.root)
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.title("")
        dlg.resizable(False, False)
        frame = ttk.Frame(dlg, padding=20)
        frame.pack()
        ttk.Label(frame, text=message, wraplength=300).pack()
        pb = ttk.Progressbar(frame, mode="indeterminate", length=200)
        pb.pack(pady=(10, 0))
        pb.start(15)
        dlg.update_idletasks()
        pw, ph = self.root.winfo_width(), self.root.winfo_height()
        px, py = self.root.winfo_rootx(), self.root.winfo_rooty()
        dw, dh = dlg.winfo_width(), dlg.winfo_height()
        dlg.geometry(f"+{px + (pw - dw)//2}+{py + (ph - dh)//2}")
        dlg.focus_set()
        dlg.update()
        self.root.config(cursor="watch")
        self._loading_dlg = dlg

    def _hide_loading(self) -> None:
        """Cierra el dialogo de carga."""
        self.root.config(cursor="")
        if hasattr(self, '_loading_dlg') and self._loading_dlg:
            try:
                self._loading_dlg.destroy()
            except tk.TclError:
                pass
            self._loading_dlg = None

    def _on_import_preview_right_click(self, event) -> None:
        """Click derecho en import source/dest tree: abre preview del .sff."""
        tree = event.widget
        iid = tree.identify_row(event.y)
        if not iid or not Path(iid).is_file():
            return
        self._show_stage_preview(iid)

    def _show_stage_preview(self, iid: str) -> None:
        """Muestra primero una composición estática del escenario."""
        from stage_preview import compose_stage

        src_def = Path(iid)
        composition = compose_stage(src_def, sff_path=self._resolve_sff_file(src_def))
        if composition and composition.layers:
            self._show_composed_stage_preview(src_def, composition)
            return
        # Mantener la vista anterior como fallback para escenarios no
        # interpretables o SFF con formatos que aún no soportamos.
        self._show_sprite_grid(iid)

    def _show_composed_stage_preview(self, src_def: Path, composition) -> None:
        """Ventana con la escena compuesta y navegación de zoom."""
        t = I18n.instance()
        from PIL import ImageTk

        dlg = tk.Toplevel(self.root)
        dlg.title(t.t("preview_stage_title", src_def.name))
        dlg.transient(self.root)
        dlg.geometry("760x620")
        dlg.minsize(520, 420)

        container = ttk.Frame(dlg, padding=10)
        container.pack(fill="both", expand=True)
        ttk.Label(container, text=f"🎭  {src_def.name}", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        sff_path = self._resolve_sff_file(src_def)
        sff_info = ""
        if sff_path:
            from sff_preview import get_sff_previews
            sff_data = get_sff_previews(sff_path, max_count=1)
            if sff_data:
                sff_info = t.t(
                    "preview_sff_info", sff_path.name,
                    sff_data.get("version", "SFF"),
                    sff_data.get("total_sprites", "?"),
                ) + "  |  "
        info = sff_info + t.t("preview_composite_info", composition.width, composition.height, composition.layers, composition.skipped)
        ttk.Label(container, text=info, font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 6))

        viewer = ttk.Frame(container)
        viewer.pack(fill="both", expand=True)
        viewer.columnconfigure(0, weight=1)
        viewer.rowconfigure(0, weight=1)
        canvas = tk.Canvas(viewer, background="#121218", highlightthickness=0)
        canvas.grid(row=0, column=0, sticky="nsew")
        xbar = ttk.Scrollbar(viewer, orient="horizontal", command=canvas.xview)
        ybar = ttk.Scrollbar(viewer, orient="vertical", command=canvas.yview)
        xbar.grid(row=1, column=0, sticky="ew")
        ybar.grid(row=0, column=1, sticky="ns")
        canvas.configure(xscrollcommand=xbar.set, yscrollcommand=ybar.set)

        state = {"zoom": 1.0, "photo": None}

        def draw() -> None:
            zoom = state["zoom"]
            image = composition.image
            if zoom != 1.0:
                image = image.resize((max(1, round(image.width * zoom)), max(1, round(image.height * zoom))), Image.Resampling.LANCZOS)
            state["photo"] = ImageTk.PhotoImage(image)
            canvas.delete("all")
            canvas.create_image(0, 0, anchor="nw", image=state["photo"])
            canvas.configure(scrollregion=(0, 0, image.width, image.height))

        def change_zoom(delta: float) -> None:
            state["zoom"] = min(3.0, max(0.25, state["zoom"] + delta))
            zoom_var.set(f"{round(state['zoom'] * 100)}%")
            draw()

        draw()
        controls = ttk.Frame(container)
        controls.pack(fill="x", pady=(8, 0))
        ttk.Button(controls, text=t.t("preview_zoom_out"), command=lambda: change_zoom(-0.25)).pack(side="left")
        zoom_var = tk.StringVar(value="100%")
        ttk.Label(controls, textvariable=zoom_var, width=7, anchor="center").pack(side="left")
        ttk.Button(controls, text=t.t("preview_zoom_in"), command=lambda: change_zoom(0.25)).pack(side="left")
        ttk.Button(controls, text=t.t("preview_individual_sprites"), command=lambda: self._show_sprite_grid(str(src_def))).pack(side="left", padx=(12, 0))
        ttk.Button(controls, text=t.t("close"), command=dlg.destroy).pack(side="right")
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        dlg.grab_set()
        dlg.focus_set()

    def _show_sprite_grid(self, iid: str) -> None:
        """Ventana modal con vista previa de hasta 9 sprites del SFF."""
        t = I18n.instance()
        src_def = Path(iid)
        sff_path = self._resolve_sff_file(src_def)
        if not sff_path:
            sff_rel = self._parse_sff_from_def(src_def) or src_def.with_suffix(".sff").name
            messagebox.showwarning(
                t.t("warning"),
                t.t("preview_no_sff", sff_rel),
                parent=self.root,
            )
            return

        from sff_preview import get_sff_previews
        data = get_sff_previews(sff_path, max_count=9)
        if not data or not data.get("sprites"):
            messagebox.showinfo(
                t.t("app_title"),
                t.t("preview_no_sprites"),
                parent=self.root,
            )
            return

        version = data.get("version", "SFF")
        total = data.get("total_sprites", len(data["sprites"]))
        sprites = data["sprites"]

        dlg = tk.Toplevel(self.root)
        dlg.title(t.t("preview_stage_title", src_def.name))
        dlg.transient(self.root)
        dlg.resizable(False, False)

        container = ttk.Frame(dlg, padding=12)
        container.pack(fill="both", expand=True)

        header_frame = ttk.Frame(container)
        header_frame.pack(fill="x", pady=(0, 8))

        lbl_title = ttk.Label(
            header_frame,
            text=f"🎭  {src_def.name}",
            font=("Segoe UI", 10, "bold"),
        )
        lbl_title.pack(anchor="w")

        lbl_info = ttk.Label(
            header_frame,
            text=t.t("preview_sff_info", sff_path.name, version, total),
            font=("Segoe UI", 9),
        )
        lbl_info.pack(anchor="w", pady=(2, 0))

        ttk.Separator(container, orient="horizontal").pack(fill="x", pady=(0, 10))

        grid_frame = ttk.Frame(container)
        grid_frame.pack(fill="both", expand=True)

        cols = min(3, len(sprites))
        for i, item in enumerate(sprites):
            r, c = divmod(i, cols)
            card = ttk.Frame(grid_frame, padding=6, relief="ridge")
            card.grid(row=r, column=c, padx=4, pady=4, sticky="nsew")

            img_lbl = tk.Label(
                card,
                image=item["photo"],
                bg="black",
                bd=1,
                relief="solid",
            )
            img_lbl.image = item["photo"]
            img_lbl.pack()

            meta_text = f"Group [{item['group']},{item['item']}]  •  {item['width']}x{item['height']}"
            meta_lbl = ttk.Label(
                card,
                text=meta_text,
                font=("Segoe UI", 8),
            )
            meta_lbl.pack(pady=(4, 0))

        btn_frame = ttk.Frame(container)
        btn_frame.pack(fill="x", pady=(12, 0))

        close_btn = ttk.Button(
            btn_frame,
            text=t.t("close"),
            command=dlg.destroy,
        )
        close_btn.pack(side="right")

        dlg.bind("<Escape>", lambda e: dlg.destroy())
        dlg.bind("<Return>", lambda e: dlg.destroy())

        dlg.update_idletasks()
        pw, ph = self.root.winfo_width(), self.root.winfo_height()
        px, py = self.root.winfo_rootx(), self.root.winfo_rooty()
        dw, dh = dlg.winfo_width(), dlg.winfo_height()
        dlg.geometry(f"+{px + (pw - dw)//2}+{py + (ph - dh)//2}")

        dlg.grab_set()
        dlg.focus_set()

    def _rescan(self) -> None:
        t = I18n.instance()
        if not self.stages_dir:
            messagebox.showwarning(t.t("warning"), t.t("select_stages_first"))
            return
        if self._scanning:
            return
        # _show_loading procesa eventos: sin esta marca se colaba otro escaneo
        self._scanning = True
        path_cache.clear()
        try:
            self._show_loading(t.t("loading_stages"))
            self.root.update_idletasks()
            self._all_stages = scan_stages(self.stages_dir)
            self._update_backup_path_label()
            self._apply_filter()
            n = len(self._all_stages)
            with_music = sum(1 for s in self._all_stages if s.has_music_block)
            if self.select_data is not None and self.var_use_select and self.var_use_select.get():
                in_select = sum(
                    1 for s in self._all_stages
                    if self.mugen_root is not None
                    and is_stage_enabled(
                        self._rel_to_mugen(s.def_path),
                        self.select_data,
                    ) is True
                )
                self._set_status(t.t(
                    "status_loaded_with_select",
                    n, with_music, in_select, str(self.stages_dir),
                ))
            else:
                self._set_status(t.t("status_loaded", n, with_music, str(self.stages_dir)))
            if self._common1_stages:
                self._set_status(
                    self.var_status.get()
                    + "  |  "
                    + t.t("common1_status", len(self._common1_stages))
                )
            self._refresh_bank_table()
        finally:
            self._scanning = False
            self._hide_loading()

    def _refresh_after_apply(self, modified_paths: list[Path]) -> None:
        """Re-escanea selectivamente los stages modificados, actualiza
        self._all_stages in-place, refresca la tabla y preserva la
        seleccion de las filas modificadas. Mucho mas rapido que un
        _rescan() completo, especialmente con muchos stages."""
        if not modified_paths:
            return
        from scanner import parse_music_block

        # Recordar la seleccion actual antes de tocar la tabla
        prev_selection = set(self.tree.selection())

        # 1) Releer el estado de los .def modificados
        modified_set = {str(p) for p in modified_paths}
        for i, s in enumerate(self._all_stages):
            if str(s.def_path) in modified_set and s.def_path.is_file():
                try:
                    music, has_block, enc, le, _err = parse_music_block(s.def_path)
                    self._all_stages[i] = type(s)(
                        def_path=s.def_path,
                        music=music,
                        has_music_block=has_block,
                        encoding=enc,
                        line_ending=le,
                    )
                except Exception:
                    pass  # mantener el estado previo si hay error de lectura

        # 2) Refrescar la tabla (preserva el orden actual de _all_stages)
        self._apply_filter()

        # 3) Restaurar la seleccion de las filas modificadas
        new_selection = []
        for p in modified_paths:
            key = str(p)
            if self.tree.exists(key):
                new_selection.append(key)
        # Anadir cualquier otra fila que estuviera seleccionada previamente
        for key in prev_selection:
            if key in new_selection:
                continue
            if self.tree.exists(key):
                new_selection.append(key)
        if new_selection:
            try:
                self.tree.selection_set(new_selection)
                # Hacer visible la primera fila modificada
                first = new_selection[0]
                self.tree.see(first)
            except tk.TclError:
                pass

        # 4) Actualizar la barra de estado con el conteo
        t = I18n.instance()
        n = len(self._all_stages)
        with_music = sum(1 for s in self._all_stages if s.has_music_block)
        if self.select_data is not None and self.var_use_select and self.var_use_select.get():
            in_select = sum(
                1 for s in self._all_stages
                if self.mugen_root is not None
                and is_stage_enabled(
                    self._rel_to_mugen(s.def_path),
                    self.select_data,
                ) is True
            )
            self._set_status(t.t(
                "status_loaded_with_select",
                n, with_music, in_select, str(self.stages_dir),
            ))
        else:
            self._set_status(t.t("status_loaded", n, with_music, str(self.stages_dir)))
        if self._common1_stages:
            self._set_status(
                self.var_status.get()
                + "  |  "
                + t.t("common1_status", len(self._common1_stages))
            )
        self._refresh_bank_table()

    def _rel_to_mugen(self, path: Path) -> str:
        """Devuelve path relativo a mugen_root, o el nombre si no se puede."""
        if not self.mugen_root:
            return path.name
        try:
            return path_cache.relative_to(path, self.mugen_root).as_posix()
        except (ValueError, OSError):
            return path.name

    def _auto_detect_select_def(self) -> None:
        """Intenta encontrar select.def automaticamente en /data.
        Si lo encuentra, activa el checkbox de cruce para que la columna
        'En select' se rellene automaticamente."""
        t = I18n.instance()
        if not self.mugen_root:
            return
        p = find_select_def(self.mugen_root)
        if p is None:
            self.select_data = None
            self.var_select_path.set("")
            if self.lbl_select_status:
                self.lbl_select_status.configure(
                    text=t.t("select_not_found"), foreground="orange"
                )
            return
        self.select_data = parse_select_def(p)
        self.var_select_path.set(str(p))
        # Activar automaticamente la columna de cruce
        if self.var_use_select is not None:
            self.var_use_select.set(True)
        self._refresh_select_status_label()

    def _auto_detect_common1(self) -> None:
        """Escanea data/mkp/common1.cns para detectar stages programados
        (referenciados desde common1 aunque vivan en /stages). Los stages
        referenciados se marcan en rojo en la lista."""
        if not self.mugen_root:
            self._common1_stages = set()
            return
        self._common1_stages = scan_common1_stages(self.mugen_root)
        # Re-aplicar el filtro para actualizar tags de la tabla
        if hasattr(self, "_apply_filter"):
            self._apply_filter()

    def _pick_select_def(self) -> None:
        t = I18n.instance()
        initial = ""
        if self.mugen_root:
            data = self.mugen_root / "data"
            if data.is_dir():
                initial = str(data)
        f = filedialog.askopenfilename(
            title=t.t("show_select_check"),
            initialdir=initial,
            filetypes=[("select.def", "select.def SELECT.def *.def"), (I18n.instance().t("files_all"), "*.*")],
        )
        if not f:
            return
        p = Path(f)
        self.select_data = parse_select_def(p)
        self.var_select_path.set(str(p))
        self._refresh_select_status_label()
        if self.var_use_select:
            self.var_use_select.set(True)
        self._apply_filter()

    def _clear_select_def(self) -> None:
        self.select_data = None
        self.var_select_path.set("")
        if self.lbl_select_status:
            self.lbl_select_status.configure(text="")
        self._apply_filter()

    def _update_backup_path_label(self) -> None:
        """Muestra la ruta de la carpeta de backups del juego actual."""
        if not hasattr(self, "var_backup_path") or self.var_backup_path is None:
            return
        if self.mugen_root is None:
            self.var_backup_path.set("")
        else:
            gid = game_id(self.mugen_root)
            self.var_backup_path.set(str(BACKUP_ROOT / gid))

    def _open_backup_folder(self) -> None:
        """Abre la carpeta de backups del juego actual en el explorador."""
        if self.mugen_root is None:
            messagebox.showwarning(
                I18n.instance().t("warning"),
                I18n.instance().t("select_mugen_first"),
            )
            return
        target = BACKUP_ROOT / game_id(self.mugen_root)
        target.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform == "win32":
                os.startfile(str(target))  # noqa: S606
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target)])
        except OSError as e:
            messagebox.showerror(
                I18n.instance().t("warning"),
                I18n.instance().t("open_folder_error", e),
            )

    def _migrate_legacy_backups(self) -> None:
        """Migra backups .def.bak antiguos (junto a los .def) al nuevo sistema."""
        t = I18n.instance()
        if self.mugen_root is None or self.stages_dir is None:
            messagebox.showwarning(t.t("warning"), t.t("select_mugen_first"))
            return
        defs = [p for p in self.stages_dir.rglob("*.def")]
        if not defs:
            messagebox.showinfo(t.t("app_title"), t.t("backup_migrate_none"))
            return
        n = migrate_legacy_backups(defs, BACKUP_ROOT, self.mugen_root)
        if n > 0:
            messagebox.showinfo(
                t.t("app_title"),
                t.t("backup_migrate_done", n),
            )
        else:
            messagebox.showinfo(t.t("app_title"), t.t("backup_migrate_none"))
        self._apply_filter()

    def _refresh_after_apply(self, modified_paths: list[Path]) -> None:
        """Re-escanea selectivamente los stages modificados, actualiza
        self._all_stages in-place, refresca la tabla y preserva la
        seleccion de las filas modificadas. Mucho mas rapido que un
        _rescan() completo, especialmente con muchos stages."""
        if not modified_paths:
            return
        from scanner import parse_music_block

        # Recordar la seleccion actual antes de tocar la tabla
        prev_selection = set(self.tree.selection())

        # 1) Releer el estado de los .def modificados
        modified_set = {str(p) for p in modified_paths}
        for i, s in enumerate(self._all_stages):
            if str(s.def_path) in modified_set and s.def_path.is_file():
                try:
                    music, has_block, enc, le, _err = parse_music_block(s.def_path)
                    self._all_stages[i] = type(s)(
                        def_path=s.def_path,
                        music=music,
                        has_music_block=has_block,
                        encoding=enc,
                        line_ending=le,
                        parse_error=_err,
                    )
                except Exception:
                    pass  # mantener el estado previo si hay error de lectura

        # 2) Refrescar la tabla (preserva el orden actual de _all_stages)
        self._apply_filter()

        # 3) Restaurar la seleccion de las filas modificadas
        new_selection = []
        for p in modified_paths:
            key = str(p)
            if self.tree.exists(key):
                new_selection.append(key)
        # Anadir cualquier otra fila que estuviera seleccionada previamente
        for key in prev_selection:
            if key in new_selection:
                continue
            if self.tree.exists(key):
                new_selection.append(key)
        if new_selection:
            try:
                self.tree.selection_set(new_selection)
                # Hacer visible la primera fila modificada
                first = new_selection[0]
                self.tree.see(first)
            except tk.TclError:
                pass

        # 4) Actualizar la barra de estado con el conteo
        t = I18n.instance()
        n = len(self._all_stages)
        with_music = sum(1 for s in self._all_stages if s.has_music_block)
        if self.select_data is not None and self.var_use_select and self.var_use_select.get():
            in_select = sum(
                1 for s in self._all_stages
                if self.mugen_root is not None
                and is_stage_enabled(
                    self._rel_to_mugen(s.def_path),
                    self.select_data,
                ) is True
            )
            self._set_status(t.t(
                "status_loaded_with_select",
                n, with_music, in_select, str(self.stages_dir),
            ))
        else:
            self._set_status(t.t("status_loaded", n, with_music, str(self.stages_dir)))
        if self._common1_stages:
            self._set_status(
                self.var_status.get()
                + "  |  "
                + t.t("common1_status", len(self._common1_stages))
            )
        self._refresh_bank_table()

    def _rel_to_mugen(self, path: Path) -> str:
        """Devuelve path relativo a mugen_root, o el nombre si no se puede."""
        if not self.mugen_root:
            return path.name
        try:
            return path_cache.relative_to(path, self.mugen_root).as_posix()
        except (ValueError, OSError):
            return path.name

    def _choose_select_def(self, force: bool = False) -> Path | None:
        """select.def que usan todas las pestanas. Si hay varios pregunta cual,
        con el del juego marcado, y recuerda la respuesta; force pregunta otra vez."""
        from scanner_select import find_all_select_defs

        if not self.mugen_root:
            return None
        cands = find_all_select_defs(self.mugen_root)
        if len(cands) < 2:
            return cands[0] if cands else find_select_def(self.mugen_root)
        prev = getattr(self, "_select_choice", "")
        if prev:
            try:
                Path(prev).resolve().relative_to(self.mugen_root.resolve())
            except (ValueError, OSError):
                prev = ""
        if prev and Path(prev).is_file():
            if not force:
                return Path(prev)
        else:
            prev = ""
        root = self.mugen_root.resolve()
        options = [c.resolve().relative_to(root).as_posix() for c in cands]
        current = next((i for i, c in enumerate(cands)
                        if prev and c.resolve() == Path(prev).resolve()), 0)
        dlg = SystemPickDialog(self.root, options, current=current,
                               title_key="stage_choose_select", msg_key="stage_choose_select_msg")
        self.root.wait_window(dlg)
        if dlg.result in options:
            chosen = cands[options.index(dlg.result)]
        else:  # cancelar: se queda el anterior, o el que usa el juego
            chosen = Path(prev) if prev else cands[0]
        self._select_choice = str(chosen)
        return chosen

    def _auto_detect_select_def(self) -> None:
        """Intenta encontrar select.def automaticamente en /data.
        Si lo encuentra, activa el checkbox de cruce para que la columna
        'En select' se rellene automaticamente."""
        t = I18n.instance()
        if not self.mugen_root:
            return
        p = self._choose_select_def()
        if p is None:
            self.select_data = None
            self.var_select_path.set("")
            if self.lbl_select_status:
                self.lbl_select_status.configure(
                    text=t.t("select_not_found"), foreground="orange"
                )
            return
        self.select_data = parse_select_def(p)
        self.var_select_path.set(str(p))
        # Activar automaticamente la columna de cruce
        if self.var_use_select is not None:
            self.var_use_select.set(True)
        self._refresh_select_status_label()

    def _auto_detect_common1(self) -> None:
        """Escanea data/mkp/common1.cns para detectar stages programados
        (referenciados desde common1 aunque vivan en /stages). Los stages
        referenciados se marcan en rojo en la lista."""
        if not self.mugen_root:
            self._common1_stages = set()
            return
        self._common1_stages = scan_common1_stages(self.mugen_root)
        # Re-aplicar el filtro para actualizar tags de la tabla
        if hasattr(self, "_apply_filter"):
            self._apply_filter()

    def _pick_select_def(self) -> None:
        t = I18n.instance()
        initial = ""
        if self.mugen_root:
            data = self.mugen_root / "data"
            if data.is_dir():
                initial = str(data)
        f = filedialog.askopenfilename(
            title=t.t("show_select_check"),
            initialdir=initial,
            filetypes=[("select.def", "select.def SELECT.def *.def"), (I18n.instance().t("files_all"), "*.*")],
        )
        if not f:
            return
        p = Path(f)
        self._select_choice = str(p)
        self.select_data = parse_select_def(p)
        self.var_select_path.set(str(p))
        self._refresh_select_status_label()
        if self.var_use_select:
            self.var_use_select.set(True)
        self._apply_filter()

    def _clear_select_def(self) -> None:
        self.select_data = None
        self.var_select_path.set("")
        if self.lbl_select_status:
            self.lbl_select_status.configure(text="")
        self._apply_filter()

    def _update_backup_path_label(self) -> None:
        """Muestra la ruta de la carpeta de backups del juego actual."""
        if not hasattr(self, "var_backup_path") or self.var_backup_path is None:
            return
        if self.mugen_root is None:
            self.var_backup_path.set("")
        else:
            gid = game_id(self.mugen_root)
            self.var_backup_path.set(str(BACKUP_ROOT / gid))

    def _open_backup_folder(self) -> None:
        """Abre la carpeta de backups del juego actual en el explorador."""
        if self.mugen_root is None:
            messagebox.showwarning(
                I18n.instance().t("warning"),
                I18n.instance().t("select_mugen_first"),
            )
            return
        target = BACKUP_ROOT / game_id(self.mugen_root)
        target.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform == "win32":
                os.startfile(str(target))  # noqa: S606
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target)])
            else:
                subprocess.Popen(["xdg-open", str(target)])
        except OSError as e:
            messagebox.showerror(
                I18n.instance().t("warning"),
                I18n.instance().t("open_folder_error", e),
            )

    def _update_select_column_visibility(self) -> None:
        """Muestra/oculta la columna 'sel' y habilita/deshabilita exclusivos.
        Si 'Sin audios' esta activo, el resto quedan en gris."""
        if not hasattr(self, "tree") or self.tree is None:
            return
        all_cols = ("check", "stage", "bgmusic", "bgmdate", "vol", "lS", "lE", "bak", "sel")
        on = self.var_use_select is not None and self.var_use_select.get()
        on_missing = (hasattr(self, "var_filter_only_missing_audio")
                      and self.var_filter_only_missing_audio is not None
                      and self.var_filter_only_missing_audio.get())
        # Exclusivo: Sin audios
        if on_missing:
            if hasattr(self, "chk_only_sel") and self.chk_only_sel is not None:
                self.chk_only_sel.configure(state="disabled")
            if hasattr(self, "chk_select") and self.chk_select is not None:
                self.chk_select.configure(state="disabled")
            if hasattr(self, "entry_filter") and self.entry_filter is not None:
                self.entry_filter.configure(state="disabled")
            if hasattr(self, "filter_mode_frame") and self.filter_mode_frame is not None:
                for child in self.filter_mode_frame.winfo_children():
                    try:
                        child.configure(state="disabled")
                    except tk.TclError:
                        pass
            if hasattr(self, "lbl_filter") and self.lbl_filter is not None:
                try:
                    self.lbl_filter.configure(foreground="gray")
                except tk.TclError:
                    pass
            if hasattr(self, "chk_only_missing") and self.chk_only_missing is not None:
                self.chk_only_missing.configure(state="normal")
            if on:
                self.tree.configure(displaycolumns=all_cols)
            else:
                self.tree.configure(displaycolumns=all_cols[:-1])
            return
        if on:
            self.tree.configure(displaycolumns=all_cols)
        else:
            self.tree.configure(displaycolumns=all_cols[:-1])
        if hasattr(self, "chk_only_sel") and self.chk_only_sel is not None:
            if on:
                self.chk_only_sel.configure(state="normal")
            else:
                self.chk_only_sel.configure(state="disabled")
                if (self.var_filter_only_in_select is not None
                        and self.var_filter_only_in_select.get()):
                    self.var_filter_only_in_select.set(False)
        if hasattr(self, "chk_select") and self.chk_select is not None:
            self.chk_select.configure(state="normal")
        if hasattr(self, "chk_only_missing") and self.chk_only_missing is not None:
            self.chk_only_missing.configure(state="normal")
        if hasattr(self, "entry_filter") and self.entry_filter is not None:
            self.entry_filter.configure(state="normal")
        if hasattr(self, "filter_mode_frame") and self.filter_mode_frame is not None:
            for child in self.filter_mode_frame.winfo_children():
                try:
                    child.configure(state="normal")
                except tk.TclError:
                    pass
        if hasattr(self, "lbl_filter") and self.lbl_filter is not None:
            try:
                self.lbl_filter.configure(foreground="black")
            except tk.TclError:
                pass

    def _on_use_select_change(self) -> None:
        """Cuando se activa/desactiva el checkbox, refrescar tabla."""
        # Si el filtro exclusivo 'Sin audios' esta activo, ignorar toggle de select
        if (hasattr(self, "var_filter_only_missing_audio")
                and self.var_filter_only_missing_audio is not None
                and self.var_filter_only_missing_audio.get()):
            return
        self._update_select_column_visibility()
        self._apply_filter()
        # Si se activa y no hay select_data, intentar autodetectar
        on = self.var_use_select is not None and self.var_use_select.get()
        if (on and self.select_data is None and self.mugen_root):
            self._auto_detect_select_def()
            self._apply_filter()
        # Refrescar label de estado de forma consistente
        self._refresh_select_status_label()

    def _on_missing_filter_change(self) -> None:
        """Filtro 'Sin audios': filtra stages sin bgm encontrado."""
        on_missing = self.var_filter_only_missing_audio.get()
        if on_missing:
            if (hasattr(self, "var_filter_only_in_select")
                    and self.var_filter_only_in_select.get()):
                self.var_filter_only_in_select.set(False)
        self._update_select_column_visibility()
        self._apply_filter()

    def _on_filter_change(self, *_a) -> None:
        # Preservar foco del entry general a través del rebuild
        had_focus = False
        try:
            had_focus = self.root.focus_get() == getattr(self, "entry_filter", None)
        except (tk.TclError, AttributeError):
            had_focus = False
        self._apply_filter()
        if had_focus:
            try:
                self.entry_filter.focus_set()
            except tk.TclError:
                pass

    # ====================================================================
    # Context menu (right-click on stages)
    # ====================================================================
    def _build_context_menu(self) -> tk.Menu:
        """Construye el menu contextual del Treeview. Se reconstruye al
        cambiar idioma. Los iconos son caracteres Unicode geometricos
        (no requieren imagenes externas ni dependencias) que se ven
        identicos en Windows/Linux/Mac."""
        t = I18n.instance()
        menu = tk.Menu(self.root, tearoff=0)

        # Iconos geometricos portables (no emojis, no imagenes).
        ICO_PREVIEW  = "\u25A6 "    # square grid (vista previa)
        ICO_EDITOR   = "\u270E "    # lower right pencil
        ICO_FOLDER   = "\u25A4 "    # square with horizontal fill (carpeta)
        ICO_COPY     = "\u2398 "    # next page
        ICO_REFRESH  = "\u21BB "    # clockwise open circle arrow
        ICO_SORT     = "\u2195 "    # up down arrow
        ICO_SORT_REV = "\u21F5 "    # downwards arrow leftwards
        ICO_NAME     = "\u270D "    # writing hand
        ICO_SUBDIR   = "\u25A2 "    # subdir marker
        ICO_PATH     = "\u279C "    # ruta completa
        ICO_BGM      = "\u266B "    # eighth note musical

        # Seccion: Ordenar
        sort_menu = tk.Menu(menu, tearoff=0)
        sort_menu.add_command(
            label=ICO_NAME + t.t("ctx_sort_name"),
            command=lambda: self._sort_stages("name"),
        )
        sort_menu.add_command(
            label=ICO_SUBDIR + t.t("ctx_sort_subdir"),
            command=lambda: self._sort_stages("subdir"),
        )
        sort_menu.add_command(
            label=ICO_PATH + t.t("ctx_sort_path"),
            command=lambda: self._sort_stages("path"),
        )
        sort_menu.add_command(
            label=ICO_BGM + t.t("ctx_sort_bgm"),
            command=lambda: self._sort_stages("bgmusic"),
        )
        sort_menu.add_separator()
        sort_menu.add_command(
            label=ICO_SORT_REV + t.t("ctx_sort_reverse"),
            command=lambda: self._sort_stages("reverse"),
        )
        menu.add_cascade(label=ICO_SORT + t.t("ctx_sort"), menu=sort_menu)

        menu.add_separator()

        # Seccion: Acciones por stage (con iconos)
        menu.add_command(
            label=ICO_PREVIEW + t.t("ctx_preview_stage"),
            command=self._ctx_preview_stage,
        )
        menu.add_command(
            label=ICO_EDITOR + t.t("ctx_open_editor"),
            command=self._ctx_open_editor,
        )
        menu.add_command(
            label=ICO_FOLDER + t.t("ctx_open_folder"),
            command=self._ctx_open_folder,
        )
        menu.add_command(
            label=ICO_COPY + t.t("ctx_copy_path"),
            command=self._ctx_copy_path,
        )
        menu.add_separator()

        menu.add_command(
            label=ICO_REFRESH + t.t("ctx_refresh"),
            command=self._rescan,
        )
        menu.add_separator()

        menu.add_command(
            label="\u2713 " + t.t("ctx_check_selected"),
            command=self._ctx_check_selected,
        )
        menu.add_command(
            label="\u2610 " + t.t("ctx_uncheck_selected"),
            command=self._ctx_uncheck_selected,
        )
        return menu

    def _show_context_menu(self, event) -> None:
        """Muestra el menu contextual. Selecciona la fila bajo el cursor."""
        row_id = self.tree.identify_row(event.y)
        if row_id:
            # Si la fila no esta seleccionada, seleccionarla
            if row_id not in self.tree.selection():
                self.tree.selection_set(row_id)
        # Reconstruir el menu por si cambio el idioma
        try:
            self._context_menu.destroy()
        except tk.TclError:
            pass
        self._context_menu = self._build_context_menu()
        try:
            self._context_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._context_menu.grab_release()

    def _sort_stages(self, mode: str) -> None:
        """Reordena _all_stages segun el modo y refresca la tabla."""
        if not self._all_stages:
            return
        if mode == "name":
            self._all_stages.sort(
                key=lambda s: s.def_path.name.lower()
            )
        elif mode == "subdir":
            # Agrupa por subdirectorio padre, luego por nombre
            self._all_stages.sort(
                key=lambda s: (
                    s.def_path.parent.as_posix().lower(),
                    s.def_path.name.lower(),
                )
            )
        elif mode == "path":
            # Ruta completa
            self._all_stages.sort(
                key=lambda s: s.def_path.as_posix().lower()
            )
        elif mode == "bgmusic":
            # Por bgmusic (vacios al final)
            self._all_stages.sort(
                key=lambda s: (
                    not (s.music.bgmusic is None or s.music.bgmusic == ""),
                    (s.music.bgmusic or "").lower(),
                    s.def_path.name.lower(),
                )
            )
        elif mode == "reverse":
            self._all_stages.reverse()
        self._apply_filter()

    def _get_context_target(self) -> Path | None:
        """Devuelve la ruta del .def bajo el cursor o el seleccionado."""
        sel = self.tree.selection()
        if not sel:
            return None
        return Path(sel[0])

    def _ctx_preview_stage(self) -> None:
        """Abre la vista previa de sprites del stage seleccionado."""
        t = I18n.instance()
        p = self._get_context_target()
        if p is None:
            messagebox.showwarning(t.t("warning"), t.t("ctx_no_selection"))
            return
        self._show_stage_preview(str(p))

    def _ctx_open_editor(self) -> None:
        """Abre el .def en el editor de texto por defecto del sistema."""
        t = I18n.instance()
        p = self._get_context_target()
        if p is None:
            messagebox.showwarning(t.t("warning"), t.t("ctx_no_selection"))
            return
        try:
            os.startfile(str(p))  # Windows: abre con app asociada
        except AttributeError:
            # Linux / Mac fallback
            import subprocess
            try:
                subprocess.Popen(["xdg-open", str(p)])
            except FileNotFoundError:
                try:
                    subprocess.Popen(["open", str(p)])
                except FileNotFoundError:
                    messagebox.showerror(
                        t.t("error"),
                        t.t("ctx_no_editor", str(p)),
                    )
                    return
        except OSError as e:
            messagebox.showerror(
                t.t("error"),
                t.t("ctx_editor_error", str(p), str(e)),
            )

    def _ctx_open_folder(self) -> None:
        """Abre la carpeta que contiene el .def en el explorador de archivos."""
        t = I18n.instance()
        p = self._get_context_target()
        if p is None:
            messagebox.showwarning(t.t("warning"), t.t("ctx_no_selection"))
            return
        folder = p.parent
        try:
            # En Windows: explorer.exe con el archivo seleccionado
            if sys.platform.startswith("win"):
                subprocess.Popen(["explorer", "/select,", str(p)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", str(p)])
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except OSError as e:
            # Fallback: abrir la carpeta
            try:
                os.startfile(str(folder))
            except AttributeError:
                import subprocess
                subprocess.Popen(["xdg-open", str(folder)])
            except Exception as e2:
                messagebox.showerror(
                    t.t("error"),
                    t.t("ctx_folder_error", str(folder), str(e2)),
                )

    def _ctx_copy_path(self) -> None:
        """Copia la ruta del .def al portapapeles."""
        t = I18n.instance()
        p = self._get_context_target()
        if p is None:
            messagebox.showwarning(t.t("warning"), t.t("ctx_no_selection"))
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(str(p))
            self._set_status(t.t("ctx_copied", str(p)))
        except tk.TclError as e:
            messagebox.showerror(t.t("error"), str(e))

    # --------------------------------------------------------------------
    # Tooltip para stages referenciados desde common1.cns
    # --------------------------------------------------------------------
    def _on_tree_motion(self, event) -> None:
        """Muestra tooltip al pasar el raton sobre un stage marcado."""
        iid = self.tree.identify_row(event.y)
        if not iid:
            self._hide_tooltip()
            return
        tags = self.tree.item(iid, "tags")
        has_common1 = "common1_ref" in tags or "common1_and_char_stage" in tags
        has_char = "char_stage_ref" in tags or "common1_and_char_stage" in tags
        has_missing_audio = "missing_audio" in tags
        has_bad_loopend = "bad_loopend" in tags
        if not has_common1 and not has_char and not has_missing_audio and not has_bad_loopend:
            self._hide_tooltip()
            return
        t = I18n.instance()
        lines: list[str] = []
        if has_common1:
            lines.append(t.t("common1_tooltip"))
        if has_char and iid in self._stage_char_refs:
            lines.append(t.t("stage_char_ref_tooltip", ", ".join(self._stage_char_refs[iid])))
        if has_missing_audio and iid in self._missing_audio_bgm:
            lines.append(t.t("audio_missing_tooltip", self._missing_audio_bgm[iid]))
        if has_bad_loopend and iid in self._bad_loopend_values:
            lines.append(t.t("stage_bad_loopend_tooltip", self._bad_loopend_values[iid]))
        text = "\n".join(lines)
        bg = "#ff6666" if has_bad_loopend else "#ffffcc"
        fg = "white" if has_bad_loopend else "#333"
        if self._tooltip is None:
            self._tooltip = tk.Toplevel(self.root)
            self._tooltip.wm_overrideredirect(True)
            self._tooltip.wm_geometry("+0+0")
            lbl = ttk.Label(
                self._tooltip, text=text, background=bg,
                foreground=fg, relief="solid", borderwidth=1,
                padding=(6, 3),
            )
            lbl.pack()
        else:
            for child in self._tooltip.winfo_children():
                if isinstance(child, ttk.Label):
                    child.configure(text=text, background=bg, foreground=fg)
        x = event.x_root + 15
        y = event.y_root + 10
        self._tooltip.wm_geometry(f"+{x}+{y}")

    def _hide_tooltip(self) -> None:
        if self._tooltip is not None:
            try:
                self._tooltip.destroy()
            except tk.TclError:
                pass
            self._tooltip = None

    def _show_widget_tooltip(self, widget: tk.Widget, text: str) -> None:
        """Muestra un tooltip al pasar el raton sobre un widget."""
        def _enter(event=None) -> None:
            self._hide_tooltip()
            self._tooltip = tk.Toplevel(self.root)
            self._tooltip.wm_overrideredirect(True)
            x = event.x_root + 12 if event else widget.winfo_rootx() + 12
            y = event.y_root + 8 if event else widget.winfo_rooty() + 8
            self._tooltip.wm_geometry(f"+{x}+{y}")
            ttk.Label(self._tooltip, text=text, background="#ffffcc",
                      foreground="#333", relief="solid", borderwidth=1,
                      padding=(4, 2), font=("", 8)).pack()
        def _leave(event=None) -> None:
            self._hide_tooltip()
        widget.bind("<Enter>", _enter, add="+")
        widget.bind("<Leave>", _leave, add="+")

    def _on_tree_click(self, event) -> None:
        """Click handler: si el click fue en la columna 'check', toggle."""
        region = self.tree.identify_region(event.x, event.y)
        if region != "cell":
            return
        col = self.tree.identify_column(event.x)
        iid = self.tree.identify_row(event.y)
        if not iid or col != "#1":  # #1 = primera columna (check)
            return
        # Toggle el estado
        new_state = not self._check_state.get(iid, False)
        self._check_state[iid] = new_state
        t = I18n.instance()
        check_cell = t.t("col_checked") if new_state else t.t("col_unchecked")
        # Solo actualizar la celda check (la primera)
        current = list(self.tree.item(iid, "values"))
        if current:
            current[0] = check_cell
            self.tree.item(iid, values=current)
        self._update_apply_count_label()

    def _update_apply_count_label(self) -> None:
        """Actualiza el contador 'N stages seleccionados' cerca de los botones."""
        if not self._apply_count_label:
            return
        t = I18n.instance()
        n_checked = sum(1 for v in self._check_state.values() if v)
        n_sel = len(self.tree.selection())
        total = n_checked if n_checked > 0 else n_sel
        if total > 0:
            self._apply_count_label.configure(
                text=t.t("apply_n_count", total)
            )
        else:
            self._apply_count_label.configure(text="")
        self._update_bottom_counts()

    def _update_bottom_counts(self) -> None:
        """Actualiza la barra de estado inferior con conteos."""
        n_checked = sum(1 for v in self._check_state.values() if v)
        n_sel = len(self.tree.selection())
        parts = []
        if n_checked > 0:
            parts.append(f"\u2713 {n_checked}")
        if n_sel > 0:
            parts.append(f"Sel {n_sel}")
        self.var_bottom_counts.set((" | ").join(parts))

    def _get_checked_paths(self) -> list[Path]:
        """Devuelve la lista de paths marcados con checkbox."""
        return [Path(iid) for iid, checked in self._check_state.items() if checked]

    def _check_all(self) -> None:
        """Marca todos los stages visibles con checkbox."""
        for iid in self.tree.get_children():
            self._check_state[iid] = True
        self._apply_filter()
        self._update_apply_count_label()

    def _uncheck_all(self) -> None:
        """Desmarca todos los stages."""
        self._check_state.clear()
        self._apply_filter()
        self._update_apply_count_label()

    def _invert_checks(self) -> None:
        """Invierte el estado de los checkboxes."""
        for iid in self.tree.get_children():
            self._check_state[iid] = not self._check_state.get(iid, False)
        self._apply_filter()
        self._update_apply_count_label()

    def _ctx_check_selected(self) -> None:
        """Marca con checkbox todos los stages seleccionados en el tree."""
        for iid in self.tree.selection():
            self._check_state[iid] = True
        self._apply_filter()
        self._update_apply_count_label()

    def _ctx_uncheck_selected(self) -> None:
        """Desmarca el checkbox de todos los stages seleccionados."""
        for iid in self.tree.selection():
            self._check_state[iid] = False
        self._apply_filter()
        self._update_apply_count_label()

    def _sort_stages_tree(self, col_id: str, toggle: bool = True) -> None:
        """Ordena el Treeview de stages por la columna indicada."""
        if self._tree_sort_key == col_id:
            if toggle:
                self._tree_sort_rev = not self._tree_sort_rev
        else:
            self._tree_sort_key = col_id
            self._tree_sort_rev = False
        # Convertir a (valor_ordenable, iid) y ordenar
        items = []
        for kid in self.tree.get_children(""):
            val = self.tree.set(kid, col_id)
            if col_id in ("vol", "lS", "lE"):
                try:
                    val = int(val)
                except ValueError:
                    val = 0
            elif col_id == "sel":
                val = val.lower()
                if val == "-":
                    val = "zzz"
            else:
                val = val.lower()
            items.append((val, kid))
        items.sort(key=lambda t: t[0], reverse=self._tree_sort_rev)
        for idx, (_, kid) in enumerate(items):
            self.tree.move(kid, "", idx)

    def _build_stage_char_map(self) -> None:
        """Construye mapa: normalized_stage_path -> [nombres_personaje]
        a partir de _sm_data_char (Stage Manager)."""
        from scanner_select import _normalize_path, _path_variants
        self._stage_char_map = {}
        self._stage_char_refs = {}
        self._bad_loopend_values = {}
        if not hasattr(self, '_sm_data_char') or not self._sm_data_char:
            return
        for entry in self._sm_data_char:
            if not entry.stage:
                continue
            norm = _normalize_path(entry.stage)
            for variant in _path_variants(norm):
                self._stage_char_map.setdefault(variant, []).append(entry.name)

    def _apply_filter(self) -> None:
        if self._defer_refresh("stages"):
            return
        self._build_stage_char_map()
        flt = self.var_filter.get().lower().strip() if hasattr(self, "var_filter") and self.var_filter is not None else ""
        filter_mode = self.var_filter_mode.get() if hasattr(self, "var_filter_mode") and self.var_filter_mode is not None else "stage"
        if filter_mode not in ("stage", "music", "character"):
            filter_mode = "stage"
        t = I18n.instance()
        # Si el filtro exclusivo 'Sin audios' esta activo, el buscador queda
        # deshabilitado visualmente y se ignora su valor.
        _only_missing_tmp = (hasattr(self, "var_filter_only_missing_audio")
                             and self.var_filter_only_missing_audio is not None
                             and self.var_filter_only_missing_audio.get())
        if _only_missing_tmp:
            flt = ""
        # Preservar foco del cuadro de busqueda a traves del rebuild del tree
        _focused_entry = None
        try:
            cur_focus = self.root.focus_get()
            if cur_focus is getattr(self, "entry_filter", None):
                _focused_entry = cur_focus
        except (tk.TclError, AttributeError):
            _focused_entry = None
        for item in self.tree.get_children():
            self.tree.delete(item)
        use_select = (self.var_use_select is not None
                      and self.var_use_select.get()
                      and self.select_data is not None)
        only_in_select = (use_select
                          and self.var_filter_only_in_select is not None
                          and self.var_filter_only_in_select.get())
        only_missing = (hasattr(self, "var_filter_only_missing_audio")
                        and self.var_filter_only_missing_audio is not None
                        and self.var_filter_only_missing_audio.get())
        for s in self._all_stages:
            stage_name = str(s.def_path)
            if filter_mode == "character":
                # Modo Personaje: mostrar SOLO escenarios asignados a personajes,
                # aun con el buscador vacio; si hay texto, filtrar por nombre.
                stage_char_names: list[str] = []
                if self.mugen_root is not None:
                    try:
                        rel_char = path_cache.relative_to(
                            s.def_path, self.mugen_root
                        ).as_posix()
                    except (ValueError, OSError):
                        rel_char = s.def_path.name
                    from scanner_select import _normalize_path as _np, _path_variants as _pv
                    for _v in _pv(_np(rel_char)):
                        if _v in self._stage_char_map:
                            stage_char_names = self._stage_char_map[_v]
                            break
                if not stage_char_names:
                    continue
                if flt and not any(flt in _n.lower() for _n in stage_char_names):
                    continue
            elif flt:
                if filter_mode == "stage":
                    if flt not in stage_name.lower():
                        continue
                elif filter_mode == "music":
                    # Solo el bgm del stage (columna bgmusic), no system.def
                    if flt not in (s.music.bgmusic or "").lower():
                        continue
            # Calcular columna "En select"
            if use_select and self.mugen_root is not None:
                try:
                    rel = path_cache.relative_to(s.def_path, self.mugen_root)
                    rel_str = rel.as_posix()
                except (ValueError, OSError):
                    rel_str = s.def_path.name
                enabled = is_stage_enabled(rel_str, self.select_data)
                if enabled is True:
                    sel_cell = t.t("in_select")
                elif enabled is False:
                    sel_cell = t.t("not_in_select")
                else:
                    sel_cell = t.t("select_not_loaded")
            else:
                sel_cell = t.t("select_not_loaded")
            # Sub-filtro: ocultar stages que NO estan en select.def
            if only_in_select and enabled is not True:
                continue
            # Sub-filtro: solo stages sin audios (bgm vacio o archivo no encontrado)
            if only_missing:
                bgm = s.music.bgmusic
                has_audio = False
                if bgm and bgm.strip():
                    # Existe bgm definido -> verificar que archivo exista
                    if self._resolve_audio_path_with_mugen(bgm, self.mugen_root) is not None:
                        has_audio = True
                    elif Path(bgm).is_file():
                        has_audio = True
                # Si tiene audio, no mostrarlo en filtro sin audios
                if has_audio:
                    continue
            # Checkbox state: preservado del estado previo
            iid = str(s.def_path)
            checked = self._check_state.get(iid, False)
            check_cell = t.t("col_checked") if checked else t.t("col_unchecked")
            # Comprobar si este stage esta referenciado desde common1.cns
            # o si coincide con un escenario de personaje (Stage Manager)
            tags: list[str] = []
            if self.mugen_root is not None:
                try:
                    rel = path_cache.relative_to(
                        s.def_path, self.mugen_root
                    ).as_posix()
                except (ValueError, OSError):
                    rel = s.def_path.name
                # char stage
                from scanner_select import _normalize_path, _path_variants
                is_common1 = self._common1_stages and rel in self._common1_stages
                is_char = False
                for variant in _path_variants(_normalize_path(rel)):
                    if variant in self._stage_char_map:
                        self._stage_char_refs[iid] = self._stage_char_map[variant]
                        is_char = True
                        break
                if is_common1 and is_char:
                    tags.append("common1_and_char_stage")
                elif is_common1:
                    tags.append("common1_ref")
                elif is_char:
                    tags.append("char_stage_ref")
            # Detectar audio faltante
            if s.music.bgmusic and self.mugen_root:
                if self._resolve_audio_path_with_mugen(s.music.bgmusic, self.mugen_root) is None:
                    tags.append("missing_audio")
                    self._missing_audio_bgm[iid] = s.music.bgmusic
            # Detectar valor erroneo de loopend (=1 o < -1)
            le = s.music.bgmloopend
            if le is not None and (le == 1 or le < -1):
                tags.append("bad_loopend")
                self._bad_loopend_values[iid] = le
            bgm_date_str = datetime.fromtimestamp(s.def_path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            self.tree.insert(
                "", "end", iid=iid,
                values=(
                    check_cell,
                    stage_name,
                    s.music.bgmusic or t.t("no_music"),
                    bgm_date_str,
                    s.music.bgmvolume if s.music.bgmvolume is not None else "-",
                    s.music.bgmloopstart if s.music.bgmloopstart is not None else "-",
                    s.music.bgmloopend if s.music.bgmloopend is not None else "-",
                    "OK" if has_backup(s.def_path, BACKUP_ROOT, self.mugen_root) else "X",
                    sel_cell,
                ),
                tags=tags,
            )
        if self._tree_sort_key:
            self._sort_stages_tree(self._tree_sort_key, toggle=False)
        # Restaurar foco si alguno de los filtros lo tenía
        if _focused_entry is not None:
            try:
                _focused_entry.focus_set()
            except tk.TclError:
                pass

    # ====================================================================
    # System music tab
    # ====================================================================
    def _build_system_tab(self, parent: ttk.Frame) -> None:
        """Pestana para editar la musica del sistema (data/system.def)."""
        t = I18n.instance()
        parent.columnconfigure(0, weight=3)
        parent.columnconfigure(1, weight=1)
        parent.rowconfigure(1, weight=1)

        # --- Columna izquierda: path, tabla, edicion, botones ---
        left = ttk.Frame(parent)
        left.grid(row=0, column=0, rowspan=5, sticky="nsew", padx=(5, 2), pady=0)
        left.columnconfigure(0, weight=1)
        left.rowconfigure(1, weight=1)

        # --- Marco superior: ruta del system.def ---
        top = ttk.LabelFrame(left, text="system.def")
        top.grid(row=0, column=0, sticky="ew", padx=0, pady=5)
        top.columnconfigure(1, weight=1)

        self.var_system_path = tk.StringVar(value="")
        ttk.Entry(top, textvariable=self.var_system_path, state="readonly").grid(
            row=0, column=0, columnspan=2, sticky="ew", padx=5, pady=5
        )
        btn_edit_sys = tk.Button(top, text=t.t("edit_system_def"),
                                 command=self._open_system_def_editor,
                                 foreground="red")
        btn_edit_sys.grid(row=0, column=2, padx=5, pady=5)
        self._i18n(btn_edit_sys, "edit_system_def")

        btn_auto = ttk.Button(top, text=t.t("auto"),
                              command=lambda: self._auto_detect_system_def(force=True))
        btn_auto.grid(row=1, column=0, padx=5, pady=5, sticky="w")
        self._i18n(btn_auto, "auto")

        btn_browse = ttk.Button(top, text=t.t("browse"),
                                command=self._pick_system_def)
        btn_browse.grid(row=1, column=1, padx=5, pady=5, sticky="w")
        self._i18n(btn_browse, "browse")

        self.lbl_system_status = ttk.Label(top, text="", foreground="gray")
        self.lbl_system_status.grid(row=2, column=0, columnspan=2, sticky="w", padx=5, pady=(0, 5))

        # --- Tabla de slots ---
        table_frame = ttk.LabelFrame(left)
        self._i18n(table_frame, "system_slots_title")
        table_frame.grid(row=1, column=0, sticky="nsew", padx=0, pady=5)
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)

        cols = ("check", "slot", "bgm", "vol", "loop", "lS", "lE")
        self.system_tree = ttk.Treeview(
            table_frame, columns=cols, show="headings", selectmode="extended"
        )
        self._system_headings = [
            ("check", "col_check", 40, "center"),
            ("slot", "system_col_slot", 80, "w"),
            ("bgm",  "system_col_bgm", 280, "w"),
            ("vol",  "col_vol", 60, "center"),
            ("loop", "system_col_loop", 60, "center"),
            ("lS",   "col_ls", 80, "center"),
            ("lE",   "col_le", 80, "center"),
        ]
        for col, key, width, anchor in self._system_headings:
            self.system_tree.heading(col, text=t.t(key))
            self.system_tree.column(col, width=width, anchor=anchor)
        self.system_tree.grid(row=0, column=0, sticky="nsew")

        sb = ttk.Scrollbar(table_frame, orient="vertical", command=self.system_tree.yview)
        self.system_tree.configure(yscrollcommand=sb.set)
        sb.grid(row=0, column=1, sticky="ns")

        self._system_check_state: dict[str, bool] = {}
        self.system_tree.bind("<Button-1>", self._on_system_tree_click)

        self.system_data: SystemDefData | None = None

        # --- Apply Panel (banco / sin musica + volumen + loop) ---
        self.var_sys_audio_bank_id = tk.StringVar(value="")
        self.var_sys_change_volume = tk.BooleanVar(value=True)
        self.var_sys_volume = tk.IntVar(value=VOLUME_DEFAULT)
        self.var_sys_loop = tk.IntVar(value=1)
        self.var_sys_no_music = tk.BooleanVar(value=False)

        apply_frame = ttk.LabelFrame(left)
        self._i18n(apply_frame, "audio_source")
        apply_frame.grid(row=2, column=0, sticky="ew", padx=0, pady=5)
        apply_frame.columnconfigure(2, weight=1)

        # Row 0: sin musica + banco + combo (juntos)
        self._rb_no_music = ttk.Radiobutton(
            apply_frame, text=t.t("system_no_music"),
            variable=self.var_sys_no_music, value=True,
            command=self._on_sys_no_music_change)
        self._rb_no_music.grid(row=0, column=0, sticky="w", padx=5, pady=2)
        self._i18n(self._rb_no_music, "system_no_music")

        bank_row = ttk.Frame(apply_frame)
        bank_row.grid(row=0, column=1, sticky="w", pady=2)
        self._rb_bank_opt = ttk.Radiobutton(
            bank_row, text=t.t("source_bank"),
            variable=self.var_sys_no_music, value=False,
            command=self._on_sys_no_music_change)
        self._rb_bank_opt.pack(side="left")
        self._i18n(self._rb_bank_opt, "source_bank")
        self._sys_combo_bank = ttk.Combobox(
            bank_row, textvariable=self.var_sys_audio_bank_id,
            values=self.bank.list_ids(), state="readonly", width=35)
        self._sys_combo_bank.pack(side="left", padx=(5, 0))
        self._sys_combo_bank.bind("<<ComboboxSelected>>",
                                  lambda e: self._update_system_apply_btn())

        # Row 1: volumen
        self.chk_sys_volume = ttk.Checkbutton(apply_frame, text=t.t("change_volume"),
                                               variable=self.var_sys_change_volume)
        self.chk_sys_volume.grid(row=1, column=0, sticky="w", padx=5, pady=2)
        self._i18n(self.chk_sys_volume, "change_volume")
        vol_f = ttk.Frame(apply_frame)
        vol_f.grid(row=1, column=1, sticky="ew", padx=5, pady=2)
        self.scale_sys_volume = ttk.Scale(vol_f, from_=VOLUME_MIN, to=VOLUME_MAX,
                                           variable=self.var_sys_volume, length=300)
        self.scale_sys_volume.pack(side="left")
        self.lbl_sys_volume_val = ttk.Label(vol_f, text=str(VOLUME_DEFAULT), width=4)
        self.lbl_sys_volume_val.pack(side="left", padx=2)
        def _update_sys_vol_label(*_a):
            v = self.var_sys_volume.get()
            fg = "red" if v > VOLUME_DEFAULT else "black"
            self.lbl_sys_volume_val.configure(text=str(v), foreground=fg)
        self.var_sys_volume.trace_add("write", _update_sys_vol_label)
        _update_sys_vol_label()
        self.btn_sys_vol_minus = ttk.Button(vol_f, text="-", width=2,
            command=lambda: self.var_sys_volume.set(
                max(VOLUME_MIN, self.var_sys_volume.get()-1)))
        self.btn_sys_vol_minus.pack(side="left")
        self.btn_sys_vol_plus = ttk.Button(vol_f, text="+", width=2,
            command=lambda: self.var_sys_volume.set(
                min(VOLUME_MAX, self.var_sys_volume.get()+1)))
        self.btn_sys_vol_plus.pack(side="left")

        # Row 2: loop
        self.chk_sys_loop = ttk.Checkbutton(apply_frame, text=t.t("system_col_loop"),
                                             variable=self.var_sys_loop)
        self.chk_sys_loop.grid(row=2, column=0, sticky="w", padx=5, pady=2)
        self._i18n(self.chk_sys_loop, "system_col_loop")

        # Row 3: botones
        btn_f = ttk.Frame(apply_frame)
        btn_f.grid(row=3, column=0, columnspan=2, sticky="e", padx=5, pady=5)
        self.btn_sys_cancel = ttk.Button(btn_f, text=t.t("cancel_apply"),
                                          command=self._cancel_system_edit)
        self.btn_sys_cancel.pack(side="right", padx=4)
        self._i18n(self.btn_sys_cancel, "cancel_apply")
        self.btn_sys_apply = ttk.Button(btn_f, text=t.t("system_apply_selected"),
                                         command=self._apply_system_selected)
        self.btn_sys_apply.pack(side="right", padx=4)
        self._i18n(self.btn_sys_apply, "system_apply_selected")
        self._update_system_apply_btn()
        self._on_sys_no_music_change()

        # --- Columna derecha: parametros de sonido (snd) con scroll ---
        self._snd_frame = ttk.LabelFrame(parent)
        self._i18n(self._snd_frame, "system_sound_params")
        self._snd_frame.grid(row=0, column=1, rowspan=3, sticky="nsew",
                             padx=(2, 5), pady=5)
        self._snd_frame.columnconfigure(0, weight=1)
        self._snd_frame.rowconfigure(0, weight=1)
        snd_canvas = tk.Canvas(self._snd_frame, borderwidth=0, highlightthickness=0)
        snd_sb = ttk.Scrollbar(self._snd_frame, orient="vertical", command=snd_canvas.yview)
        self._snd_inner = ttk.Frame(snd_canvas)
        self._snd_inner.bind("<Configure>",
                             lambda e: snd_canvas.configure(scrollregion=snd_canvas.bbox("all")))
        snd_canvas.create_window((0, 0), window=self._snd_inner, anchor="nw")
        snd_canvas.configure(yscrollcommand=snd_sb.set)
        snd_canvas.grid(row=0, column=0, sticky="nsew")
        snd_sb.grid(row=0, column=1, sticky="ns")
        self._rebuild_snd_params()

    def _cancel_system_edit(self) -> None:
        """Cancelar: no hay panel de edicion, solo recarga la tabla."""
        if not self.system_data:
            return
        self._refresh_system_table()
        self._refresh_info_fields()

    def _load_system_def(self, p: Path) -> None:
        """Carga un system.def ya elegido (parse + ruta + refrescos)."""
        from system_def import parse_system_def

        t = I18n.instance()
        self.system_data = parse_system_def(p)
        self.var_system_path.set(str(p))
        self.lbl_system_status.configure(
            text=t.t("system_auto_detected", p.name), foreground="green"
        )
        self._refresh_system_table()
        self._refresh_info_fields()
        self._rebuild_snd_params()

    def _auto_detect_system_def(self, force: bool = False) -> None:
        """Auto-detecta system.def (directos + subdirectorios de data/).
        Solo pregunta cual usar la primera vez (sin ruta valida en sesion);
        el boton Auto fuerza con force=True."""
        t = I18n.instance()
        if not self.mugen_root:
            messagebox.showwarning(t.t("warning"), t.t("select_mugen_first"))
            return
        # Ruta ya valida: solo cargar si falta (p. ej. sesion restaurada)
        cur = self.var_system_path.get().strip() if hasattr(self, "var_system_path") else ""
        if cur and Path(cur).is_file() and not force:
            loaded = ""
            try:
                if self.system_data is not None and self.system_data.file_path:
                    loaded = str(Path(self.system_data.file_path).resolve())
            except (OSError, AttributeError):
                loaded = ""
            try:
                cur_resolved = str(Path(cur).resolve())
            except OSError:
                cur_resolved = cur
            if loaded == cur_resolved and loaded:
                return
            self._load_system_def(Path(cur))
            return
        from system_def import find_system_defs
        cands = find_system_defs(self.mugen_root)
        if not cands:
            self.system_data = None
            self.var_system_path.set("")
            self.lbl_system_status.configure(
                text=t.t("system_not_found"), foreground="orange"
            )
            self._refresh_system_table()
            return
        if len(cands) > 1:
            try:
                base = self.mugen_root.resolve()
                options = []
                for c in cands:
                    try:
                        options.append(c.resolve().relative_to(base).as_posix())
                    except (ValueError, OSError):
                        options.append(c.name)
            except OSError:
                options = [c.name for c in cands]
            current = next((i for i, c in enumerate(cands) if cur and str(c).lower() == cur.lower()), 0)
            dlg = SystemPickDialog(self.root, options, current=current)
            self.root.wait_window(dlg)
            if dlg.result:
                idx = options.index(dlg.result) if dlg.result in options else 0
                target = cands[idx]
            elif cur and Path(cur).is_file():
                # Cancelar con ruta previa valida: no se toca nada
                target = Path(cur)
            else:
                # Cancelar sin ruta previa: el primero por prioridad
                target = cands[0]
        else:
            target = cands[0]
        has_prev = bool(cur and Path(cur).is_file())
        if not has_prev:
            # Sin ruta previa (primera vez): carga directa, el dialogo ya eligio
            self._load_system_def(target)
            return
        try:
            target_resolved = str(target.resolve())
        except OSError:
            target_resolved = str(target)
        try:
            cur_resolved = str(Path(cur).resolve()) if cur else ""
        except OSError:
            cur_resolved = cur
        if cur_resolved and target_resolved == cur_resolved:
            # Misma ruta: asegurar cargado sin preguntar
            loaded = ""
            try:
                if self.system_data is not None and self.system_data.file_path:
                    loaded = str(Path(self.system_data.file_path).resolve())
            except (OSError, AttributeError):
                loaded = ""
            if loaded != target_resolved or not loaded:
                self._load_system_def(target)
            return
        # La ruta cambia: preguntar si se establece (y asi queda guardada)
        try:
            display = target.resolve().relative_to(self.mugen_root.resolve()).as_posix()
        except (ValueError, OSError):
            display = target.name
        if not messagebox.askyesno(
            t.t("app_title"), t.t("system_assign_confirm", display), parent=self.root
        ):
            return
        self._load_system_def(target)
        self._save_current_session()

    def _pick_system_def(self) -> None:
        t = I18n.instance()
        initial = ""
        if self.mugen_root:
            data = self.mugen_root / "data"
            if data.is_dir():
                initial = str(data)
        f = filedialog.askopenfilename(
            title=t.t("system_file_label"),
            initialdir=initial,
            filetypes=[("System.def", "system.def System.def *.def"), (I18n.instance().t("files_all"), "*.*")],
        )
        if not f:
            return
        # Confirmar la asignacion: al cambiar de ruta siempre se pregunta
        if not messagebox.askyesno(
            t.t("app_title"), t.t("system_assign_confirm", f), parent=self.root
        ):
            return
        self._load_system_def(Path(f))
        self._save_current_session()

    def _refresh_system_table(self) -> None:
        """Actualiza la tabla de slots del system.def."""
        t = I18n.instance()
        for item in self.system_tree.get_children():
            self.system_tree.delete(item)
        if not self.system_data:
            return
        from system_def import MUSIC_SLOTS
        # Detectar slots que realmente existen en el fichero
        import re
        self._file_slots: set[str] = set()
        if self.system_data.file_path:
            try:
                raw = self.system_data.file_path.read_text("utf-8", errors="replace")
                for sn in MUSIC_SLOTS:
                    if re.search(rf"^{re.escape(sn)}\.bgm\s*=", raw, re.MULTILINE | re.IGNORECASE):
                        self._file_slots.add(sn)
            except Exception:
                pass
        self.system_tree.tag_configure("missing_slot", foreground="gray")
        for slot_name in MUSIC_SLOTS:
            exists = slot_name in self._file_slots
            slot = self.system_data.get(slot_name)
            check_text = (t.t("col_checked")
                          if self._system_check_state.get(slot_name, False) and exists
                          else t.t("col_unchecked"))
            tags = () if exists else ("missing_slot",)
            self.system_tree.insert(
                "", "end", iid=slot_name,
                values=(
                    check_text,
                    slot_name,
                    slot.bgm or t.t("system_no_music"),
                    slot.volume if slot.volume is not None else "-",
                    slot.loop if slot.loop is not None else "-",
                    slot.loopstart if slot.loopstart is not None else "-",
                    slot.loopend if slot.loopend is not None else "-",
                ),
                tags=tags,
            )

    def _refresh_info_fields(self) -> None:
        """Actualiza los campos [Info] name/author/versiondate desde system_data."""
        sd = getattr(self, "system_data", None)
        if sd:
            self.var_info_name.set(sd.info_name)
            self.var_info_author.set(sd.info_author)
            self.var_info_versiondate.set(sd.info_versiondate)
        else:
            self.var_info_name.set("")
            self.var_info_author.set("")
            self.var_info_versiondate.set("")

    def _rebuild_snd_params(self) -> None:
        """Reconstruye los entry widgets de parametros de sonido desde system_data."""
        for w in self._snd_inner.winfo_children():
            w.destroy()
        self._system_snd_vars: dict[str, tk.StringVar] = {}
        self._system_snd_active: dict[str, tk.BooleanVar] = {}
        self._system_snd_widgets: dict[str, tuple[ttk.Label, ttk.Entry]] = {}
        sd = getattr(self, "system_data", None)
        if not sd or not sd.sound_params:
            return

        groups: dict[str, list[tuple[str, str, str, bool]]] = {}
        for section, key, value, commented in sd.sound_params:
            groups.setdefault(section, []).append((section, key, value, commented))

        section_order = sorted(groups.keys(),
                               key=lambda s: (0 if "title" in s.lower() else
                                              1 if "select" in s.lower() else
                                              2 if "option" in s.lower() else 3, s))

        row_offset = 0
        ncols = 2

        if sd.snd_file:
            ttk.Label(self._snd_inner,
                      text="snd = " + sd.snd_file,
                      font=("", 9, "italic")).grid(
                row=row_offset, column=0, columnspan=ncols * 3,
                sticky="w", padx=5, pady=(0, 4)
            )
            row_offset += 1

        def _place_slot(sec: str, key: str, value: str,
                        commented: bool, row: int, col: int) -> None:
            uid = f"{sec}|{key}"
            active_var = tk.BooleanVar(value=not commented)
            self._system_snd_active[uid] = active_var
            ttk.Checkbutton(
                self._snd_inner, variable=active_var,
                command=lambda u=uid: self._on_snd_active_toggle(u)
            ).grid(row=row, column=col, sticky="w", padx=(5, 0), pady=2)
            label = ttk.Label(self._snd_inner, text=key + ":")
            label.grid(row=row, column=col + 1, sticky="w", padx=(2, 2), pady=2)
            var = tk.StringVar(value=value)
            self._system_snd_vars[uid] = var
            ent = ttk.Entry(self._snd_inner, textvariable=var, width=14)
            ent.grid(row=row, column=col + 2, sticky="w", padx=(0, 2), pady=2)
            self._system_snd_widgets[uid] = (label, ent)
            self._apply_snd_active_style(uid, not commented)
            var.trace_add("write", lambda *_, u=uid: self._snd_schedule_save())

        for section in section_order:
            items = groups[section]
            ttk.Label(self._snd_inner, text="[" + section + "]",
                      font=("", 9, "bold")).grid(
                row=row_offset, column=0, columnspan=6,
                sticky="w", padx=5, pady=(8, 2)
            )
            row_offset += 1
            left_items = [(k, v, c) for (_, k, v, c) in items
                          if not k.startswith("p2.")]
            right_items = [(k, v, c) for (_, k, v, c) in items
                           if k.startswith("p2.")]
            n_rows = max(len(left_items), len(right_items))
            for i in range(n_rows):
                if i < len(left_items):
                    _place_slot(section, *left_items[i], row_offset, 0)
                if i < len(right_items):
                    _place_slot(section, *right_items[i], row_offset, 3)
                row_offset += 1

        for c in range(ncols * 3):
            self._snd_inner.columnconfigure(c, weight=0)

    def _on_snd_active_toggle(self, uid: str) -> None:
        self._apply_snd_active_style(uid, self._system_snd_active[uid].get())
        self._snd_schedule_save()

    def _snd_schedule_save(self) -> None:
        """Programa un guardado automatico de sonido con debounce de 500ms."""
        if hasattr(self, "_snd_save_id") and self._snd_save_id:
            try:
                self.root.after_cancel(self._snd_save_id)
            except Exception:
                pass
        self._snd_save_id = self.root.after(500, self._snd_do_save)

    def _snd_do_save(self) -> None:
        """Guarda los parametros de sonido actuales al system.def."""
        self._snd_save_id = None
        if not self.system_data or not self.system_data.file_path:
            return
        from system_replacer import SystemApplyConfig, apply_to_system_def
        from system_def import parse_system_def
        from config import BACKUP_ROOT
        changes = self._collect_sound_changes()
        if not changes:
            return
        cfg = SystemApplyConfig(sound_changes=changes)
        apply_to_system_def(
            self.system_data.file_path, cfg,
            do_backup=True, backup_root=BACKUP_ROOT, mugen_root=self.mugen_root,
        )
        # Recargar datos para mantener sincronia
        self.system_data = parse_system_def(self.system_data.file_path)
        self._rebuild_snd_params()

    def _apply_snd_active_style(self, uid: str, active: bool) -> None:
        label, entry = self._system_snd_widgets.get(uid, (None, None))
        fg = "gray" if not active else "black"
        if label:
            label.configure(foreground=fg)
        if entry:
            entry.configure(foreground=fg)

    def _open_system_def_editor(self) -> None:
        """Abre system.def en el editor de texto por defecto."""
        p = self.var_system_path.get().strip()
        if not p or not Path(p).exists():
            return
        os.startfile(p)

    def _collect_sound_changes(self) -> dict[str, tuple[str, bool]]:
        """Recoge cambios en los parametros de sonido.
        Devuelve {uid: (nuevo_valor, comentado)} donde uid = 'seccion|clave'."""
        if not self.system_data:
            return {}
        changes: dict[str, tuple[str, bool]] = {}
        for uid, var in self._system_snd_vars.items():
            new_val = var.get().strip()
            # active=True -> checkbox marcado -> NO comentado
            new_cmt = not self._system_snd_active[uid].get()
            target_section, target_key = uid.split("|", 1)
            cur_val = ""
            cur_cmt = False
            for sec, key, val, cmt in self.system_data.sound_params:
                if sec == target_section and key == target_key:
                    cur_val = val
                    cur_cmt = cmt
                    break
            if new_val != cur_val or new_cmt != cur_cmt:
                changes[uid] = (new_val, new_cmt)
        return changes

    def _apply_system_changes(self) -> None:
        """Aplica los cambios del slot actual y parametros de sonido al system.def."""
        t = I18n.instance()
        if not self.system_data or not self.system_data.file_path:
            messagebox.showwarning(t.t("warning"), t.t("system_no_file"))
            return
        changes, ok = self._collect_system_changes()
        sound_changes = self._collect_sound_changes()
        if not ok and not sound_changes:
            messagebox.showinfo(t.t("info"), t.t("system_no_changes"))
            return
        # Confirmar
        lines = []
        if changes:
            slot_name = self.var_system_slot.get()
            for k in changes[slot_name].keys():
                kk = f"{slot_name}.bgm.{k}" if k != "bgm" else f"{slot_name}.bgm"
                lines.append(kk)
        if sound_changes:
            lines.extend(sound_changes.keys())
        if not messagebox.askyesno(
            t.t("app_title"),
            f"{t.t('system_confirm', '...', ', '.join(lines))}",
        ):
            # Recargar datos desde disco para reflejar cambios externos
            if self.system_data and self.system_data.file_path:
                self.system_data = parse_system_def(self.system_data.file_path)
                self._refresh_system_table()
                self._refresh_system_edit_panel()
            return
        # Aplicar
        from system_replacer import SystemApplyConfig, apply_to_system_def
        cfg = SystemApplyConfig(changes=changes, sound_changes=sound_changes)
        result = apply_to_system_def(
            self.system_data.file_path, cfg,
            do_backup=True,
            backup_root=BACKUP_ROOT,
            mugen_root=self.mugen_root,
        )
        if result.status == "applied":
            messagebox.showinfo(t.t("app_title"), result.message)
            # Recargar
            self.system_data = parse_system_def(self.system_data.file_path)
            self._refresh_system_table()
            self._refresh_system_edit_panel()
            self._refresh_bank_table()
        elif result.status == "already_applied":
            messagebox.showinfo(t.t("app_title"), t.t("res_all_already", 1))
        else:
            messagebox.showerror(t.t("error"), result.message)

    def _cancel_system_edit(self) -> None:
        """Restaura los valores originales del slot actual."""
        if not self.system_data:
            return
        self._refresh_system_edit_panel()

    def _on_system_tree_click(self, event) -> None:
        """Toggle checkbox en la columna #1 del system_tree."""
        col = self.system_tree.identify_column(event.x)
        if col != "#1":
            return
        iid = self.system_tree.identify_row(event.y)
        if not iid or iid not in getattr(self, "_file_slots", set()):
            return
        t = I18n.instance()
        new_state = not self._system_check_state.get(iid, False)
        self._system_check_state[iid] = new_state
        vals = list(self.system_tree.item(iid, "values"))
        if vals:
            vals[0] = t.t("col_checked") if new_state else t.t("col_unchecked")
            self.system_tree.item(iid, values=vals)
        self._update_system_apply_btn()

    def _on_sys_no_music_change(self) -> None:
        """Activa/desactiva el combo banco, volumen y loop segun el radiobutton."""
        no_music = self.var_sys_no_music.get()
        state_bank = "disabled" if no_music else "readonly"
        state_all = "disabled" if no_music else "normal"
        try:
            self._sys_combo_bank.configure(state=state_bank)
            self.chk_sys_volume.configure(state=state_all)
            self.scale_sys_volume.configure(state=state_all)
            self.btn_sys_vol_minus.configure(state=state_all)
            self.btn_sys_vol_plus.configure(state=state_all)
            self.chk_sys_loop.configure(state=state_all)
        except Exception:
            pass
        self._update_system_apply_btn()

    def _update_system_apply_btn(self) -> None:
        """Habilita/deshabilita el boton Aplicar segun banco y checkboxes."""
        no_music = self.var_sys_no_music.get()
        has_bank = no_music or bool(self.var_sys_audio_bank_id.get().strip())
        file_slots = getattr(self, "_file_slots", set())
        has_check = any(iid in file_slots and chk
                        for iid, chk in self._system_check_state.items())
        state = "normal" if has_bank and has_check else "disabled"
        try:
            self.btn_sys_apply.configure(state=state)
        except (tk.TclError, AttributeError):
            pass

    def _apply_system_selected(self) -> None:
        """Aplica banco + volumen a los slots checkeados (o todos si ninguno)."""
        from system_replacer import SystemApplyConfig, apply_to_system_def
        from system_def import MUSIC_SLOTS, parse_system_def
        from backup import ensure_backup
        from config import BACKUP_ROOT
        t = I18n.instance()
        if not self.system_data or not self.system_data.file_path:
            messagebox.showwarning(t.t("warning"), t.t("system_no_file"))
            return
        # Slots destino (solo los que existen en el fichero)
        file_slots = getattr(self, "_file_slots", set())
        sel = [iid for iid, chk in self._system_check_state.items() if chk and iid in file_slots]
        if not sel:
            sel = [s for s in self.system_tree.selection() if s in file_slots]
        if not sel:
            sel = [s for s in MUSIC_SLOTS if s in file_slots]
        # Banco / Sin musica
        no_music = self.var_sys_no_music.get()
        t = I18n.instance()
        slots_str = "\n".join(f"  \u2022 {s}" for s in sel)
        if no_music:
            confirm_text = t.t("system_apply_confirm_no_music", slots_str)
        else:
            bid = self.var_sys_audio_bank_id.get().strip()
            entry = self.bank.get(bid) if bid else None
            if not entry:
                messagebox.showwarning(t.t("warning"), t.t("bank_id_missing", bid))
                return
            confirm_text = t.t("system_apply_confirm_bank", entry.path, slots_str)
        if not messagebox.askyesno(t.t("app_title"), confirm_text):
            return
        # Construir changes
        changes = {}
        for slot_name in sel:
            if no_music:
                sc = {"bgm": "", "volume": "", "loop": "", "loopstart": "", "loopend": ""}
            else:
                sc = {"bgm": entry.path}
                if self.var_sys_change_volume.get():
                    sc["volume"] = str(self.var_sys_volume.get())
                sc["loop"] = str(self.var_sys_loop.get())
                ls = entry.loopstart.strip()
                le = entry.loopend.strip()
                if ls:
                    sc["loopstart"] = ls
                if le:
                    sc["loopend"] = "-1" if le == "-1" else le
            changes[slot_name] = sc
        cfg = SystemApplyConfig(changes=changes)
        result = apply_to_system_def(
            self.system_data.file_path, cfg,
            do_backup=True, backup_root=BACKUP_ROOT, mugen_root=self.mugen_root,
        )
        if result.status == "applied":
            messagebox.showinfo(t.t("app_title"), result.message)
        elif result.status == "already_applied":
            messagebox.showinfo(t.t("app_title"), t.t("res_all_already", len(sel)))
        else:
            messagebox.showerror(t.t("error"), result.message)
        # Recargar
        self.system_data = parse_system_def(self.system_data.file_path)
        self._refresh_system_table()
        self._rebuild_snd_params()
        self._refresh_bank_table()
    # ====================================================================
    # Bank tab
    # ====================================================================
    def _build_bank_tab(self, parent: ttk.Frame) -> None:
        t = I18n.instance()
        table_frame = ttk.LabelFrame(parent)
        self._i18n(table_frame, "bank_title")
        table_frame.pack(fill="both", expand=True, padx=5, pady=5)
        self._i18n_widgets_bank_frame = table_frame

        cols = ("id", "path", "group", "format", "meta", "date", "loopstart", "loopend", "inc", "ok",
                "tag_title", "tag_artist", "tag_album", "tag_genre", "tag_year", "tag_track",
                "tag_comment", "tag_extras")
        self.bank_tree = ttk.Treeview(
            table_frame, columns=cols, show="headings", selectmode="extended"
        )
        self._bank_sort_key: str | None = None
        self._bank_sort_rev = False
        bank_headings = [
            ("id",    "col_id",     140, "w"),
            ("path",  "col_path",   290, "w"),
            ("group", "col_group",   60, "center"),
            ("format","col_format",  70, "center"),
            ("meta",  "col_meta",    85, "center"),
            ("date",  "col_date",   130, "w"),
            ("loopstart", "col_loopstart", 90, "center"),
            ("loopend",   "col_loopend",   90, "center"),
            ("inc",   "col_included", 80, "center"),
            ("ok",    "col_ok",      65, "center"),
            # Metadatos: mismas etiquetas que el editor (sin los dos puntos)
            ("tag_title",   "meta_field_title",   200, "w"),
            ("tag_artist",  "meta_field_artist",  150, "w"),
            ("tag_album",   "meta_field_album",   150, "w"),
            ("tag_genre",   "meta_field_genre",   100, "w"),
            ("tag_year",    "meta_field_year",     60, "center"),
            ("tag_track",   "meta_field_track",    60, "center"),
            ("tag_comment", "meta_field_comment", 220, "w"),
            ("tag_extras",  "meta_extras",        220, "w"),
        ]
        for col, key, width, anchor in bank_headings:
            self.bank_tree.heading(col, text=t.t(key).rstrip(":"),
                                   command=lambda c=col: self._sort_bank_tree(c))
            # Sin stretch: si no caben, se desplazan en vez de encogerse
            self.bank_tree.column(col, width=width, anchor=anchor, stretch=False)
        self._bank_headings = bank_headings

        sb = ttk.Scrollbar(table_frame, orient="vertical", command=self.bank_tree.yview)
        sb_x = ttk.Scrollbar(table_frame, orient="horizontal", command=self.bank_tree.xview)
        self.bank_tree.configure(yscrollcommand=sb.set, xscrollcommand=sb_x.set)
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        self.bank_tree.grid(row=0, column=0, sticky="nsew")
        sb.grid(row=0, column=1, sticky="ns")
        sb_x.grid(row=1, column=0, sticky="ew")
        self.bank_tree.bind("<<TreeviewSelect>>", lambda e: (
            self._update_bank_buttons(), self._update_bank_status()))
        self.bank_tree.bind("<Button-3>", self._bank_context_menu)
        self.bank_tree.bind("<Button-2>", self._bank_context_menu)
        self.bank_tree.bind("<Motion>", self._on_bank_motion)
        self.bank_tree.bind("<Leave>", lambda e: self._hide_tooltip())
        self.bank_tree.bind("<Button>", lambda e: self._hide_tooltip())

        # Botones principales
        btns = ttk.Frame(parent)
        btns.pack(fill="x", padx=5, pady=5)

        btn_add = ttk.Button(btns, text=t.t("bank_add"), command=self._bank_add)
        btn_add.pack(side="left", padx=4)
        self._i18n(btn_add, "bank_add")

        self.btn_edit = ttk.Button(btns, text=t.t("bank_edit"), command=self._bank_edit)
        self.btn_edit.pack(side="left", padx=4)
        self._i18n(self.btn_edit, "bank_edit")

        btn_del = ttk.Button(btns, text=t.t("bank_delete"), command=self._bank_delete)
        btn_del.pack(side="left", padx=4)
        self._i18n(btn_del, "bank_delete")

        self.btn_group = ttk.Button(btns, text=t.t("bank_group_assign"),
                                    command=self._bank_show_group_menu)
        self.btn_group.pack(side="left", padx=4)
        self._i18n(self.btn_group, "bank_group_assign")

        self.btn_meta = ttk.Button(btns, text=t.t("bank_meta"),
                                   command=self._bank_edit_meta)
        self.btn_meta.pack(side="left", padx=4)
        self._i18n(self.btn_meta, "bank_meta")

        self.btn_waveform = ttk.Button(btns, text=t.t("bank_waveform_editor"),
                                        command=self._open_loop_editor)
        self.btn_waveform.pack(side="left", padx=4)
        self._i18n(self.btn_waveform, "bank_waveform_editor")

        self.lbl_bank_search = ttk.Label(btns, text=t.t("bank_search"))
        self.lbl_bank_search.pack(side="left", padx=(16, 2))
        self._i18n(self.lbl_bank_search, "bank_search")
        self.var_bank_filter = tk.StringVar(value="")
        self.var_bank_filter.trace_add("write", lambda *_: self._on_bank_filter_change())
        self.entry_bank_search = ttk.Entry(btns, textvariable=self.var_bank_filter, width=20)
        self.entry_bank_search.pack(side="left", padx=2)
        self.entry_bank_search.bind("<Escape>", lambda e: self.var_bank_filter.set(""))

        self.lbl_bank_show = ttk.Label(btns, text=t.t("bank_show_only"))
        self.lbl_bank_show.pack(side="left", padx=(16, 2))
        self._i18n(self.lbl_bank_show, "bank_show_only")
        self.var_bank_show = tk.StringVar(value="all")
        self.var_bank_show.trace_add(
            "write", lambda *_: self._refresh_bank_table()
        )
        self._bank_show_radios = []
        for _val, _key in (("all", "bank_show_all"), ("stage", "bank_show_stage"),
                           ("system", "bank_show_system"), ("others", "bank_show_others")):
            _rb = ttk.Radiobutton(btns, text=t.t(_key),
                                  variable=self.var_bank_show, value=_val)
            _rb.pack(side="left", padx=1)
            self._i18n(_rb, _key)
            self._bank_show_radios.append(_rb)

        btn_reload = ttk.Button(btns, text=t.t("bank_reload"), command=self._bank_reload)
        btn_reload.pack(side="right", padx=4)
        self._i18n(btn_reload, "bank_reload")

        btn_save = ttk.Button(btns, text=t.t("bank_save"), command=self._bank_save)
        btn_save.pack(side="right", padx=4)
        self._i18n(btn_save, "bank_save")

        # Status bar
        self._bank_status_var = tk.StringVar(value="")
        ttk.Label(parent, textvariable=self._bank_status_var,
                  foreground="gray").pack(anchor="w", padx=5, pady=(0, 5))

    def _sort_bank_tree(self, col_id: str, toggle: bool = True) -> None:
        """Ordena el Treeview del banco por la columna indicada.
        toggle=True invierte la direccion si se hace clic en la misma columna."""
        if self._bank_sort_key == col_id:
            if toggle:
                self._bank_sort_rev = not self._bank_sort_rev
        else:
            self._bank_sort_key = col_id
            self._bank_sort_rev = False
        items = [(self.bank_tree.set(kid, col_id), kid) for kid in self.bank_tree.get_children("")]
        # Columna fecha: ordenar por timestamp real
        if col_id == "date":
            def sort_key(t):
                v = t[0].strip()
                if not v:
                    return (1, "")
                return (0, v)
            items.sort(key=sort_key, reverse=self._bank_sort_rev)
        # Columnas numericas
        elif col_id in ("loopstart", "loopend", "tag_year", "tag_track"):
            def sort_key(t):
                v = t[0].strip()
                try:
                    return (0, int(v))
                except ValueError:
                    return (1, v.lower())
            items.sort(key=sort_key, reverse=self._bank_sort_rev)
        else:
            items.sort(key=lambda t: t[0].lower(), reverse=self._bank_sort_rev)
        for idx, (_, kid) in enumerate(items):
            self.bank_tree.move(kid, "", idx)

    def _refresh_bank_table(self) -> None:
        if self._defer_refresh("bank"):
            return
        t = I18n.instance()
        # Preservar seleccion
        old_sel = set(self.bank_tree.selection())
        # Recopilar rutas de audio usadas por stages (+ que .def usa cada una)
        stage_paths: set[str] = set()
        audio_users: dict[str, list[str]] = {}
        if self.mugen_root:
            for s in getattr(self, "_all_stages", []):
                bgm = s.music.bgmusic
                if bgm:
                    resolved = self._resolve_bgm(bgm)
                    if resolved:
                        key = _norm_audio_key(resolved)
                        stage_paths.add(key)
                        audio_users.setdefault(key, []).append(self._rel_to_mugen(s.def_path))
        # Mapa de la musica del system.def elegido: slots por fichero
        sys_users: dict[str, list[str]] = {}
        sys_def_rel = ""
        sys_data = getattr(self, "system_data", None)
        if sys_data is not None and getattr(sys_data, "file_path", None):
            try:
                sys_def_rel = self._rel_to_mugen(Path(sys_data.file_path))
            except (OSError, ValueError):
                sys_def_rel = Path(sys_data.file_path).name
            for slot_name, slot in (getattr(sys_data, "slots", None) or {}).items():
                sbgm = getattr(slot, "bgm", "") or ""
                if not sbgm.strip():
                    continue
                sresolved = self._resolve_bgm(sbgm)
                if sresolved:
                    sys_users.setdefault(_norm_audio_key(sresolved), []).append(slot_name)
        self._bank_audio_users = audio_users
        self._bank_sys_users = sys_users
        self._bank_sys_def = sys_def_rel
        self._bank_row_info = {}
        bank_flt = ""
        if getattr(self, "var_bank_filter", None) is not None:
            bank_flt = self.var_bank_filter.get().lower().strip()
        show_mode = "all"
        if getattr(self, "var_bank_show", None) is not None:
            try:
                show_mode = self.var_bank_show.get()
            except tk.TclError:
                show_mode = "all"
        if show_mode not in ("all", "stage", "system", "others"):
            show_mode = "all"
        for item in self.bank_tree.get_children():
            self.bank_tree.delete(item)
        self.bank_tree.tag_configure("missing", foreground="gray")
        self.bank_tree.tag_configure("stage_ref", foreground="blue")
        self.bank_tree.tag_configure("unused_audio", foreground="#8A2BE2")
        self.bank_tree.tag_configure("system_ref", foreground="green")
        used_count = 0
        for sid in self.bank.list_ids():
            e = self.bank.get(sid)
            resolved = self._resolve_bgm(e.path)
            available = resolved is not None
            mark = t.t("bank_ok") if available else t.t("bank_missing")
            rkey = _norm_audio_key(resolved) if available else ""
            used = available and rkey in stage_paths
            in_sys = available and rkey in sys_users
            if used:
                used_count += 1
            if bank_flt:
                name = Path(e.path).name.lower()
                if (bank_flt not in sid.lower() and bank_flt not in name
                        and bank_flt not in e.path.lower()):
                    continue
            if show_mode == "stage" and not used:
                continue
            elif show_mode == "system" and not in_sys:
                continue
            elif show_mode == "others" and (used or in_sys):
                continue
            inc_text = t.t("included_yes") if used else t.t("included_no")
            if available:
                mtime = resolved.stat().st_mtime
                date_str = datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")
            else:
                date_str = ""
            ext = Path(e.path).suffix.lstrip(".").upper()
            meta: dict[str, str] = {}
            if available:
                _has, meta = read_summary(resolved)
                if _has is True:
                    meta_text = t.t("included_yes")
                elif _has is False:
                    meta_text = t.t("included_no")
                else:
                    meta_text = "-"
            else:
                meta_text = "-"
            tags = []
            if not available:
                tags.append("missing")
                self._bank_row_info[sid] = (e.path, [], [])
            else:
                rel = self._rel_to_mugen(resolved)
                sdefs = self._bank_audio_users.get(rkey, [])
                sslots = self._bank_sys_users.get(rkey, [])
                if in_sys:
                    tags.append("system_ref")
                elif used:
                    tags.append("stage_ref")
                else:
                    tags.append("unused_audio")
                self._bank_row_info[sid] = (rel, sdefs, sslots)
            g = e.group
            iid = self.bank_tree.insert(
                "", "end", iid=sid,
                values=(e.id, e.path, g, ext, meta_text, date_str, e.loopstart, e.loopend, inc_text, mark,
                        *(meta.get(k, "") for k in (*META_FIELDS, "extras"))),
                tags=tuple(tags),
            )
        # Refrescar headings y re-aplicar sort si habia
        for col, key, _w, _a in self._bank_headings:
            self.bank_tree.heading(col, text=t.t(key).rstrip(":"),
                                   command=lambda c=col: self._sort_bank_tree(c))
        if self._bank_sort_key:
            self._sort_bank_tree(self._bank_sort_key, toggle=False)
        # Re-seleccionar items que aun existan
        for sid in old_sel:
            if self.bank_tree.exists(sid):
                self.bank_tree.selection_add(sid)
        self._bank_used_count = used_count
        self._update_bank_status()
        self._update_bank_buttons()
        self._refresh_group_combo()

    def _on_bank_motion(self, event) -> None:
        """Tooltip en violetas (no usados) y verdes (musica del sistema):
        ruta relativa + quien lo usa."""
        iid = self.bank_tree.identify_row(event.y)
        if not iid:
            self._hide_tooltip()
            return
        tags = self.bank_tree.item(iid, "tags")
        is_sys = "system_ref" in tags
        is_unused = "unused_audio" in tags
        if not is_sys and not is_unused:
            self._hide_tooltip()
            return
        info = getattr(self, "_bank_row_info", {}).get(iid)
        if not info:
            self._hide_tooltip()
            return
        rel_path, defs, sslots = info
        t = I18n.instance()
        lines = [rel_path]
        if is_sys:
            lines.append(t.t(
                "bank_tooltip_system",
                getattr(self, "_bank_sys_def", ""),
                ", ".join(sslots),
            ))
            if defs:
                lines.append(t.t("bank_tooltip_used_by", ", ".join(defs)))
        elif defs:
            lines.append(t.t("bank_tooltip_used_by", ", ".join(defs)))
        else:
            lines.append(t.t("bank_tooltip_unused"))
        text = "\n".join(lines)
        bg, fg = ("#D6F0D6", "#1a3d1a") if is_sys else ("#E6D6FA", "#222")
        if self._tooltip is None:
            self._tooltip = tk.Toplevel(self.root)
            self._tooltip.wm_overrideredirect(True)
            self._tooltip.wm_geometry("+0+0")
            lbl = ttk.Label(
                self._tooltip, text=text, background=bg,
                foreground=fg, relief="solid", borderwidth=1,
                padding=(6, 3),
            )
            lbl.pack()
        else:
            for child in self._tooltip.winfo_children():
                if isinstance(child, ttk.Label):
                    child.configure(text=text, background=bg, foreground=fg)
        self._tooltip.wm_geometry(f"+{event.x_root + 15}+{event.y_root + 10}")

    def _auto_scan_bank(self) -> None:
        """Al abrir la pestaña del banco: rastrea la raiz MUGEN y añade
        directo los audios que aun no esten en la lista. Una vez por raiz."""
        t = I18n.instance()
        if not self.mugen_root or not self.mugen_root.is_dir():
            return
        if self._bank_scanned_root == str(self.mugen_root):
            self._refresh_bank_table()
            return
        self._show_loading(t.t("loading_bank"))
        self.root.update_idletasks()
        try:
            exts = {".mp3", ".ogg", ".wav"}
            existing: set[str] = set()
            for e in self.bank.entries.values():
                r = self._resolve_audio_path(e.path)
                if r is not None:
                    try:
                        existing.add(str(r.resolve()))
                    except OSError:
                        existing.add(e.path)
                else:
                    existing.add(e.path)
            found: list[Path] = []
            try:
                iterator = self.mugen_root.rglob("*")
                for p in iterator:
                    try:
                        if p.suffix.lower() not in exts or not p.is_file():
                            continue
                        rp = str(p.resolve())
                    except OSError:
                        continue
                    if rp not in existing:
                        existing.add(rp)
                        found.append(p)
            except OSError:
                pass
            added = 0
            sound_dir = None
            try:
                sound_dir = (self.mugen_root / "sound").resolve()
            except OSError:
                sound_dir = None
            for p in found:
                try:
                    if sound_dir is not None:
                        rel = p.resolve().relative_to(sound_dir)
                        path = f"sound/{rel.as_posix()}"
                    else:
                        path = str(p)
                except (ValueError, OSError):
                    path = str(p)
                self.bank.add(SoundEntry(id=suggest_id(path), path=path))
                added += 1
            self._bank_scanned_root = str(self.mugen_root)
            self._refresh_bank_table()
            self._refresh_bank_combo()
            if added:
                self._bank_auto_save()
                self._set_status(t.t("bank_scanned_added", added))
        finally:
            self._hide_loading()

    def _on_bank_filter_change(self, *_a) -> None:
        # Preservar foco del buscador a traves del rebuild del tree
        had_focus = False
        try:
            had_focus = self.root.focus_get() == getattr(self, "entry_bank_search", None)
        except (tk.TclError, AttributeError):
            had_focus = False
        self._refresh_bank_table()
        if had_focus:
            try:
                self.entry_bank_search.focus_set()
            except tk.TclError:
                pass

    def _update_bank_status(self) -> None:
        """Actualiza la barra de estado del banco."""
        t = I18n.instance()
        total = self.bank.count()
        used = getattr(self, '_bank_used_count', 0)
        unused = total - used
        sel = len(self.bank_tree.selection())
        groups = set()
        for sid in self.bank.list_ids():
            g = self.bank.get(sid).group
            if g:
                groups.add(g.upper())
        parts = [t.t("bank_count_total", total),
                 t.t("bank_count_used", used),
                 t.t("bank_count_unused", unused),
                 t.t("bank_count_groups", len(groups))]
        if sel > 0:
            parts.append(t.t("bank_count_sel", sel))
        self._bank_status_var.set(" | ".join(parts))

    def _update_bank_buttons(self) -> None:
        """Habilita/deshabilita botones segun la seleccion."""
        sel_count = len(self.bank_tree.selection())
        state_1 = "normal" if sel_count == 1 else "disabled"
        state_n = "normal" if sel_count >= 1 else "disabled"
        try:
            self.btn_edit.configure(state=state_1)
            self.btn_group.configure(state=state_n)
            self.btn_meta.configure(state=state_n)
            self.btn_waveform.configure(state=state_1)
        except tk.TclError:
            pass

    def _bank_build_group_menu(self) -> tk.Menu:
        """Construye el submenu de asignacion de grupos (A-Z + None)."""
        t = I18n.instance()
        menu = tk.Menu(self.root, tearoff=0)
        sub = tk.Menu(menu, tearoff=0)
        groups = [""] + [chr(ord("A") + i) for i in range(26)]
        for g in groups:
            label = t.t("bank_group_none") if not g else g
            sub.add_command(
                label=label,
                command=lambda grp=g: self._bank_set_group(grp),
            )
        menu.add_cascade(label=t.t("bank_group_assign"), menu=sub)
        return menu

    def _bank_context_menu(self, event) -> None:
        """Menu contextual en el Treeview del banco (click derecho)."""
        row_id = self.bank_tree.identify_row(event.y)
        if row_id and row_id not in self.bank_tree.selection():
            self.bank_tree.selection_set(row_id)
        sel = self.bank_tree.selection()
        n = len(sel)
        t = I18n.instance()
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label=t.t("bank_edit"), command=self._bank_edit,
                         state="normal" if n == 1 else "disabled")
        menu.add_command(label=t.t("bank_waveform_editor"), command=self._open_loop_editor,
                         state="normal" if n == 1 else "disabled")
        menu.add_command(label=t.t("bank_edit_meta"), command=self._bank_edit_meta,
                         state="normal" if n >= 1 else "disabled")
        menu.add_separator()
        sub = tk.Menu(menu, tearoff=0)
        for g in [""] + [chr(ord("A") + i) for i in range(26)]:
            label = t.t("bank_group_none") if not g else g
            sub.add_command(label=label, command=lambda grp=g: self._bank_set_group(grp))
        menu.add_cascade(label=t.t("bank_group_assign"), menu=sub)
        menu.add_separator()
        menu.add_command(label=t.t("bank_delete"), command=self._bank_delete,
                         state="normal" if n >= 1 else "disabled")
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _bank_show_group_menu(self) -> None:
        """Muestra el menu de grupos desde el boton."""
        x = self.btn_group.winfo_rootx()
        y = self.btn_group.winfo_rooty() + self.btn_group.winfo_height()
        menu = self._bank_build_group_menu()
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def _bank_set_group(self, group: str) -> None:
        """Asigna un grupo a todas las entradas seleccionadas del banco."""
        for sid in self.bank_tree.selection():
            entry = self.bank.get(sid)
            if entry:
                entry.group = group
        self._refresh_bank_table()
        self._bank_auto_save()

    def _bank_auto_save(self) -> None:
        """Guarda el banco al root actual (no muestra mensaje)."""
        try:
            p = bank_path(self.mugen_root)
            p.parent.mkdir(parents=True, exist_ok=True)
            self.bank.save(p)
        except OSError:
            pass

    def _bank_add(self) -> None:
        """Aade uno o varios ficheros de audio al banco.
        Detecta y notifica duplicados por ruta."""
        t = I18n.instance()
        initial = ""
        if self.mugen_root and (self.mugen_root / "sound").is_dir():
            initial = str(self.mugen_root / "sound")
        files = filedialog.askopenfilenames(
            title=t.t("bank_add"),
            initialdir=initial,
            filetypes=[("Audio", "*.mp3 *.ogg *.wav"), (I18n.instance().t("files_all"), "*.*")],
        )
        if not files:
            return

        # Convertir rutas y detectar duplicados
        resolved: list[tuple[Path, str]] = []
        existing_paths: set[str] = set(e.path for e in self.bank.entries.values())
        dups: list[str] = []
        for f in files:
            p = Path(f)
            if self.mugen_root:
                try:
                    rel = p.resolve().relative_to((self.mugen_root / "sound").resolve())
                    path = f"sound/{rel.as_posix()}"
                except (ValueError, OSError):
                    path = str(p)
            else:
                path = str(p)
            if path in existing_paths:
                dups.append(path)
            else:
                resolved.append((p, path))

        if dups:
            dlg = ConfirmDuplicatesDialog(
                self.root, t.t("bank_dup_title"),
                t.t("bank_dup_msg"), dups,
            )
            if not dlg.result:
                return

        added: list[SoundEntry] = []
        for p, path in resolved:
            entry = SoundEntry(id=suggest_id(path), path=path)
            self.bank.add(entry)
            added.append(entry)
        self._refresh_bank_table()
        self._refresh_bank_combo()
        if len(added) == 1:
            self._set_status(t.t("bank_added", added[0].id, added[0].path))
        elif added:
            self._set_status(t.t("bank_added_many", len(added)))
        self._bank_auto_save()

    def _bank_edit(self) -> None:
        t = I18n.instance()
        sel = self.bank_tree.selection()
        if not sel:
            messagebox.showwarning(t.t("warning"), t.t("bank_select_to_edit"))
            return
        if len(sel) > 1:
            return
        sid = sel[0]
        entry = self.bank.get(sid)
        if entry is None:
            return
        old_id = entry.id
        del self.bank.entries[old_id]
        dlg = SoundDialog(self.root, self.bank, entry=entry, mugen_root=self.mugen_root)
        dlg._editing_id = old_id
        dlg._title_editing = True
        dlg._update_title()
        self.root.wait_window(dlg)
        if dlg.result is None:
            self.bank.entries[old_id] = entry
        else:
            self._set_status(t.t("bank_updated", dlg.result.id))
            self._refresh_bank_table()
            self._refresh_bank_combo()
            self._bank_auto_save()

    def _bank_edit_meta(self) -> None:
        """Edita los metadatos estandar del fichero (mp3/ogg) para uno o
        varios seleccionados. No toca loops/grupo del banco."""
        from audio_tags import (
            META_FIELDS,
            is_supported,
            read_extra_tags,
            read_tags,
            write_extra_tags,
            write_tags,
        )

        t = I18n.instance()
        sel = list(self.bank_tree.selection())
        if not sel:
            messagebox.showwarning(t.t("warning"), t.t("bank_select_to_edit"), parent=self.root)
            return
        items: list[tuple[str, Path | None, dict[str, str], list[tuple[str, str]], str | None]] = []
        for sid in sel:
            entry = self.bank.get(sid)
            if entry is None:
                continue
            resolved = self._resolve_audio_path(entry.path)
            if resolved is None:
                items.append((sid, None, {k: "" for k in META_FIELDS}, [], "meta_missing"))
                continue
            if not is_supported(resolved):
                items.append((sid, resolved, {k: "" for k in META_FIELDS}, [], "meta_unsupported"))
                continue
            tags, err = read_tags(resolved)
            extras, extra_err = read_extra_tags(resolved)
            show_err = err if err is not None else extra_err
            items.append((sid, resolved, tags, extras, show_err))
        if not items:
            return
        dlg = MetadataDialog(self.root, items)
        self.root.wait_window(dlg)
        if dlg.result is None:
            return
        new_tags, new_extras, targets = dlg.result
        targets = set(targets)
        ok = 0
        missing = 0
        errors = 0
        for sid, resolved, _tags, _extras, _err in items:
            if sid not in targets:
                continue
            if resolved is None or not resolved.is_file() or not is_supported(resolved):
                missing += 1
                continue
            err = write_tags(resolved, new_tags)
            if err is not None:
                errors += 1
                continue
            err = write_extra_tags(resolved, new_extras)
            if err is None:
                ok += 1
            else:
                errors += 1
        self._refresh_bank_table()
        self._set_status(t.t("meta_applied", ok, missing, errors))

    def _bank_delete(self) -> None:
        t = I18n.instance()
        sel = self.bank_tree.selection()
        if not sel:
            messagebox.showwarning(t.t("warning"), t.t("bank_select_to_delete"))
            return
        if len(sel) == 1:
            sid = sel[0]
            if not messagebox.askyesno(t.t("app_title"), t.t("bank_confirm_delete", sid)):
                return
            self.bank.remove(sid)
            self._set_status(t.t("bank_deleted", sid))
        else:
            ids_str = "\n".join(f"  - {s}" for s in sel)
            if not messagebox.askyesno(t.t("app_title"),
                                        t.t("bank_deleted_multi", len(sel), ids_str)):
                return
            for sid in sel:
                self.bank.remove(sid)
            self._set_status(t.t("bank_deleted_multi_status", len(sel)))
        self._refresh_bank_table()
        self._refresh_bank_combo()
        self._bank_auto_save()

    def _open_loop_editor(self) -> None:
        """Abre el editor visual de loop para la entrada seleccionada del banco."""
        sel = self.bank_tree.selection()
        if len(sel) != 1:
            return
        sid = sel[0]
        entry = self.bank.get(sid)
        if entry is None:
            return
        from loop_editor import LoopEditor
        dlg = LoopEditor(
            parent=self.root,
            bank_entry=entry,
            bank=self.bank,
            bank_save_callback=self._bank_auto_save,
            mugen_root=self.mugen_root,
        )
        self.root.wait_window(dlg)
        self._refresh_bank_table()

    def _bank_reload(self) -> None:
        t = I18n.instance()
        self.bank.load(bank_path(self.mugen_root))
        self._refresh_bank_table()
        self._refresh_bank_combo()
        self._set_status(t.t("bank_reloaded", self.bank.count()))

    def _bank_save(self) -> None:
        t = I18n.instance()
        self.bank.save(bank_path(self.mugen_root))
        self._set_status(t.t("bank_saved", self.bank.count()))

    def _resolve_bgm(self, bgm: str) -> Path | None:
        """Resuelve un bgm (de stage o del system.def) probando mas bases:
        absoluta, mugen_root/, mugen_root/sound/, data/, carpeta del
        system.def actual y stages_dir/. Insensible a mayusculas en
        Windows via la clave normalizada. Devuelve None si no existe."""
        if not bgm or not bgm.strip():
            return None
        p = Path(bgm.strip())
        try:
            if p.is_file():
                return p
        except OSError:
            return None
        if self.mugen_root:
            bases: list[Path] = [
                self.mugen_root,
                self.mugen_root / "sound",
                self.mugen_root / "data",
            ]
            try:
                if (self.system_data is not None
                        and getattr(self.system_data, "file_path", None)):
                    parent = Path(self.system_data.file_path).parent
                    if parent.is_dir():
                        bases.append(parent)
            except (OSError, AttributeError):
                pass
            if self.stages_dir:
                bases.append(self.stages_dir)
            for base in bases:
                try:
                    cand = base / p
                    if cand.is_file():
                        return cand
                except OSError:
                    continue
        return None

    def _resolve_audio_path(self, path_str: str) -> Path | None:
        """Resuelve la ruta del audio probando: absoluta, relativa a mugen_root, o
        subiendo niveles. Devuelve None si no existe."""
        p = Path(path_str)
        if p.is_file():
            return p
        if self.mugen_root:
            # Relativa a mugen_root
            cand = self.mugen_root / path_str
            if cand.is_file():
                return cand
            # Subir ../ desde stages hacia mugen_root
            if self.stages_dir:
                try:
                    cand2 = (self.stages_dir / path_str).resolve()
                    if cand2.is_file():
                        return cand2
                except (OSError, ValueError):
                    pass
        return None

    # ====================================================================
    # Mugen-Hook tab
    # ====================================================================
    def _build_mugen_hook_tab(self, parent: ttk.Frame) -> None:
        """Pestana para editar mugenhook.ini (Settings + Strings)."""
        t = I18n.instance()
        parent.columnconfigure(0, weight=1)
        parent.columnconfigure(1, weight=3)
        parent.columnconfigure(2, weight=1)
        parent.rowconfigure(1, weight=1)

        # --- Top: path y deteccion ---
        top = ttk.LabelFrame(parent, text="M.U.G.E.N root")
        top.grid(row=0, column=1, sticky="ew", padx=5, pady=5)
        top.columnconfigure(0, weight=1)

        self.var_hook_path = tk.StringVar(value="")
        ttk.Entry(top, textvariable=self.var_hook_path,
                  state="readonly").grid(row=0, column=0, sticky="ew", padx=5, pady=5)
        btn_detect = ttk.Button(top, text=t.t("auto"),
                                command=self._auto_detect_mugenhook)
        btn_detect.grid(row=0, column=1, padx=5, pady=5)
        self._i18n(btn_detect, "auto")

        self.lbl_hook_status = ttk.Label(top, text="", foreground="gray")
        self.lbl_hook_status.grid(row=1, column=0, columnspan=2, sticky="w", padx=5, pady=(0, 5))

        # --- Cuerpo: dos columnas ---
        main = ttk.Frame(parent)
        main.grid(row=1, column=1, sticky="nsew", padx=5, pady=5)
        main.columnconfigure(0, weight=1)
        main.columnconfigure(1, weight=1)
        main.rowconfigure(0, weight=1)

        # ---- Columna izquierda: mugenhook.ini ----
        left_frame = ttk.LabelFrame(main, text="mugenhook.ini")
        left_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 3))
        left_frame.columnconfigure(0, weight=1)
        left_frame.rowconfigure(0, weight=1)

        left_canvas = tk.Canvas(left_frame, borderwidth=0, highlightthickness=0)
        left_canvas.grid(row=0, column=0, sticky="nsew")
        sb_left = ttk.Scrollbar(left_frame, orient="vertical", command=left_canvas.yview)
        sb_left.grid(row=0, column=1, sticky="ns")
        left_canvas.configure(yscrollcommand=sb_left.set)

        self._hook_inner = ttk.Frame(left_canvas)
        _lid = left_canvas.create_window((0, 0), window=self._hook_inner, anchor="nw")
        self._hook_inner.columnconfigure(1, weight=1)
        left_canvas.bind("<Configure>",
                         lambda e: left_canvas.itemconfig(_lid, width=left_canvas.winfo_width()))
        self._hook_inner.bind("<Configure>",
                               lambda e: left_canvas.configure(
                                   scrollregion=left_canvas.bbox("all")))
        self._hook_save_vars: dict[str, tk.StringVar] = {}

        # ---- Columna derecha: soundAnn.dat (Treeview + formulario) ----
        right_frame = ttk.LabelFrame(main, text="cfg/soundAnn.dat")
        right_frame.grid(row=0, column=1, sticky="nsew", padx=(3, 0))
        right_frame.columnconfigure(1, weight=1)
        right_frame.columnconfigure(2, weight=0)
        right_frame.rowconfigure(1, weight=1)

        lbl_ann_desc = ttk.Label(right_frame, font=("", 7), foreground="gray")
        lbl_ann_desc.grid(row=0, column=0, columnspan=3, sticky="w", padx=5, pady=(2, 0))
        self._i18n(lbl_ann_desc, "ann_desc")

        self._ann_mode = 0
        self._ann_sort_key = None  # columna por la que ordenar
        self._ann_sort_rev = False
        ann_cols = ("name", "id1", "id2", "group", "idx", "p2grp", "p2idx")
        self.ann_tree = ttk.Treeview(
            right_frame, columns=ann_cols, show="headings",
            selectmode="browse",
        )
        self._setup_ann_tree_columns(0)
        self.ann_tree.grid(row=1, column=0, columnspan=2, sticky="nsew")
        sb_right = ttk.Scrollbar(right_frame, orient="vertical",
                                 command=self.ann_tree.yview)
        self.ann_tree.configure(yscrollcommand=sb_right.set)
        sb_right.grid(row=1, column=2, sticky="ns")
        self.ann_tree.bind("<<TreeviewSelect>>", self._on_ann_tree_select)

        # Botones del formulario
        btn_frame = ttk.Frame(right_frame)
        btn_frame.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(2, 4))
        for key, cmd in (("add", self._add_ann_entry), ("edit", self._edit_ann_entry),
                         ("delete", self._delete_ann_entry)):
            btn_ann = ttk.Button(btn_frame, command=cmd)
            self._i18n(btn_ann, key)
            btn_ann.pack(side="left", padx=2)

        # --- Botones inferiores generales ---
        btns = ttk.Frame(parent)
        btns.grid(row=2, column=1, sticky="ew", padx=5, pady=(0, 5))
        btns.columnconfigure(0, weight=1)
        btns.columnconfigure(1, weight=1)

        left_side = ttk.Frame(btns)
        left_side.grid(row=0, column=0, sticky="w")
        btn_edit_left = tk.Button(left_side, text=t.t("edit_mugenhook"),
                                  command=self._edit_mugenhook,
                                  foreground="red")
        self._i18n(btn_edit_left, "edit_mugenhook")
        btn_edit_left.pack(side="left", padx=2)

        right_side = ttk.Frame(btns)
        right_side.grid(row=0, column=1, sticky="e")
        btn_edit_ann = tk.Button(right_side, command=self._edit_soundann, foreground="red")
        self._i18n(btn_edit_ann, "edit_soundann")
        btn_edit_ann.pack(side="left", padx=2)
        btn_save = ttk.Button(right_side, command=self._save_mugen_hook_all)
        self._i18n(btn_save, "save")
        btn_save.pack(side="right", padx=4)

    def _auto_detect_mugenhook(self) -> None:
        """Busca mugenhook.ini y soundAnn.dat y refresca la UI."""
        t = I18n.instance()
        if not self.mugen_root:
            self.var_hook_path.set("")
            self.lbl_hook_status.configure(text=t.t("select_mugen_first"), foreground="orange")
            return
        # mugenhook.ini
        p = find_mugenhook(self.mugen_root)
        if p:
            self.var_hook_path.set(str(p))
            self._hook_data = parse_mugenhook(p)
            self._rebuild_hook_entries()
        else:
            self.var_hook_path.set("")
            self._hook_data = {}
            self._rebuild_hook_entries()
        # soundAnn.dat (depende de iCursorTableOperationType)
        ann_mode = 0
        for key, val, _ in self._hook_data.get("Settings", []):
            if key == "iCursorTableOperationType":
                try:
                    ann_mode = int(val)
                except ValueError:
                    pass
                break
        ap = find_sound_ann(self.mugen_root)
        if ap:
            self._ann_data = parse_sound_ann(ap, mode=ann_mode)
            self._setup_ann_tree_columns(ann_mode)
            self._rebuild_ann_entries()
        else:
            self._ann_data = []
            self._setup_ann_tree_columns(0)
            self._rebuild_ann_entries()
        # Status
        parts = []
        if p:
            n = sum(len(v) for v in self._hook_data.values())
            parts.append(f"mugenhook: {n} params")
        else:
            parts.append(t.t("file_status_missing", "mugenhook"))
        if ap:
            n2 = len(self._ann_data)
            parts.append(f"soundAnn: {n2} chars")
        else:
            parts.append(t.t("file_status_missing", "soundAnn"))
        fg = "green" if p or ap else "orange"
        self.lbl_hook_status.configure(text=" | ".join(parts), foreground=fg)

    # ---------- ayudantes para reconstruir entries ----------

    def _rebuild_hook_entries(self) -> None:
        """Reconstruye los widgets de edicion de mugenhook.ini."""
        for w in self._hook_inner.winfo_children():
            w.destroy()
        self._hook_save_vars.clear()
        data: dict[str, list[tuple[str, str, str]]] = getattr(self, "_hook_data", {})
        if not data:
            ttk.Label(self._hook_inner, text=I18n.instance().t("no_data")).grid(
                row=0, column=0, padx=5, pady=5)
            return
        self._build_entries_from_data(self._hook_inner, data, self._hook_save_vars)

    def _setup_ann_tree_columns(self, mode: int) -> None:
        """Configura las columnas del Treeview de soundAnn.dat segun el modo."""
        self._ann_mode = mode
        if mode == 1:
            cols = [
                ("name", I18n.instance().t("char_col_character"), 120, "w"),
                ("id1",  "CharID",        50, "center"),
                ("id2",  "",               0, "center"),  # oculta
                ("group","Group",         50, "center"),
                ("idx",  "Index",         50, "center"),
                ("p2grp","P2 Group",      60, "center"),
                ("p2idx","P2 Index",      60, "center"),
            ]
            self.ann_tree.configure(displaycolumns=("name", "id1", "group", "idx", "p2grp", "p2idx"))
        else:
            cols = [
                ("name", I18n.instance().t("char_col_character"), 120, "w"),
                ("id1",  "Row",           40, "center"),
                ("id2",  "Col",           40, "center"),
                ("group","Group",         50, "center"),
                ("idx",  "Index",         50, "center"),
                ("p2grp","P2 Group",      60, "center"),
                ("p2idx","P2 Index",      60, "center"),
            ]
            self.ann_tree.configure(displaycolumns=("name", "id1", "id2", "group", "idx", "p2grp", "p2idx"))
        for col, label, width, anchor in cols:
            self.ann_tree.heading(col, text=label,
                                  command=lambda c=col: self._sort_ann_tree(c))
            self.ann_tree.column(col, width=width, anchor=anchor)

    def _sort_ann_tree(self, col_id: str) -> None:
        """Ordena _ann_data por la columna indicada y reconstruye el Treeview."""
        data: list[SoundAnnEntry] = getattr(self, "_ann_data", [])
        if not data:
            return
        if self._ann_sort_key == col_id:
            self._ann_sort_rev = not self._ann_sort_rev
        else:
            self._ann_sort_key = col_id
            self._ann_sort_rev = False
        # Mapear columna al campo correspondiente
        def key_fn(e: SoundAnnEntry):
            if col_id == "name":
                return e.name.lower()
            elif col_id == "id1":
                return e.row
            elif col_id == "id2":
                return e.col
            elif col_id == "group":
                return e.group
            elif col_id == "idx":
                return e.index
            elif col_id == "p2grp":
                return e.p2_group
            elif col_id == "p2idx":
                return e.p2_index
            return 0
        data.sort(key=key_fn, reverse=self._ann_sort_rev)
        self._rebuild_ann_entries()

    def _sort_var_tree(self, col_id: str) -> None:
        """Ordena el Treeview de variations por la columna indicada."""
        if self._cm_var_sort_key == col_id:
            self._cm_var_sort_rev = not self._cm_var_sort_rev
        else:
            self._cm_var_sort_key = col_id
            self._cm_var_sort_rev = False
        numeric_cols = ("row", "col", "count")
        items = []
        for kid in self._cm_var_tree.get_children(""):
            val = self._cm_var_tree.set(kid, col_id)
            if col_id in numeric_cols:
                try:
                    val = int(val)
                except ValueError:
                    val = 0
            else:
                val = val.lower()
            items.append((val, kid))
        items.sort(key=lambda t: t[0], reverse=self._cm_var_sort_rev)
        for idx, (_, kid) in enumerate(items):
            self._cm_var_tree.move(kid, "", idx)

    def _rebuild_ann_entries(self) -> None:
        """Reconstruye el Treeview de soundAnn.dat."""
        for item in self.ann_tree.get_children():
            self.ann_tree.delete(item)
        data: list[SoundAnnEntry] = getattr(self, "_ann_data", [])
        if not data:
            return
        if self._ann_mode == 1:
            for i, e in enumerate(data):
                self.ann_tree.insert(
                    "", "end", iid=str(i),
                    values=(e.name, e.row, "", e.group, e.index, e.p2_group, e.p2_index),
                )
        else:
            for i, e in enumerate(data):
                self.ann_tree.insert(
                    "", "end", iid=str(i),
                    values=(e.name, e.row, e.col, e.group, e.index, e.p2_group, e.p2_index),
                )

    # ---------- soundAnn.dat form handlers ----------

    def _on_ann_tree_select(self, event=None) -> None:
        pass

    def _add_ann_entry(self) -> None:
        """Muestra un dialogo para agregar una nueva entrada a soundAnn.dat."""
        t = I18n.instance()
        dlg = tk.Toplevel(self.root)
        dlg.title(I18n.instance().t("entry_add_title"))
        dlg.transient(self.root)
        dlg.resizable(False, False)

        if self._ann_mode == 1:
            fields = [
                ("CharID:", "0"),
                ("Group:", "1000"),
                ("Index:", "0"),
                ("P2 Group:", "1000"),
                ("P2 Index:", "1"),
                ("Name:", ""),
            ]
        else:
            fields = [
                ("Row:", "0"),
                ("Col:", "0"),
                ("Group:", "1000"),
                ("Index:", "0"),
                ("P2 Group:", "1000"),
                ("P2 Index:", "1"),
                ("Name:", ""),
            ]
        fvars = {}
        body = ttk.Frame(dlg, padding=10)
        body.pack()
        for i, (lbl, default) in enumerate(fields):
            ttk.Label(body, text=lbl).grid(row=i, column=0, sticky="w", padx=(0, 5), pady=2)
            v = tk.StringVar(value=default)
            fvars[lbl] = v
            ttk.Entry(body, textvariable=v, width=25).grid(row=i, column=1, pady=2)

        result = {"ok": False}
        def _ok() -> None:
            result["ok"] = True
            dlg.destroy()
        def _cancel() -> None:
            dlg.destroy()

        btns = ttk.Frame(body)
        btns.grid(row=len(fields), column=0, columnspan=2, pady=(10, 0))
        ttk.Button(btns, text=t.t("ok"), command=_ok).pack(side="right", padx=(5, 0))
        ttk.Button(btns, text=t.t("cancel"), command=_cancel).pack(side="right")

        dlg.bind("<Return>", lambda e: _ok())
        dlg.bind("<Escape>", lambda e: _cancel())
        dlg.update_idletasks()
        pw, ph = self.root.winfo_width(), self.root.winfo_height()
        px, py = self.root.winfo_rootx(), self.root.winfo_rooty()
        dw, dh = dlg.winfo_width(), dlg.winfo_height()
        dlg.geometry(f"+{px + (pw - dw)//2}+{py + (ph - dh)//2}")
        dlg.grab_set()
        self.root.wait_window(dlg)

        if not result["ok"]:
            return
        try:
            if self._ann_mode == 1:
                row = int(fvars["CharID:"].get())
                col = 0
            else:
                row = int(fvars["Row:"].get())
                col = int(fvars["Col:"].get())
            grp = int(fvars["Group:"].get())
            idx = int(fvars["Index:"].get())
            p2g = int(fvars["P2 Group:"].get())
            p2i = int(fvars["P2 Index:"].get())
        except ValueError:
            messagebox.showwarning(t.t("warning"), t.t("invalid_numbers"))
            return
        data: list[SoundAnnEntry] = getattr(self, "_ann_data", [])
        data.append(SoundAnnEntry(
            row=row, col=col, group=grp, index=idx,
            p2_group=p2g, p2_index=p2i,
            name=fvars["Name:"].get(),
        ))
        self._write_soundann_file()
        self._rebuild_ann_entries()
        new_iid = str(len(data) - 1)
        self.ann_tree.selection_set(new_iid)
        self._on_ann_tree_select()

    def _edit_ann_entry(self) -> None:
        """Muestra un dialogo para editar la entrada seleccionada."""
        sel = self.ann_tree.selection()
        if not sel:
            return
        iid = int(sel[0])
        data: list[SoundAnnEntry] = getattr(self, "_ann_data", [])
        if iid < 0 or iid >= len(data):
            return
        e = data[iid]
        t = I18n.instance()
        dlg = tk.Toplevel(self.root)
        dlg.title(I18n.instance().t("entry_edit_title"))
        dlg.transient(self.root)
        dlg.resizable(False, False)

        if self._ann_mode == 1:
            fields = [
                ("CharID:", str(e.row)),
                ("Group:", str(e.group)),
                ("Index:", str(e.index)),
                ("P2 Group:", str(e.p2_group)),
                ("P2 Index:", str(e.p2_index)),
                ("Name:", e.name),
            ]
        else:
            fields = [
                ("Row:", str(e.row)),
                ("Col:", str(e.col)),
                ("Group:", str(e.group)),
                ("Index:", str(e.index)),
                ("P2 Group:", str(e.p2_group)),
                ("P2 Index:", str(e.p2_index)),
                ("Name:", e.name),
            ]
        fvars = {}
        body = ttk.Frame(dlg, padding=10)
        body.pack()
        for i, (lbl, default) in enumerate(fields):
            ttk.Label(body, text=lbl).grid(row=i, column=0, sticky="w", padx=(0, 5), pady=2)
            v = tk.StringVar(value=default)
            fvars[lbl] = v
            ttk.Entry(body, textvariable=v, width=25).grid(row=i, column=1, pady=2)

        result = {"ok": False}
        def _ok() -> None:
            result["ok"] = True
            dlg.destroy()
        def _cancel() -> None:
            dlg.destroy()

        btns = ttk.Frame(body)
        btns.grid(row=len(fields), column=0, columnspan=2, pady=(10, 0))
        ttk.Button(btns, text=t.t("ok"), command=_ok).pack(side="right", padx=(5, 0))
        ttk.Button(btns, text=t.t("cancel"), command=_cancel).pack(side="right")

        dlg.bind("<Return>", lambda e: _ok())
        dlg.bind("<Escape>", lambda e: _cancel())
        dlg.update_idletasks()
        pw, ph = self.root.winfo_width(), self.root.winfo_height()
        px, py = self.root.winfo_rootx(), self.root.winfo_rooty()
        dw, dh = dlg.winfo_width(), dlg.winfo_height()
        dlg.geometry(f"+{px + (pw - dw)//2}+{py + (ph - dh)//2}")
        dlg.grab_set()
        self.root.wait_window(dlg)

        if not result["ok"]:
            return
        try:
            if self._ann_mode == 1:
                row = int(fvars["CharID:"].get())
                col = 0
            else:
                row = int(fvars["Row:"].get())
                col = int(fvars["Col:"].get())
            grp = int(fvars["Group:"].get())
            idx = int(fvars["Index:"].get())
            p2g = int(fvars["P2 Group:"].get())
            p2i = int(fvars["P2 Index:"].get())
        except ValueError:
            messagebox.showwarning(t.t("warning"), t.t("invalid_numbers"))
            return
        data[iid] = SoundAnnEntry(
            row=row, col=col, group=grp, index=idx,
            p2_group=p2g, p2_index=p2i,
            name=fvars["Name:"].get(),
        )
        self._write_soundann_file()
        self._rebuild_ann_entries()
        self.ann_tree.selection_set(str(iid))
        self._on_ann_tree_select()

    def _delete_ann_entry(self) -> None:
        """Elimina la entrada seleccionada con confirmacion."""
        sel = self.ann_tree.selection()
        if not sel:
            return
        iid = int(sel[0])
        data: list[SoundAnnEntry] = getattr(self, "_ann_data", [])
        if iid < 0 or iid >= len(data):
            return
        name = data[iid].name or f"Row {data[iid].row}"
        if not messagebox.askyesno(
            I18n.instance().t("confirm"), I18n.instance().t("entry_delete_confirm", name),
        ):
            return
        data.pop(iid)
        self._write_soundann_file()
        self._rebuild_ann_entries()

    def _write_soundann_file(self) -> None:
        """Escribe los datos de soundAnn.dat de vuelta al archivo."""
        if not self.mugen_root:
            return
        ap = find_sound_ann(self.mugen_root)
        if not ap:
            return
        data: list[SoundAnnEntry] = getattr(self, "_ann_data", [])
        mode = self._ann_mode
        lines: list[str] = []
        # Preservar comentarios iniciales re-leyendo el archivo
        try:
            raw = ap.read_bytes()
        except OSError as e:
            self._show_write_error(ap, e)
            return
        original, encoding, line_ending = decode_with_encoding(raw)
        for line in safe_write.split_lines(original):
            stripped = line.strip()
            if not stripped or stripped.startswith(";"):
                lines.append(line)
                continue
            # Si es una linea de datos, reemplazar
            if mode == 1:
                m = re.match(r"^\s*(\d+\s+\d+\s+\d+\s+\d+\s+\d+)", line)
            else:
                m = re.match(r"^\s*(\d+\s+\d+\s+\d+\s+\d+\s+\d+\s+\d+)", line)
            if not m:
                lines.append(line)
        # Agregar las entradas actuales al final
        if lines and not lines[-1].strip():
            lines.pop()  # ultima linea vacia
        for e in data:
            name_part = f" ;{e.name}" if e.name else ""
            if mode == 1:
                lines.append(
                    f"{e.row} {e.group} {e.index} {e.p2_group} {e.p2_index}{name_part}"
                )
            else:
                lines.append(
                    f"{e.row} {e.col} {e.group} {e.index} {e.p2_group} {e.p2_index}{name_part}"
                )
        if self._backup_or_warn(ap):
            safe_write.save_lines(ap, lines, original, encoding, line_ending, expected=raw)
        # Recargar en memoria
        self._ann_data = parse_sound_ann(ap, mode=mode)

    def _build_entries_from_data(
        self, parent_frame: ttk.Frame,
        data: dict[str, list[tuple[str, str, str]]],
        save_vars: dict[str, tk.StringVar],
    ) -> None:
        """Construye los widgets de edicion para un diccionario de datos."""
        row = 0
        for section in sorted(data.keys()):
            ttk.Label(parent_frame, text="[" + section + "]",
                      font=("", 9, "bold")).grid(
                row=row, column=0, columnspan=3, sticky="w", padx=5, pady=(8, 2)
            )
            row += 1
            for key, value, desc in data[section]:
                if desc:
                    ttk.Label(parent_frame, text=desc,
                              font=("", 7), foreground="gray",
                              wraplength=400).grid(
                        row=row, column=0, columnspan=3, sticky="w",
                        padx=(15, 5), pady=(2, 0)
                    )
                    row += 1
                # Red highlight for operation type keys
                fg = "red" if key.lower() in ("icursortableoperationtype", "ianimatedportraitsoperationtype") else "black"
                ttk.Label(parent_frame, text=key + ":",
                          font=("", 8, "bold" if fg == "red" else "normal"),
                          foreground=fg).grid(
                    row=row, column=0, sticky="w", padx=(15, 2), pady=1
                )
                var = tk.StringVar(value=value)
                uid = f"{section}|{key}"
                save_vars[uid] = var
                if key.startswith("b") and value.strip().lower() in ("true", "false"):
                    ttk.Combobox(
                        parent_frame, textvariable=var,
                        values=("true", "false"), state="readonly",
                        width=8,
                    ).grid(
                        row=row, column=1, columnspan=2, sticky="w",
                        padx=(0, 5), pady=1
                    )
                else:
                    ttk.Entry(parent_frame, textvariable=var,
                              width=5).grid(
                        row=row, column=1, columnspan=2, sticky="ew",
                        padx=(0, 5), pady=1
                    )
                row += 1

    def _has_unsaved_hook_changes(self) -> bool:
        """True si hay cambios sin guardar en mugenhook.ini o soundAnn.dat."""
        # mugenhook.ini: comparar vars contra archivo
        path_str = self.var_hook_path.get()
        if path_str and self._hook_save_vars:
            try:
                current, _enc, _le = read_text_with_encoding(Path(path_str))
            except OSError:
                pass
            else:
                # Parsear valores actuales del archivo
                file_vals: dict[str, str] = {}
                cur_sec = ""
                for line in current.splitlines():
                    s = line.strip()
                    if s.startswith("["):
                        cur_sec = s.strip("[]").strip()
                    elif s.startswith(";") or not s:
                        continue
                    elif "=" in s and cur_sec:
                        k = s.split("=", 1)[0].strip()
                        v = s.split("=", 1)[1].split(";")[0].strip()
                        file_vals[f"{cur_sec}|{k}"] = v
                # Comparar
                for uid, var in self._hook_save_vars.items():
                    if var.get() != file_vals.get(uid, ""):
                        return True
        # soundAnn.dat: comparar _ann_data contra archivo
        if self.mugen_root:
            ap = find_sound_ann(self.mugen_root)
            if ap and hasattr(self, "_ann_data"):
                try:
                    on_disk = parse_sound_ann(ap, mode=self._ann_mode)
                except Exception:
                    pass
                else:
                    mem = getattr(self, "_ann_data", [])
                    if len(mem) != len(on_disk):
                        return True
                    for a, b in zip(mem, on_disk):
                        if (a.row, a.col, a.group, a.index,
                            a.p2_group, a.p2_index, a.name) != \
                           (b.row, b.col, b.group, b.index,
                            b.p2_group, b.p2_index, b.name):
                            return True
        return False

    def _save_mugen_hook_all(self, silent: bool = False) -> None:
        """Guarda cambios en mugenhook.ini.
        silent=True omite los mensajes de dialogo (usado al cerrar)."""
        t = I18n.instance()
        path_str = self.var_hook_path.get()
        if not path_str or not self._hook_save_vars:
            if not silent:
                messagebox.showinfo(t.t("info"), t.t("no_changes"))
            return
        if not self._save_ini_file(path_str, self._hook_save_vars):
            if not silent:
                messagebox.showinfo(t.t("info"), t.t("no_changes"))
            return
        if not silent:
            messagebox.showinfo(t.t("app_title"), t.t("hook_saved"))
        self._auto_detect_mugenhook()

    def _save_ini_file(self, file_path: str, save_vars: dict[str, tk.StringVar]) -> bool:
        """Guarda un archivo INI aplicando los valores en save_vars.
        Devuelve True si se modifico algo."""
        path = Path(file_path)
        try:
            raw_bytes = path.read_bytes()
        except OSError:
            return False
        text, encoding, line_ending = decode_with_encoding(raw_bytes)
        # Backup antes de modificar
        if self.mugen_root and not self._backup_or_warn(path):
            return False
        current_section = ""
        lines = safe_write.split_lines(text)
        updated = []
        modified = False
        for raw in lines:
            stripped = raw.strip()
            if stripped.startswith("["):
                current_section = stripped.strip("[]").strip()
                updated.append(raw)
                continue
            if not stripped or stripped.startswith(";"):
                updated.append(raw)
                continue
            line_no_comment = raw.split(";")[0] if ";" in raw else raw
            if "=" not in line_no_comment or not current_section:
                updated.append(raw)
                continue
            key = line_no_comment.split("=", 1)[0].strip()
            uid = f"{current_section}|{key}"
            if uid in save_vars:
                new_val = save_vars[uid].get()
                idx_assign = raw.find("=")
                if idx_assign >= 0:
                    before = raw[: idx_assign + 1]
                    idx_comment = raw.find(";", idx_assign + 1)
                    suffix = raw[idx_comment:] if idx_comment >= 0 else ""
                    new_line = before + " " + new_val + suffix
                    if new_line != raw:
                        modified = True
                    updated.append(new_line)
                    continue
            updated.append(raw)
        if not modified:
            return False
        return safe_write.save_lines(path, updated, text, encoding, line_ending, expected=raw_bytes)

    def _edit_mugenhook(self) -> None:
        """Abre mugenhook.ini con el programa predeterminado."""
        path_str = self.var_hook_path.get()
        if not path_str:
            return
        try:
            os.startfile(path_str)
        except OSError as e:
            messagebox.showerror(I18n.instance().t("error"), str(e))

    def _edit_soundann(self) -> None:
        """Abre soundAnn.dat con el programa predeterminado."""
        if not self.mugen_root:
            return
        p = find_sound_ann(self.mugen_root)
        if not p:
            return
        try:
            os.startfile(str(p))
        except OSError as e:
            messagebox.showerror(I18n.instance().t("error"), str(e))

    # ====================================================================
    # Stage Manager tab
    # ====================================================================
    def _build_stage_manager_tab(self, parent: ttk.Frame) -> None:
        """Pestana para gestionar select.def (Characters + ExtraStages)."""
        t = I18n.instance()
        parent.columnconfigure(0, weight=1)
        parent.columnconfigure(1, weight=3)
        parent.columnconfigure(2, weight=1)
        parent.rowconfigure(1, weight=1)

        # Top: path + Auto
        top = ttk.LabelFrame(parent, text="select.def")
        top.grid(row=0, column=1, sticky="ew", padx=5, pady=5)
        top.columnconfigure(0, weight=1)

        self.var_sm_path = tk.StringVar(value="")
        ttk.Entry(top, textvariable=self.var_sm_path,
                  state="readonly").grid(row=0, column=0, sticky="ew", padx=5, pady=5)
        btn_auto = ttk.Button(top, text=t.t("auto"),
                              command=lambda: self._auto_detect_stage_manager(force=True))
        btn_auto.grid(row=0, column=1, padx=5, pady=5)
        self._i18n(btn_auto, "auto")

        btn_edit_sm = tk.Button(top, text=t.t("edit_select_def"),
                                foreground="red",
                                command=self._sm_edit_select_def)
        btn_edit_sm.grid(row=0, column=2, padx=5, pady=5)
        self._i18n(btn_edit_sm, "edit_select_def")

        self.lbl_sm_status = ttk.Label(top, text="", foreground="gray")
        self.lbl_sm_status.grid(row=1, column=0, columnspan=3, sticky="w", padx=5, pady=(0, 5))

        # Main body: 2 columns
        body = ttk.Frame(parent)
        body.grid(row=1, column=1, sticky="nsew", padx=5, pady=5)
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        # ---- Left: Characters ----
        left_frame = ttk.LabelFrame(body, text=t.t("stage_manager_chars"))
        left_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 3))
        left_frame.columnconfigure(0, weight=1)
        left_frame.rowconfigure(0, weight=1)

        self._sm_char_canvas = tk.Canvas(left_frame, borderwidth=0, highlightthickness=0)
        self._sm_char_canvas.grid(row=0, column=0, sticky="nsew")
        sb_l = ttk.Scrollbar(left_frame, orient="vertical",
                             command=self._sm_char_canvas.yview)
        sb_l.grid(row=0, column=1, sticky="ns")
        self._sm_char_canvas.configure(yscrollcommand=sb_l.set)

        self._sm_char_inner = ttk.Frame(self._sm_char_canvas)
        _cid = self._sm_char_canvas.create_window(
            (0, 0), window=self._sm_char_inner, anchor="nw")
        self._sm_char_inner.columnconfigure(1, weight=1)
        self._sm_char_canvas.bind(
            "<Configure>",
            lambda e: self._sm_char_canvas.itemconfig(_cid, width=self._sm_char_canvas.winfo_width()))
        self._sm_char_inner.bind(
            "<Configure>",
            lambda e: self._sm_char_canvas.configure(scrollregion=self._sm_char_canvas.bbox("all")))

        # ---- Right: ExtraStages ----
        right_frame = ttk.LabelFrame(body, text=t.t("stage_manager_extras"))
        right_frame.grid(row=0, column=1, sticky="nsew", padx=(3, 0))
        right_frame.columnconfigure(0, weight=1)
        right_frame.rowconfigure(0, weight=1)

        extra_cols = ("check", "path", "localcoord")
        self._sm_extra_tree = ttk.Treeview(
            right_frame, columns=extra_cols, show="headings",
            selectmode="extended")
        for col, label, width in [
            ("check", t.t("stage_available"), 60,),
            ("path",  t.t("stage_col_path"), 220,),
            ("localcoord", t.t("col_localcoord"), 90,),
        ]:
            self._sm_extra_tree.heading(col, text=label)
            self._sm_extra_tree.column(col, width=width, anchor="center" if col != "path" else "w")
        self._sm_extra_tree.grid(row=0, column=0, sticky="nsew")
        sb_r = ttk.Scrollbar(right_frame, orient="vertical",
                             command=self._sm_extra_tree.yview)
        self._sm_extra_tree.configure(yscrollcommand=sb_r.set)
        sb_r.grid(row=0, column=1, sticky="ns")

        # Bind click on extra tree checkbox column + right-click menu
        self._sm_extra_tree.bind("<Button-1>", self._sm_on_extra_click)
        self._sm_extra_tree.bind("<Button-3>", self._sm_on_extra_right_click)
        self._sm_extra_tree.bind("<Button-2>", self._sm_on_extra_right_click)
        self._sm_extra_tree.bind("<<TreeviewSelect>>",
                                 lambda e: self._sm_update_extra_buttons())
        self._sm_extra_tree.bind("<Motion>", self._on_sm_extra_motion)
        self._sm_extra_tree.bind("<Leave>", lambda e: self._hide_tooltip())

        # Buttons below extras
        extra_btns = ttk.Frame(right_frame)
        extra_btns.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        btn_add = ttk.Button(extra_btns, text=t.t("stage_add"),
                             command=self._sm_add_extra)
        btn_add.pack(side="left", padx=2)
        self._i18n(btn_add, "stage_add")
        self.btn_rm = ttk.Button(extra_btns, text=t.t("stage_remove"),
                                 command=self._sm_delete_extra)
        self.btn_rm.pack(side="left", padx=2)
        self._i18n(self.btn_rm, "stage_remove")
        self.btn_rm_spacio = ttk.Button(extra_btns, text=t.t("sm_extra_rm_spacio"),
                                        command=self._sm_remove_spacio,
                                        state="disabled")
        self.btn_rm_spacio.pack(side="right", padx=2)
        self._i18n(self.btn_rm_spacio, "sm_extra_rm_spacio")
        btn_spacio = ttk.Button(extra_btns, text=t.t("sm_extra_spacio"),
                                command=self._sm_add_spacio)
        btn_spacio.pack(side="right", padx=2)
        self._i18n(btn_spacio, "sm_extra_spacio")

        # Inicializar datos
        self._sm_data_char: list = []
        self._sm_data_extra: list = []

    def _auto_detect_stage_manager(self, force: bool = False) -> None:
        """Busca select.def y carga los datos en la pestana Stage Manager.
        force=True (boton Auto) vuelve a buscar aunque ya haya una ruta."""
        from scanner_select import parse_select_def_detailed
        t = I18n.instance()
        if not self.mugen_root:
            self.var_sm_path.set("")
            self.lbl_sm_status.configure(text=t.t("select_mugen_first"), foreground="orange")
            return
        
        # Avoid reusing old paths from other projects if present
        current = "" if force else self.var_sm_path.get()
        if not force and not current and hasattr(self, "var_select_path"):
            vsp = self.var_select_path.get()
            if vsp and Path(vsp).is_file():
                try:
                    Path(vsp).resolve().relative_to(self.mugen_root.resolve())
                    current = vsp
                    self.var_sm_path.set(current)
                except (ValueError, OSError):
                    pass

        if current:
            try:
                # If current path is not relative to mugen_root, clear it
                Path(current).resolve().relative_to(self.mugen_root.resolve())
                if Path(current).is_file():
                    chosen = Path(current)
                    self._sm_data_char, self._sm_data_extra = parse_select_def_detailed(chosen)
                    self._sm_rebuild_chars()
                    self._sm_rebuild_extras()
                    self._apply_filter()
                    n_enabled = sum(1 for e in self._sm_data_extra if not e.commented)
                    n_disabled = sum(1 for e in self._sm_data_extra if e.commented)
                    self.lbl_sm_status.configure(
                        text=f"{t.t('stage_status_loaded', len(self._sm_data_char), len(self._sm_data_extra))}  |  {n_enabled} {t.t('stage_enabled')}, {n_disabled} {t.t('stage_disabled')}",
                        foreground="green",
                    )
                    return
            except (ValueError, OSError):
                self.var_sm_path.set("")
                
        chosen = self._choose_select_def(force)
        if chosen is None:
            self.var_sm_path.set("")
            self._sm_data_char = []
            self._sm_data_extra = []
            self._sm_rebuild_chars()
            self._sm_rebuild_extras()
            self.lbl_sm_status.configure(text=t.t("stage_status_no_file"), foreground="orange")
            return
        if force:  # la lista de stages usa el mismo select.def
            self.select_data = parse_select_def(chosen)
            self.var_select_path.set(str(chosen))
            self._refresh_select_status_label()

        self.var_sm_path.set(str(chosen))
        self._sm_data_char, self._sm_data_extra = parse_select_def_detailed(chosen)
        self._sm_rebuild_chars()
        self._sm_rebuild_extras()
        self._apply_filter()
        n_enabled = sum(1 for e in self._sm_data_extra if not e.commented)
        n_disabled = sum(1 for e in self._sm_data_extra if e.commented)
        self.lbl_sm_status.configure(
            text=f"{t.t('stage_status_loaded', len(self._sm_data_char), len(self._sm_data_extra))}  |  {n_enabled} {t.t('stage_enabled')}, {n_disabled} {t.t('stage_disabled')}",
            foreground="green",
        )

    def _sm_rebuild_chars(self) -> None:
        """Reconstruye las filas de personajes desde _sm_data_char."""
        for w in self._sm_char_inner.winfo_children():
            w.destroy()
        if not self._sm_data_char:
            ttk.Label(self._sm_char_inner, text=I18n.instance().t("no_data")).grid(
                row=0, column=0, padx=5, pady=5)
            return
        t = I18n.instance()
        for idx, entry in enumerate(self._sm_data_char):
            row_frame = ttk.Frame(self._sm_char_inner)
            row_frame.grid(row=idx, column=0, sticky="ew", pady=1)
            row_frame.columnconfigure(1, weight=1)

            # Character name
            prefix = "; " if entry.commented else ""
            ttk.Label(row_frame, text=prefix + entry.name,
                      font=("", 8, "bold" if not entry.commented else "normal"),
                      foreground="gray" if entry.commented else "black"
                      ).grid(row=0, column=0, sticky="w", padx=(5, 4), pady=2)

            # Stage path - color por localcoord: 400,254 verde, vacío/diferente naranja, missing fondo rojo
            stage_text = entry.stage if entry.stage else t.t("stage_no_stage")
            if not entry.stage:
                fg = "gray"
                bg = None
                tip = None
            else:
                # existe el def?
                exists = False
                if self.mugen_root is not None:
                    p_raw = Path(entry.stage.replace("\\", "/"))
                    cands: list[Path] = []
                    cands.append(self.mugen_root / p_raw)
                    if not entry.stage.lower().startswith("stages/"):
                        cands.append(self.mugen_root / "stages" / p_raw)
                        cands.append(self.mugen_root / "stages" / p_raw.name)
                    else:
                        cands.append(self.mugen_root / p_raw.name)
                    for cand in cands:
                        try:
                            if cand.is_file():
                                exists = True
                                break
                        except Exception:
                            continue
                else:
                    exists = Path(entry.stage).is_file()
                if not exists:
                    fg = "black"
                    bg = "red"
                    tip = I18n.instance().t("stage_path_missing")
                else:
                    lc = _get_localcoord_for_extra(entry.stage, self.mugen_root)
                    norm = _normalize_localcoord(lc) if lc else ""
                    default_norm = self._get_default_lc_norm()
                    default_disp = self._get_default_lc_display()
                    if norm == default_norm:
                        fg = "green"
                        bg = None
                        tip = t.t("sm_stage_path_tooltip")
                    else:
                        fg = "orange"
                        bg = None
                        lc_disp = lc if lc else I18n.instance().t("empty_value")
                        tip = I18n.instance().t("lc_warning", lc_disp, default_disp)
            if bg:
                lbl_stage = tk.Label(row_frame, text=stage_text, font=("", 8), fg=fg, bg=bg)
            else:
                lbl_stage = ttk.Label(row_frame, text=stage_text, font=("", 8), foreground=fg)
            lbl_stage.grid(row=0, column=1, sticky="w", padx=(0, 4), pady=2)
            if tip:
                # tooltip en X,Y del mouse para warning, normal usa show_widget_tooltip
                if fg == "orange" or bg == "red":
                    def _make_tip(w, txt):
                        def _enter(ev):
                            self._hide_tooltip()
                            self._tooltip = tk.Toplevel(self.root)
                            self._tooltip.wm_overrideredirect(True)
                            x = ev.x_root + 12
                            y = ev.y_root + 8
                            lbl2 = ttk.Label(self._tooltip, text=txt, background="#ffcc99", foreground="black", relief="solid", borderwidth=1, padding=(4,2), font=("",8))
                            lbl2.pack()
                            self._tooltip.update_idletasks()
                            sw = self.root.winfo_screenwidth()
                            sh = self.root.winfo_screenheight()
                            w2 = self._tooltip.winfo_reqwidth()
                            h2 = self._tooltip.winfo_reqheight()
                            if x + w2 > sw:
                                x = max(0, sw - w2 -5)
                            if y + h2 > sh:
                                y = max(0, ev.y_root - h2 -12)
                            self._tooltip.wm_geometry(f"+{x}+{y}")
                        def _leave(ev):
                            self._hide_tooltip()
                        w.bind("<Enter>", _enter, add="+")
                        w.bind("<Motion>", _enter, add="+")
                        w.bind("<Leave>", _leave, add="+")
                    _make_tip(lbl_stage, tip)
                else:
                    self._show_widget_tooltip(lbl_stage, tip)

            # Browse button
            ttk.Button(row_frame, text="...", width=3,
                       command=lambda e=entry: self._sm_browse_stage(e)
                       ).grid(row=0, column=2, padx=1, pady=2)

            # Remove button
            ttk.Button(row_frame, text=t.t("stage_remove"),
                       command=lambda e=entry: self._sm_remove_stage(e)
                       ).grid(row=0, column=3, padx=1, pady=2)

    def _sm_rebuild_extras(self) -> None:
        """Reconstruye el Treeview de escenarios extra desde _sm_data_extra.
        Columna 'localcoord' a la derecha de 'path' (referencia = default del juego):
        - default -> negro (normal)
        - vacío o diferente -> rojo texto con tooltip warning en X,Y
        - ruta no encontrada -> fondo rojo, texto negro (sea comentado o no)
        - comentado/spacer -> gris (si no es missing)."""
        for item in self._sm_extra_tree.get_children():
            self._sm_extra_tree.delete(item)
        self._sm_extra_tree.tag_configure("commented", foreground="gray")
        self._sm_extra_tree.tag_configure("non_original", foreground="orange")
        self._sm_extra_tree.tag_configure("normal", foreground="black")
        self._sm_extra_tree.tag_configure("mugen_green", foreground="green")
        self._sm_extra_tree.tag_configure("orange_text", foreground="orange")
        self._sm_extra_tree.tag_configure("missing_bg", background="red", foreground="black")
        if not self._sm_data_extra:
            return
        for i, entry in enumerate(self._sm_data_extra):
            check_text = "[X]" if not entry.commented else "[ ]"
            # Spacer "---" nunca muestra localcoord ni se marca como missing
            if entry.path.strip() == "---":
                lc_display = ""
                tags = ("commented",)
            else:
                # escaneo de ruta: existe el .def en disco?
                exists = False
                if self.mugen_root is not None:
                    p_raw = Path(entry.path.replace("\\", "/"))
                    cands: list[Path] = []
                    cands.append(self.mugen_root / p_raw)
                    if not entry.path.lower().startswith("stages/"):
                        cands.append(self.mugen_root / "stages" / p_raw)
                        cands.append(self.mugen_root / "stages" / p_raw.name)
                    else:
                        cands.append(self.mugen_root / p_raw.name)
                    for cand in cands:
                        try:
                            if cand.is_file():
                                exists = True
                                break
                        except Exception:
                            continue
                else:
                    exists = Path(entry.path).is_file()
                if not exists:
                    lc_raw = _get_localcoord_for_extra(entry.path, self.mugen_root)
                    lc_display = lc_raw if lc_raw else ""
                    tags = ("missing_bg",)
                else:
                    lc_raw = _get_localcoord_for_extra(entry.path, self.mugen_root)
                    lc_display = lc_raw if lc_raw else ""
                    if entry.commented:
                        tags = ("commented",)
                    else:
                        norm = _normalize_localcoord(lc_display) if lc_display else ""
                        if norm == self._get_default_lc_norm():
                            tags = ("normal",)
                        else:
                            tags = ("non_original",)
            self._sm_extra_tree.insert(
                "", "end", iid=str(i),
                values=(check_text, entry.path, lc_display),
                tags=tags,
            )

    def _on_sm_extra_motion(self, event) -> None:
        """Tooltip warning para localcoord vacío o != default del juego en X,Y del mouse."""
        iid = self._sm_extra_tree.identify_row(event.y)
        if not iid:
            self._hide_tooltip()
            return
        try:
            idx = int(iid)
            if idx < 0 or idx >= len(self._sm_data_extra):
                self._hide_tooltip()
                return
            entry = self._sm_data_extra[idx]
            if entry.path.strip() == "---":
                self._hide_tooltip()
                return
            exists = False
            if self.mugen_root is not None:
                p_raw = Path(entry.path.replace("\\", "/"))
                cands: list[Path] = []
                cands.append(self.mugen_root / p_raw)
                if not entry.path.lower().startswith("stages/"):
                    cands.append(self.mugen_root / "stages" / p_raw)
                    cands.append(self.mugen_root / "stages" / p_raw.name)
                else:
                    cands.append(self.mugen_root / p_raw.name)
                for cand in cands:
                    try:
                        if cand.is_file():
                            exists = True
                            break
                    except Exception:
                        continue
            else:
                exists = Path(entry.path).is_file()
            if not exists:
                tip = I18n.instance().t("stage_path_missing")
            else:
                lc = _get_localcoord_for_extra(entry.path, self.mugen_root)
                norm = _normalize_localcoord(lc) if lc else ""
                default_norm = self._get_default_lc_norm()
                default_disp = self._get_default_lc_display()
                if norm == default_norm:
                    self._hide_tooltip()
                    return
                lc_disp = lc if lc else I18n.instance().t("empty_value")
                tip = I18n.instance().t("lc_warning", lc_disp, default_disp)
            self._hide_tooltip()
            self._tooltip = tk.Toplevel(self.root)
            self._tooltip.wm_overrideredirect(True)
            x = event.x_root + 12
            y = event.y_root + 8
            lbl = ttk.Label(self._tooltip, text=tip, background="#ffcc99", foreground="black", relief="solid", borderwidth=1, padding=(4, 2), font=("", 8))
            lbl.pack()
            self._tooltip.update_idletasks()
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            w = self._tooltip.winfo_reqwidth()
            h = self._tooltip.winfo_reqheight()
            if x + w > sw:
                x = max(0, sw - w - 5)
            if y + h > sh:
                y = max(0, event.y_root - h - 12)
            self._tooltip.wm_geometry(f"+{x}+{y}")
        except Exception:
            self._hide_tooltip()

    def _sm_browse_stage(self, entry) -> None:
        """Abre dialogo para seleccionar un .def de stages/ y lo asigna."""
        initial = ""
        if self.mugen_root:
            stages_dir = self.mugen_root / "stages"
            if stages_dir.is_dir():
                initial = str(stages_dir)
        f = filedialog.askopenfilename(
            title=I18n.instance().t("select_stage_def"),
            initialdir=initial,
            filetypes=[("Stage .def", "*.def"), (I18n.instance().t("files_all"), "*.*")],
        )
        if not f:
            return
        # Convert to relative path
        p = Path(f)
        if self.mugen_root:
            try:
                rel = path_cache.relative_to(p, self.mugen_root)
                stage_path = rel.as_posix()
            except (ValueError, OSError):
                stage_path = str(p)
        else:
            stage_path = str(p)
        entry.stage = stage_path
        entry.includestages = True
        self._sm_save_and_rebuild()

    def _sm_remove_stage(self, entry) -> None:
        """Confirma y quita el escenario de un personaje."""
        t = I18n.instance()
        if not messagebox.askyesno(
            t.t("app_title"),
            t.t("stage_remove_confirm", entry.name),
        ):
            return
        entry.stage = ""
        entry.includestages = False
        self._sm_save_and_rebuild()

    def _sm_save_and_rebuild(self) -> None:
        """Guarda select.def y reconstruye la UI."""
        from scanner_select import write_select_def
        t = I18n.instance()
        path_str = self.var_sm_path.get()
        if path_str:
            p = Path(path_str)
            if self._backup_or_warn(p):
                write_select_def(p, self._sm_data_char, self._sm_data_extra)
        self._sm_rebuild_chars()
        self._sm_rebuild_extras()
        # Actualizar estado
        n_enabled = sum(1 for e in self._sm_data_extra if not e.commented)
        n_disabled = sum(1 for e in self._sm_data_extra if e.commented)
        self.lbl_sm_status.configure(
            text=f"{t.t('stage_status_loaded', len(self._sm_data_char), len(self._sm_data_extra))}  |  {n_enabled} {t.t('stage_enabled')}, {n_disabled} {t.t('stage_disabled')}",
            foreground="green",
        )

    def _sm_refresh_texts(self) -> None:
        """Actualiza textos traducibles de la pestana Stage Manager."""
        t = I18n.instance()
        # Buscar los LabelFrame de la pestana y actualizar sus textos
        for child in self.tab_stage_manager.winfo_children():
            if isinstance(child, ttk.LabelFrame):
                if child.grid_info().get("row") == 0:  # top frame
                    child.configure(text="select.def")
            elif isinstance(child, ttk.Frame):
                for sub in child.winfo_children():
                    if isinstance(sub, ttk.LabelFrame):
                        gi = sub.grid_info() if hasattr(sub, "grid_info") else {}
                        col = gi.get("column") if gi else -1
                        if col == 0:
                            sub.configure(text=t.t("stage_manager_chars"))
                        elif col == 1:
                            sub.configure(text=t.t("stage_manager_extras"))
        # Reconstruir filas para que los textos se actualicen
        self._sm_rebuild_chars()
        self._sm_rebuild_extras()
        # Actualizar linea de estado
        n_enabled = sum(1 for e in self._sm_data_extra if not e.commented)
        n_disabled = sum(1 for e in self._sm_data_extra if e.commented)
        self.lbl_sm_status.configure(
            text=f"{t.t('stage_status_loaded', len(self._sm_data_char), len(self._sm_data_extra))}  |  {n_enabled} {t.t('stage_enabled')}, {n_disabled} {t.t('stage_disabled')}",
        )
        # Actualizar headings del tree de extras
        self._sm_extra_tree.heading("check", text=t.t("stage_available"))
        self._sm_extra_tree.heading("path", text=t.t("stage_col_path"))
        self._sm_extra_tree.heading("localcoord", text=t.t("col_localcoord"))

    def _sm_on_extra_click(self, event) -> None:
        """Toggle checkbox en ExtraStages Treeview."""
        col = self._sm_extra_tree.identify_column(event.x)
        if col != "#1":  # checkbox column
            return
        iid = self._sm_extra_tree.identify_row(event.y)
        if not iid:
            return
        idx = int(iid)
        if idx < 0 or idx >= len(self._sm_data_extra):
            return
        entry = self._sm_data_extra[idx]
        if entry.path == "---" and entry.commented:
            return
        entry.commented = not entry.commented
        self._sm_save_and_rebuild()

    def _sm_open_extra_with_default(self, def_path: Path) -> None:
        """Abre un .def de ExtraStages con la app predeterminada del SO."""
        t = I18n.instance()
        try:
            os.startfile(str(def_path))
        except AttributeError:
            import subprocess
            try:
                subprocess.Popen(["xdg-open", str(def_path)])
            except FileNotFoundError:
                try:
                    subprocess.Popen(["open", str(def_path)])
                except FileNotFoundError:
                    messagebox.showerror(t.t("error"), t.t("ctx_no_editor", str(def_path)))
                    return
        except OSError as e:
            messagebox.showerror(t.t("error"), t.t("ctx_editor_error", str(def_path), str(e)))

    def _sm_resolve_extra_path(self, idx: int) -> Path | None:
        """Resuelve la ruta absoluta del .def de ExtraStages en idx, o None si no existe."""
        if idx < 0 or idx >= len(self._sm_data_extra):
            return None
        entry = self._sm_data_extra[idx]
        if not entry.path or entry.path.strip() == "---":
            return None
        if self.mugen_root is None:
            p = Path(entry.path)
            return p if p.is_file() else None
        p_raw = Path(entry.path.replace("\\", "/"))
        candidates: list[Path] = []
        candidates.append(self.mugen_root / p_raw)
        if not entry.path.lower().startswith("stages/"):
            candidates.append(self.mugen_root / "stages" / p_raw)
            candidates.append(self.mugen_root / "stages" / p_raw.name)
        else:
            candidates.append(self.mugen_root / p_raw.name)
        for cand in candidates:
            if cand.is_file():
                return cand
        return None

    def _sm_on_extra_right_click(self, event) -> None:
        """Menu contextual al hacer click derecho en ExtraStages."""
        t = I18n.instance()
        iid = self._sm_extra_tree.identify_row(event.y)
        idx = int(iid) if iid is not None and iid else -1
        menu = tk.Menu(self.root, tearoff=0)
        # Abrir con editor de texto (app predeterminada del SO)
        target = self._sm_resolve_extra_path(idx)
        if target is not None:
            menu.add_command(label=t.t("sm_extra_open_editor"),
                             command=lambda p=target: self._sm_open_extra_with_default(p))
        else:
            # Entrada deshabilitada si no hay fila valida o archivo no existe
            menu.add_command(label=t.t("sm_extra_open_editor"), state="disabled")
        menu.add_separator()
        menu.add_command(label=t.t("sm_extra_check_sel"),
                         command=lambda: self._sm_extra_apply(False))
        menu.add_command(label=t.t("sm_extra_uncheck_sel"),
                         command=lambda: self._sm_extra_apply(True))
        menu.add_separator()
        menu.add_command(label=t.t("sm_extra_uncheck_all"),
                         command=lambda: self._sm_extra_apply(True, all_items=True))
        menu.add_separator()
        menu.add_command(label=t.t("sm_extra_add_spacio"),
                         command=lambda i=idx: self._sm_add_spacio_after(i))
        menu.tk_popup(event.x_root, event.y_root)
        menu.grab_release()

    def _sm_extra_apply(self, commented: bool, all_items: bool = False) -> None:
        """Aplica estado commented a la seleccion o a todos."""
        if all_items:
            for entry in self._sm_data_extra:
                entry.commented = commented
        else:
            sel = self._sm_extra_tree.selection()
            for iid in sel:
                try:
                    idx = int(iid)
                    if 0 <= idx < len(self._sm_data_extra):
                        self._sm_data_extra[idx].commented = commented
                except ValueError:
                    pass
        self._sm_save_and_rebuild()

    def _sm_edit_select_def(self) -> None:
        """Abre select.def con el programa predeterminado."""
        path_str = self.var_sm_path.get()
        if not path_str:
            return
        try:
            os.startfile(path_str)
        except OSError as e:
            messagebox.showerror(I18n.instance().t("error"), str(e))

    def _sm_add_extra(self) -> None:
        """Abre dialogo para buscar .def en stages/ y agrega varios a ExtraStages."""
        initial = ""
        if self.mugen_root:
            stages_dir = self.mugen_root / "stages"
            if stages_dir.is_dir():
                initial = str(stages_dir)
        files = filedialog.askopenfilenames(
            title=I18n.instance().t("select_stage_def"),
            initialdir=initial,
            filetypes=[("Stage .def", "*.def"), (I18n.instance().t("files_all"), "*.*")],
        )
        if not files:
            return
        from scanner_select import ExtraEntry
        dupes: list[str] = []
        for f in files:
            p = Path(f)
            if self.mugen_root:
                try:
                    rel = path_cache.relative_to(p, self.mugen_root)
                    path = rel.as_posix()
                except (ValueError, OSError):
                    path = str(p)
            else:
                path = str(p)
            # Check for duplicates
            if any(ex.path.lower() == path.lower() for ex in self._sm_data_extra):
                dupes.append(path)
                continue
            self._sm_data_extra.append(ExtraEntry(
                path=path, order=0, commented=False, raw="", tail=""))
        if dupes:
            t = I18n.instance()
            messagebox.showwarning(
                t.t("app_title"),
                t.t("stage_dup_extra") + "\n" + "\n".join(f"  - {d}" for d in dupes),
            )
        if not dupes or len(files) > len(dupes):
            self._sm_save_and_rebuild()

    def _sm_delete_extra(self) -> None:
        """Elimina los escenarios seleccionados (salta spacios)."""
        t = I18n.instance()
        sel_iids = set(self._sm_extra_tree.selection())
        if not sel_iids:
            return
        indices = sorted({int(sid) for sid in sel_iids
                          if 0 <= int(sid) < len(self._sm_data_extra)
                          and not (self._sm_data_extra[int(sid)].path == "---"
                                   and self._sm_data_extra[int(sid)].commented)},
                         reverse=True)
        if not indices:
            return
        if not messagebox.askyesno(
            t.t("app_title"),
            t.t("stage_delete_confirm", f"{len(indices)} escenario(s)"),
        ):
            return
        for idx in indices:
            self._sm_data_extra.pop(idx)
        self._sm_save_and_rebuild()

    def _sm_add_spacio(self) -> None:
        """Agrega una linea de separacion '; ---' al final de [ExtraStages]."""
        from scanner_select import ExtraEntry
        self._sm_data_extra.append(ExtraEntry(
            path="---", order=0, commented=True, raw="", tail=""))
        self._sm_save_and_rebuild()

    def _sm_add_spacio_after(self, idx: int) -> None:
        """Inserta un spacer justo despues de la linea en la posicion idx."""
        from scanner_select import ExtraEntry
        pos = max(0, min(idx + 1, len(self._sm_data_extra)))
        self._sm_data_extra.insert(pos, ExtraEntry(
            path="---", order=0, commented=True, raw="", tail=""))
        self._sm_save_and_rebuild()

    def _sm_update_extra_buttons(self) -> None:
        """Habilita/deshabilita botones segun seleccion."""
        sel = self._sm_extra_tree.selection()
        has_spacio = any(
            0 <= int(sid) < len(self._sm_data_extra)
            and self._sm_data_extra[int(sid)].path == "---"
            and self._sm_data_extra[int(sid)].commented
            for sid in sel
        )
        has_stage = any(
            0 <= int(sid) < len(self._sm_data_extra)
            and not (self._sm_data_extra[int(sid)].path == "---"
                     and self._sm_data_extra[int(sid)].commented)
            for sid in sel
        )
        self.btn_rm_spacio.configure(state="normal" if has_spacio else "disabled")
        self.btn_rm.configure(state="normal" if has_stage else "disabled")

    def _sm_remove_spacio(self) -> None:
        """Elimina solo las lineas de separacion seleccionadas."""
        sel_iids = set(self._sm_extra_tree.selection())
        indices = {int(sid) for sid in sel_iids
                   if 0 <= int(sid) < len(self._sm_data_extra)
                   and self._sm_data_extra[int(sid)].path == "---"
                   and self._sm_data_extra[int(sid)].commented}
        self._sm_data_extra = [
            e for i, e in enumerate(self._sm_data_extra) if i not in indices
        ]
        self._sm_save_and_rebuild()

    # ====================================================================
    # Character Manager tab
    # ====================================================================
    def _build_character_manager_tab(self, parent: ttk.Frame) -> None:
        """Pestana para gestionar personajes de select.def."""
        t = I18n.instance()
        parent.columnconfigure(0, weight=1)
        parent.columnconfigure(1, weight=3)
        parent.columnconfigure(2, weight=1)
        parent.rowconfigure(1, weight=1)

        top = ttk.LabelFrame(parent, text="select.def")
        top.grid(row=0, column=1, sticky="ew", padx=5, pady=5)
        top.columnconfigure(0, weight=1)

        self.var_cm_path = tk.StringVar(value="")
        ttk.Entry(top, textvariable=self.var_cm_path,
                  state="readonly").grid(row=0, column=0, sticky="ew", padx=5, pady=5)
        btn_auto = ttk.Button(top, text=t.t("auto"),
                              command=self._auto_detect_character_manager)
        btn_auto.grid(row=0, column=1, padx=5, pady=5)
        self._i18n(btn_auto, "auto")

        btn_edit_cm = tk.Button(top, text=t.t("edit_select_def"),
                                foreground="red",
                                command=self._cm_edit_select_def)
        btn_edit_cm.grid(row=0, column=2, padx=5, pady=5)
        self._i18n(btn_edit_cm, "edit_select_def")

        self.lbl_cm_status = ttk.Label(top, text="", foreground="gray")
        self.lbl_cm_status.grid(row=1, column=0, columnspan=3, sticky="w", padx=5, pady=(0, 5))

        # --- Cuerpo: 2 columnas ---
        body = ttk.Frame(parent)
        body.grid(row=1, column=1, sticky="nsew", padx=5, pady=5)
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        # ---- Columna izquierda: Characters ----
        left_frame = ttk.LabelFrame(body, text="[Characters]")
        left_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 3))
        left_frame.columnconfigure(0, weight=1)
        left_frame.rowconfigure(0, weight=1)

        canvas = tk.Canvas(left_frame, borderwidth=0, highlightthickness=0)
        canvas.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(left_frame, orient="vertical", command=canvas.yview)
        sb.grid(row=0, column=1, sticky="ns")
        canvas.configure(yscrollcommand=sb.set)

        self._cm_inner = ttk.Frame(canvas)
        _cid = canvas.create_window((0, 0), window=self._cm_inner, anchor="nw")
        self._cm_inner.columnconfigure(1, weight=1)
        canvas.bind("<Configure>",
                     lambda e: canvas.itemconfig(_cid, width=canvas.winfo_width()))
        self._cm_inner.bind("<Configure>",
                             lambda e: canvas.configure(scrollregion=canvas.bbox("all")))

        # ---- Columna derecha: variations + animatedPortraits ----
        right_frame = ttk.Frame(body)
        right_frame.grid(row=0, column=1, sticky="nsew", padx=(3, 0))
        right_frame.columnconfigure(0, weight=1)
        right_frame.rowconfigure(0, weight=3)
        right_frame.rowconfigure(1, weight=2)

        # ---- variations.dat (arriba) ----
        var_frame = ttk.LabelFrame(right_frame, text="cfg/variations.dat (mugenhook)")
        var_frame.grid(row=0, column=0, sticky="nsew", pady=(0, 2))
        var_frame.columnconfigure(0, weight=1)
        var_frame.rowconfigure(1, weight=1)

        lbl_var_desc = ttk.Label(var_frame, font=("", 7), foreground="gray")
        lbl_var_desc.grid(row=0, column=0, columnspan=2, sticky="w", padx=5, pady=(2, 0))
        self._i18n(lbl_var_desc, "var_desc")

        var_cols = ("comment", "row", "col", "count", "ids")
        self._cm_var_tree = ttk.Treeview(
            var_frame, columns=var_cols, show="headings", selectmode="browse", height=5)
        var_heads = [
            ("comment", t.t("var_col_comment"), 140, "w"),
            ("row",     t.t("var_col_row"),    40, "center"),
            ("col",     t.t("var_col_col"),    40, "center"),
            ("count",   t.t("var_col_count"),  50, "center"),
            ("ids",     t.t("var_col_ids"),    200, "w"),
        ]
        for col, label, width, anchor in var_heads:
            self._cm_var_tree.heading(col, text=label,
                                      command=lambda c=col: self._sort_var_tree(c))
            self._cm_var_tree.column(col, width=width, anchor=anchor)
        self._cm_var_tree.grid(row=1, column=0, sticky="nsew")

        sb_var = ttk.Scrollbar(var_frame, orient="vertical",
                               command=self._cm_var_tree.yview)
        self._cm_var_tree.configure(yscrollcommand=sb_var.set)
        sb_var.grid(row=1, column=1, sticky="ns")

        var_btns = ttk.Frame(var_frame)
        var_btns.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(2, 0))
        btn_var_add = ttk.Button(var_btns, command=self._cm_var_add)
        self._i18n(btn_var_add, "char_manager_add")
        btn_var_add.pack(side="left", padx=2)
        btn_var_edit = ttk.Button(var_btns, command=self._cm_var_edit)
        self._i18n(btn_var_edit, "edit")
        btn_var_edit.pack(side="left", padx=2)
        btn_var_del = ttk.Button(var_btns, command=self._cm_var_delete)
        self._i18n(btn_var_del, "char_manager_remove")
        btn_var_del.pack(side="left", padx=2)
        btn_var_edit_file = tk.Button(var_btns, text=t.t("var_edit_file"),
                                      foreground="red",
                                      command=self._cm_edit_variations_file)
        btn_var_edit_file.pack(side="right", padx=2)
        self._i18n(btn_var_edit_file, "var_edit_file")

        self.lbl_var_status = ttk.Label(var_frame, text="", font=("", 7), foreground="gray")
        self.lbl_var_status.grid(row=3, column=0, columnspan=2, sticky="w", padx=5, pady=(2, 0))

        # ---- animatedPortraits.dat (abajo) ----
        anim_frame = ttk.LabelFrame(right_frame, text="cfg/animatedPortraits.dat (mugenhook)")
        anim_frame.grid(row=1, column=0, sticky="nsew", pady=(2, 0))
        anim_frame.columnconfigure(0, weight=1)
        anim_frame.rowconfigure(1, weight=1)

        lbl_anim_desc = ttk.Label(anim_frame, font=("", 7), foreground="gray")
        lbl_anim_desc.grid(row=0, column=0, columnspan=3, sticky="w", padx=5, pady=(2, 0))
        self._i18n(lbl_anim_desc, "anim_portraits_desc")

        anim_cols = ("id1", "id2", "anim", "altp2", "sel", "altsel", "file", "sx", "sy")
        self._cm_anim_tree = ttk.Treeview(
            anim_frame, columns=anim_cols, show="headings", selectmode="browse")
        _anim_headings = [
            ("id1",    None,              50, "center"),
            ("id2",    None,              40, "center"),
            ("anim",   t.t("anim_col_anim"),   50, "center"),
            ("altp2",  t.t("anim_col_altp2"),  50, "center"),
            ("sel",    t.t("anim_col_selanim"), 60, "center"),
            ("altsel", t.t("anim_col_altsel"),  60, "center"),
            ("file",   t.t("anim_col_file"),   120, "w"),
            ("sx",     t.t("anim_col_scalex"),  50, "center"),
            ("sy",     t.t("anim_col_scaley"),  50, "center"),
        ]
        for col, label, width, anchor in _anim_headings:
            self._cm_anim_tree.heading(col, text=label or "")
            self._cm_anim_tree.column(col, width=width, anchor=anchor)
        self._cm_anim_tree.grid(row=1, column=0, columnspan=2, sticky="nsew")

        sb_anim = ttk.Scrollbar(anim_frame, orient="vertical",
                                command=self._cm_anim_tree.yview)
        self._cm_anim_tree.configure(yscrollcommand=sb_anim.set)
        sb_anim.grid(row=1, column=2, sticky="ns")

        anim_btns = ttk.Frame(anim_frame)
        anim_btns.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(4, 0))
        btn_anim_add = ttk.Button(anim_btns, command=self._cm_anim_add)
        self._i18n(btn_anim_add, "char_manager_add")
        btn_anim_add.pack(side="left", padx=2)
        btn_anim_edit = ttk.Button(anim_btns, command=self._cm_anim_edit)
        self._i18n(btn_anim_edit, "edit")
        btn_anim_edit.pack(side="left", padx=2)
        btn_anim_del = ttk.Button(anim_btns, command=self._cm_anim_delete)
        self._i18n(btn_anim_del, "char_manager_remove")
        btn_anim_del.pack(side="left", padx=2)
        btn_anim_edit_file = tk.Button(anim_btns, text=t.t("anim_edit_file"),
                                       foreground="red",
                                       command=self._cm_edit_animated_file)
        btn_anim_edit_file.pack(side="right", padx=2)
        self._i18n(btn_anim_edit_file, "anim_edit_file")

        # ---- Botones inferiores izquierda ----
        btn_frame = ttk.Frame(parent)
        btn_frame.grid(row=2, column=1, sticky="w", padx=5, pady=(0, 5))
        btn_add = ttk.Button(btn_frame, text=t.t("char_manager_add"),
                             command=self._cm_add_dialog)
        btn_add.pack(side="left", padx=2)
        self._i18n(btn_add, "char_manager_add")

        btn_add_empty = ttk.Button(btn_frame, text=t.t("char_manager_add_empty"),
                                   command=self._cm_add_empty)
        btn_add_empty.pack(side="left", padx=2)
        self._i18n(btn_add_empty, "char_manager_add_empty")

        btn_add_rs = ttk.Button(btn_frame, text=t.t("char_manager_add_randomselect"),
                                command=self._cm_add_randomselect)
        btn_add_rs.pack(side="left", padx=2)
        self._i18n(btn_add_rs, "char_manager_add_randomselect")

        sep_unused = ttk.Frame(btn_frame, width=10)
        sep_unused.pack(side="left")
        sep_unused.pack_propagate(False)

        btn_unused = ttk.Button(btn_frame, text=t.t("cm_find_unused"),
                                command=self._cm_find_unused_chars)
        btn_unused.pack(side="left", padx=2)
        self._i18n(btn_unused, "cm_find_unused")

        self._cm_data: list = []
        self._cm_anim_data: list = []
        self._cm_anim_mode: int = 0
        self._cm_var_data: list = []
        self._cm_drag_index: int | None = None
        self._cm_drag_y: int = 0
        self._cm_var_sort_key: str | None = None
        self._cm_var_sort_rev = False
        self._cm_id_tip: tk.Toplevel | None = None
        self._cm_id_tip_timer: str | None = None

    def _auto_detect_character_manager(self) -> None:
        """Boton Auto: vuelve a elegir select.def (lo comparte Stage Manager)."""
        self._auto_detect_stage_manager(force=True)
        self._load_character_manager()

    def _load_character_manager(self) -> None:
        """Carga datos de select.def en Character Manager."""
        t = I18n.instance()
        path_str = self.var_sm_path.get()
        # Verify path_str belongs to mugen_root
        if path_str and self.mugen_root:
            try:
                Path(path_str).resolve().relative_to(self.mugen_root.resolve())
            except (ValueError, OSError):
                path_str = ""

        if not path_str and self.mugen_root:
            chosen = self._choose_select_def()
            if chosen is not None:
                path_str = str(chosen)
        if not path_str:
            self.var_cm_path.set("")
            self.lbl_cm_status.configure(text=t.t("stage_status_no_file"), foreground="orange")
            return
        self.var_cm_path.set(path_str)
        from scanner_select import parse_select_def_chars
        self._cm_data = parse_select_def_chars(Path(path_str))
        self._cm_rebuild()
        self.lbl_cm_status.configure(
            text=t.t("char_manager_status_loaded", sum(1 for c in self._cm_data if not c.is_empty)),
            foreground="green",
        )
        # Cargar animatedPortraits.dat
        self._cm_load_animated()
        # Cargar variations.dat
        self._cm_load_variations()

    def _cm_get_grid_cols(self) -> int:
        """Devuelve el numero de columnas de la grilla Character Select."""
        try:
            sys_path = self.var_system_path.get() if hasattr(self, "var_system_path") else ""
            if sys_path:
                from system_def import parse_select_info
                info = parse_select_info(Path(sys_path))
                return info.get("columns", 8)
        except Exception:
            pass
        return 8

    # ---------- ID tooltip helpers ----------
    def _cm_bind_row_tip(self, widget: ttk.Widget, row: int, col: int) -> None:
        """Agrega bindings para tooltip retardado Row/Col sobre el widget."""
        timer: str | None = None
        def _enter(event=None) -> None:
            nonlocal timer
            self._cm_hide_id_tip()
            # Start timer; use lambda that captures row/col, NOT the event (stale coords)
            timer = self.root.after(1000, lambda r=row, c=col: self._cm_show_id_tip(r, c))
        def _leave(event=None) -> None:
            nonlocal timer
            if timer is not None:
                try:
                    self.root.after_cancel(timer)
                except tk.TclError:
                    pass
                timer = None
            self._cm_hide_id_tip()
        widget.bind("<Enter>", _enter, add="+")
        widget.bind("<Leave>", _leave, add="+")

    def _cm_show_id_tip(self, row: int, col: int) -> None:
        """Muestra tooltip amarillo con Row/Col en la posicion actual del cursor,
        se auto-oculta a los 4 segundos."""
        # Use current pointer position
        try:
            px, py = self.root.winfo_pointerxy()
        except (tk.TclError, AttributeError):
            px, py = 0, 0
        x, y = px + 12, py + 8

        # Destroy previous tooltip if any
        self._cm_hide_id_tip()

        tip = tk.Toplevel(self.root)
        tip.wm_overrideredirect(True)
        tip.wm_geometry(f"+{x}+{y}")
        ttk.Label(tip, text=f"Row {row}, Col {col}",
                  background="#ffffcc", foreground="#333",
                  relief="solid", borderwidth=1,
                  padding=(4, 2), font=("", 8)).pack()
        self._cm_id_tip = tip
        # Auto-hide after 4 seconds
        self._cm_id_tip_timer = self.root.after(4000, self._cm_hide_id_tip)

    def _cm_hide_id_tip(self) -> None:
        if self._cm_id_tip_timer is not None:
            try:
                self.root.after_cancel(self._cm_id_tip_timer)
            except tk.TclError:
                pass
            self._cm_id_tip_timer = None
        if hasattr(self, "_cm_id_tip") and self._cm_id_tip is not None:
            try:
                self._cm_id_tip.destroy()
            except tk.TclError:
                pass
            self._cm_id_tip = None

    def _cm_rebuild(self) -> None:
        """Reconstruye filas de personajes."""
        for w in self._cm_inner.winfo_children():
            w.destroy()
        t = I18n.instance()
        if not self._cm_data:
            ttk.Label(self._cm_inner, text=t.t("char_manager_no_file")).grid(
                row=0, column=0, padx=5, pady=5)
            return

        # Collect variation-referenced IDs (real IDs, excluding empties)
        var_ref_ids: set[int] = set()
        for v in getattr(self, "_cm_var_data", []):
            var_ref_ids.update(v.next_ids)

        # Header row
        hdr = ttk.Frame(self._cm_inner)
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        hdr.columnconfigure(0, minsize=30)
        hdr.columnconfigure(1, minsize=30)
        hdr.columnconfigure(2, minsize=40)
        hdr.columnconfigure(3, minsize=220)
        ttk.Label(hdr, text="", width=2).grid(row=0, column=0, padx=0)
        ttk.Label(hdr, text="", width=2).grid(row=0, column=1, padx=0)
        ttk.Label(hdr, text=t.t("char_manager_col_id"),
                  font=("", 8, "bold")).grid(row=0, column=2, padx=(2, 2))
        ttk.Label(hdr, text=t.t("char_col_character"),
                  font=("", 8, "bold")).grid(row=0, column=3, padx=2)
        ttk.Label(hdr, text=t.t("char_manager_col_order"),
                  font=("", 8, "bold")).grid(row=0, column=4, padx=(5, 2))
        ttk.Label(hdr, text="", width=2).grid(row=0, column=6, padx=0)
        ttk.Label(hdr, text="", width=2).grid(row=0, column=7, padx=0)
        ttk.Label(hdr, text="", width=8).grid(row=0, column=8, padx=2)
        ttk.Label(hdr, text="E\u25B2", font=("", 7)).grid(row=0, column=9, padx=0)
        ttk.Label(hdr, text="E\u25BC", font=("", 7)).grid(row=0, column=10, padx=0)

        for idx, entry in enumerate(self._cm_data):
            row_frame = ttk.Frame(self._cm_inner)
            row_frame.grid(row=idx + 1, column=0, sticky="ew", pady=1)
            row_frame.columnconfigure(0, minsize=30)
            row_frame.columnconfigure(1, minsize=30)
            row_frame.columnconfigure(2, minsize=40)
            row_frame.columnconfigure(3, minsize=220)
            # Drag-and-drop bindings on each row
            row_frame.bind("<Button-1>", lambda e, i=idx: self._cm_drag_start(e, i))
            self._cm_inner.bind("<B1-Motion>", self._cm_drag_move)
            self._cm_inner.bind("<ButtonRelease-1>", self._cm_drag_drop)

            can_up = idx > 0
            can_down = idx < len(self._cm_data) - 1

            # ▲ / ▼ buttons (column 0 & 1)
            btn_up = ttk.Button(row_frame, text="\u25B2", width=2,
                                command=lambda i=idx: self._cm_move(i, -1))
            btn_up.grid(row=0, column=0, padx=(1, 0), pady=1)
            btn_up.configure(state="normal" if can_up else "disabled")
            self._show_widget_tooltip(btn_up, I18n.instance().t("move_up"))

            btn_down = ttk.Button(row_frame, text="\u25BC", width=2,
                                  command=lambda i=idx: self._cm_move(i, 1))
            btn_down.grid(row=0, column=1, padx=(0, 1), pady=1)
            btn_down.configure(state="normal" if can_down else "disabled")
            self._show_widget_tooltip(btn_down, I18n.instance().t("move_down"))

            if entry.is_empty:
                # Fila empty: texto gris, sin orden, Quitar, insert empty arrows
                # Fila randomselect: texto verde bold
                is_rs = entry.name.lower() == "randomselect"
                ttk.Label(row_frame, text="",
                          width=4).grid(row=0, column=2, padx=(5, 2), pady=2)
                rs_label = "(random)" if is_rs else "(empty)"
                rs_fg = "forest green" if is_rs else "gray"
                rs_font = ("", 8, "bold") if is_rs else ("", 7)
                lbl = ttk.Label(row_frame, text=rs_label,
                                font=rs_font, foreground=rs_fg)
                lbl.grid(row=0, column=3, sticky="w", padx=2, pady=2)
                # Order area: gray empty box
                gray_box = ttk.Entry(row_frame, width=3, state="disabled")
                gray_box.grid(row=0, column=4, padx=(5, 2), pady=2)
                # Gray - / + buttons (disabled)
                btn_m = ttk.Button(row_frame, text="-", width=2)
                btn_m.grid(row=0, column=6, padx=(0, 1), pady=2)
                btn_m.configure(state="disabled")
                btn_p = ttk.Button(row_frame, text="+", width=2)
                btn_p.grid(row=0, column=7, padx=(0, 1), pady=2)
                btn_p.configure(state="disabled")
                # Remove button
                ttk.Button(row_frame, text=t.t("char_manager_remove"),
                           command=lambda e=entry, i=idx: self._cm_remove(e, i)
                           ).grid(row=0, column=8, padx=2, pady=2)
                # Insert empty buttons (col 9 & 10)
                btn_ea = ttk.Button(row_frame, text="E\u25B2", width=2,
                                    command=lambda i=idx: self._cm_insert_empty(i))
                btn_ea.grid(row=0, column=9, padx=(0, 1), pady=2)
                self._show_widget_tooltip(btn_ea, I18n.instance().t("insert_empty_above"))
                btn_eb = ttk.Button(row_frame, text="E\u25BC", width=2,
                                    command=lambda i=idx: self._cm_insert_empty(i + 1))
                btn_eb.grid(row=0, column=10, padx=(0, 1), pady=2)
                self._show_widget_tooltip(btn_eb, I18n.instance().t("insert_empty_below"))
                continue

            # ID (solo para no-empty)
            real_id = sum(1 for prior in self._cm_data[:idx] if not prior.is_empty)
            lbl_id = ttk.Label(row_frame, text=str(real_id),
                               font=("", 8, "bold"),
                               width=4)
            lbl_id.grid(row=0, column=2, sticky="w", padx=(2, 2), pady=2)

            # Compute grid position for tooltip
            grid_cols = self._cm_get_grid_cols()
            grid_row = real_id // grid_cols
            grid_col = real_id % grid_cols

            # Name
            name_fg = "blue" if real_id in var_ref_ids else "black"
            lbl_name = ttk.Label(row_frame, text=entry.name,
                                 font=("", 8, "bold"),
                                 foreground=name_fg)
            lbl_name.grid(row=0, column=3, sticky="w", padx=2, pady=2)

            # Order
            var_order = tk.StringVar(value=str(entry.order))
            var_order.trace_add("write", lambda *_, e=entry, v=var_order: self._cm_save_order(e, v))
            ttk.Entry(row_frame, textvariable=var_order, width=3).grid(
                row=0, column=4, padx=(5, 2), pady=2)

            # - / + buttons (col 6 & 7)
            ttk.Button(row_frame, text="-", width=2,
                       command=lambda e=entry, v=var_order: self._cm_order_adj(e, v, -1)
                       ).grid(row=0, column=6, padx=(0, 1), pady=2)
            ttk.Button(row_frame, text="+", width=2,
                       command=lambda e=entry, v=var_order: self._cm_order_adj(e, v, 1)
                       ).grid(row=0, column=7, padx=(0, 1), pady=2)

            # Remove (col 8)
            ttk.Button(row_frame, text=t.t("char_manager_remove"),
                       command=lambda e=entry, i=idx: self._cm_remove(e, i)
                       ).grid(row=0, column=8, padx=2, pady=2)

            # Insert empty buttons (col 9 & 10)
            btn_ea = ttk.Button(row_frame, text="E\u25B2", width=2,
                                command=lambda i=idx: self._cm_insert_empty(i))
            btn_ea.grid(row=0, column=9, padx=(0, 1), pady=2)
            self._show_widget_tooltip(btn_ea, I18n.instance().t("insert_empty_above"))
            btn_eb = ttk.Button(row_frame, text="E\u25BC", width=2,
                                command=lambda i=idx: self._cm_insert_empty(i + 1))
            btn_eb.grid(row=0, column=10, padx=(0, 1), pady=2)
            self._show_widget_tooltip(btn_eb, I18n.instance().t("insert_empty_below"))

    # ---------- Drag-and-drop reordering ----------
    def _cm_drag_start(self, event, idx: int) -> None:
        """Inicia el arrastre de una fila."""
        self._cm_drag_index = idx
        self._cm_drag_y = event.y

    def _cm_drag_move(self, event) -> None:
        """Track movimiento durante el arrastre."""
        pass

    def _cm_drag_drop(self, event) -> None:
        """Finaliza el arrastre y mueve la entrada."""
        if self._cm_drag_index is None:
            return
        src = self._cm_drag_index
        self._cm_drag_index = None

        # Calcular fila destino segun posicion Y relativa a _cm_inner
        # Header ~22px, cada fila de datos ~28px
        row_height = 28
        header_h = 22
        rel_y = event.y
        target = max(0, (rel_y - header_h + row_height // 2) // row_height)
        target = min(target, len(self._cm_data) - 1)

        if target == src:
            return
        entry = self._cm_data.pop(src)
        self._cm_data.insert(target, entry)
        self._cm_save_and_rebuild()

    def _cm_move(self, idx: int, delta: int) -> None:
        """Mueve una fila hacia arriba (-1) o abajo (+1) y guarda."""
        target = idx + delta
        if target < 0 or target >= len(self._cm_data):
            return
        entry = self._cm_data.pop(idx)
        self._cm_data.insert(target, entry)
        self._cm_save_and_rebuild()

    def _cm_save_order(self, entry, var: tk.StringVar) -> None:
        """Guarda el cambio de order y persiste."""
        try:
            entry.order = int(var.get())
        except ValueError:
            return
        self._cm_save_and_rebuild()

    def _cm_order_adj(self, entry, var: tk.StringVar, delta: int) -> None:
        """Ajusta el order en +/-1 dentro del rango 1-10 y guarda."""
        try:
            new_val = int(var.get()) + delta
        except ValueError:
            return
        new_val = max(1, min(10, new_val))
        var.set(str(new_val))
        entry.order = new_val
        self._cm_save_and_rebuild()

    def _cm_remove(self, entry, idx: int) -> None:
        """Confirma y elimina un personaje. Los empty se eliminan sin confirmacion."""
        is_empty = entry and getattr(entry, 'is_empty', False)
        if not is_empty:
            t = I18n.instance()
            name = entry.name if entry else "?"
            # ID real sin contar empty
            real_id = sum(1 for prior in self._cm_data[:idx] if not prior.is_empty)
            if not messagebox.askyesno(
                t.t("app_title"),
                t.t("char_manager_remove_confirm", name, real_id),
            ):
                return
        self._cm_data.pop(idx)
        self._cm_save_and_rebuild()

    def _cm_edit_select_def(self) -> None:
        """Abre select.def con el programa predeterminado."""
        path_str = self.var_cm_path.get()
        if not path_str:
            return
        try:
            os.startfile(path_str)
        except OSError as e:
            messagebox.showerror(I18n.instance().t("error"), str(e))

    def _cm_add_dialog(self) -> None:
        """Abre explorador en chars/ y agrega personaje al final con order=1."""
        from tkinter import filedialog
        from scanner_select import CharMgrEntry
        t = I18n.instance()
        chars_dir = (self.mugen_root / "chars") if self.mugen_root else Path("chars")
        file_path = filedialog.askopenfilename(
            parent=self.root,
            title=t.t("char_manager_add_browse"),
            initialdir=str(chars_dir),
            filetypes=[("Character .def", "*.def")],
        )
        if not file_path:
            return
        selected = Path(file_path)
        name = selected.stem
        # Verificar si ya existe un personaje con el mismo nombre
        existing = any(not getattr(c, 'is_empty', False) and c.name.lower() == name.lower() for c in self._cm_data)
        if existing:
            if not messagebox.askyesno(t.t("app_title"), t.t("char_manager_add_duplicate", name)):
                return
        if self.mugen_root:
            try:
                rel_path = str(selected.relative_to(self.mugen_root))
            except ValueError:
                rel_path = str(selected)
        else:
            rel_path = str(selected)
        # MUGEN no acepta prefijo "chars/" en la ruta del personaje
        if rel_path.lower().startswith("chars/") or rel_path.lower().startswith("chars\\"):
            rel_path = rel_path[6:]
        new_entry = CharMgrEntry(
            name=name, path=rel_path, order=1,
            commented=False, raw="", tail="",
        )
        self._cm_data.append(new_entry)
        self._cm_save_and_rebuild()

    def _cm_add_empty(self) -> None:
        """Agrega una fila empty al final de la lista y guarda."""
        from scanner_select import CharMgrEntry
        self._cm_data.append(CharMgrEntry(
            name="empty", path="", order=1,
            commented=False, raw="", tail="",
            is_empty=True,
        ))
        self._cm_save_and_rebuild()

    def _cm_add_randomselect(self) -> None:
        """Agrega una fila randomselect al final de la lista y guarda."""
        from scanner_select import CharMgrEntry
        self._cm_data.append(CharMgrEntry(
            name="randomselect", path="", order=1,
            commented=False, raw="", tail="",
            is_empty=True,
        ))
        self._cm_save_and_rebuild()

    def _cm_find_unused_chars(self) -> None:
        """Busca carpetas de chars/ no referenciadas en el [Characters] del
        select.def cargado y ofrece moverlas a chars/unused_chars
        preservando subrutas (ej. Comics/X -> unused_chars/Comics/X).

        Solo cuenta el .def principal: cada char usa por regla <Carpeta>.def
        (insensible a mayusculas); los .def sueltos (resources/, ending/, etc.)
        nunca son personajes. Si el roster trae ruta fija, solo vale el .def
        asignado en esa ruta (Erron_Black\\ErronDCUA.DEF -> carpeta Erron_Black
        en uso). Si trae nombre suelto, vale la carpeta (lk520, kenshi, Meat).
        Solo el primer campo de cada linea identifica al char; stage/order se
        ignora. Con 0 hallazgos informa; con 1 mueve directo; con 2+ pide
        confirmacion con lista scrolleable. No modifica el select.def."""
        t = I18n.instance()
        if not self.mugen_root:
            messagebox.showwarning(t.t("warning"), t.t("select_mugen_first"), parent=self.root)
            return
        chars_dir = self.mugen_root / "chars"
        if not chars_dir.is_dir():
            messagebox.showwarning(t.t("warning"), t.t("cm_unused_no_chars"), parent=self.root)
            return
        if not getattr(self, "_cm_data", None):
            messagebox.showwarning(t.t("warning"), t.t("char_manager_no_file"), parent=self.root)
            return

        def _norm(p: str) -> str:
            return p.replace("\\", "/").strip().lower()

        used_paths: set[str] = set()  # .def asignados por rutas fijas (rel. a chars/)
        used_dirs: set[str] = set()   # directorios padre exactos de esas rutas
        used_names: set[str] = set()  # solo nombres sueltos del roster
        for c in self._cm_data:
            if getattr(c, "is_empty", False):
                continue
            raw_path = (getattr(c, "path", "") or "").strip()
            if raw_path:
                # Ruta fija: solo cuenta el .def asignado y su carpeta exacta
                rp = _norm(raw_path)
                if rp.startswith("chars/"):
                    rp = rp[6:]
                used_paths.add(rp)
                parent = rp.rpartition("/")[0]
                if parent:
                    used_dirs.add(parent)
            else:
                name = (getattr(c, "name", "") or "").strip().lower()
                if name:
                    used_names.add(name)
        # Los nombres sueltos equivalen a rutas de carpeta (chars/<nombre>/)
        used_dirpaths = set(used_dirs) | set(used_names)

        try:
            chars_resolved = chars_dir.resolve()
        except OSError:
            chars_resolved = chars_dir
        unused_root = chars_dir / "unused_chars"
        # Agrupar los .def por carpeta contenedora (caza .def y .DEF)
        folders: dict[Path, list[Path]] = {}
        try:
            seen: set[Path] = set()
            all_defs: list[Path] = []
            for pat in ("*.def", "*.DEF"):
                for d in sorted(chars_resolved.rglob(pat)):
                    r = d.resolve()
                    if r not in seen:
                        seen.add(r)
                        all_defs.append(d)
        except OSError as e:
            messagebox.showerror(t.t("error"), str(e), parent=self.root)
            return
        for d in all_defs:
            try:
                rel = d.resolve().relative_to(chars_resolved)
            except (ValueError, OSError):
                continue
            if rel.parts and rel.parts[0].lower() == "unused_chars":
                continue
            parent = d.resolve().parent
            if parent == chars_resolved:
                continue  # nunca mover la propia raiz chars/
            folders.setdefault(parent, []).append(d)

        unused: list[tuple[Path, str]] = []  # (carpeta, rel para mostrar)
        for folder, defs in folders.items():
            # Solo el .def principal (<Carpeta>.def) hace a la carpeta personaje;
            # los .def sueltos (resources/, ending/, versiones viejas) no cuentan.
            if not any(f.stem.lower() == folder.name.lower() for f in defs):
                continue
            try:
                rel_dir = folder.relative_to(chars_resolved)
            except (ValueError, OSError):
                continue
            rel_posix = rel_dir.as_posix()
            key_dir = rel_posix.lower()
            key_name = folder.name.lower()
            def_keys = set()
            for f in defs:
                try:
                    def_keys.add(f.relative_to(chars_resolved).as_posix().lower())
                except (ValueError, OSError):
                    continue
            if key_dir in used_dirs or key_name in used_names or (def_keys & used_paths):
                continue
            # Protege subcarpetas de un char en uso (X/resources de un X usado)
            if any(
                ancestor in used_dirpaths
                for ancestor in _rel_parent_chain(rel_posix)
            ):
                continue
            unused.append((folder, rel_posix))
        # Colapsar anidados para mostrar/mover solo el superior
        top_dirs = set(folder for folder, _rel in unused)
        unused = [
            (folder, rel) for folder, rel in unused
            if not any(
                ancestor in top_dirs
                for ancestor in _folder_ancestors(folder)
            )
        ]
        if not unused:
            messagebox.showinfo(t.t("cm_unused_title"), t.t("cm_unused_none"), parent=self.root)
            return
        if len(unused) > 1:
            dlg = ConfirmDuplicatesDialog(
                self.root, t.t("cm_unused_title"),
                t.t("cm_unused_msg"), [rel for _f, rel in unused],
            )
            if not dlg.result:
                return
        # De menos a mas profundo: si se mueve un padre, los hijos ya van dentro
        unused.sort(key=lambda item: (len(Path(item[1]).parts), item[1].lower()))
        try:
            unused_root.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            messagebox.showerror(t.t("error"), str(e), parent=self.root)
            return
        moved = 0
        errors: list[str] = []
        for src, rel_posix in unused:
            if not src.is_dir():
                continue  # ya movida dentro de un padre
            dest = unused_root / rel_posix
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                errors.append(f"{rel_posix}: {e}")
                continue
            if dest.exists():
                base = dest.name
                idx = 1
                while dest.exists():
                    dest = dest.parent / f"{base}_{idx}"
                    idx += 1
            try:
                shutil.move(str(src), str(dest))
                moved += 1
            except OSError as e:
                errors.append(f"{rel_posix}: {e}")
        msg = t.t("cm_unused_moved", moved)
        if errors:
            msg += "\n" + "\n".join(errors)
        messagebox.showinfo(t.t("cm_unused_title"), msg, parent=self.root)

    def _cm_insert_empty(self, pos: int) -> None:
        """Inserta una fila empty en la posicion indicada y guarda."""
        from scanner_select import CharMgrEntry
        self._cm_data.insert(pos, CharMgrEntry(
            name="empty", path="", order=1,
            commented=False, raw="", tail="",
            is_empty=True,
        ))
        self._cm_save_and_rebuild()

    def _cm_save_and_rebuild(self) -> None:
        """Guarda select.def y reconstruye la UI."""
        from scanner_select import write_select_def_chars
        path_str = self.var_cm_path.get()
        if path_str:
            p = Path(path_str)
            if self._backup_or_warn(p):
                write_select_def_chars(p, self._cm_data)
        self._cm_rebuild()

    # ---------- variations.dat methods ----------
    def _cm_load_variations(self) -> None:
        """Carga datos de cfg/variations.dat segun estado de mugenhook."""
        t = I18n.instance()
        self._cm_var_data = []
        if not self.mugen_root:
            self.lbl_var_status.configure(text="", foreground="gray")
            self._cm_rebuild_variations()
            return
        # Verificar bHookVariations en mugenhook.ini
        hook_settings = getattr(self, "_hook_data", {}).get("Settings", [])
        hook_enabled = False
        for key, val, _ in hook_settings:
            if key.lower() == "bhookvariations":
                hook_enabled = val.strip().lower() == "true"
                break
        if not hook_enabled:
            self.lbl_var_status.configure(text=t.t("var_disabled"), foreground="orange")
            self._cm_rebuild_variations()
            return
        # Hook habilitado, cargar archivo
        vp = find_variations(self.mugen_root)
        if vp:
            self._cm_var_data = parse_variations(vp)
        self.lbl_var_status.configure(text="", foreground="gray")
        self._cm_rebuild_variations()

    def _cm_rebuild_variations(self) -> None:
        """Reconstruye el Treeview de variations."""
        for item in self._cm_var_tree.get_children():
            self._cm_var_tree.delete(item)
        if not self._cm_var_data:
            self._cm_rebuild()
            return
        for i, e in enumerate(self._cm_var_data):
            ids_str = ", ".join(str(x) for x in e.next_ids)
            self._cm_var_tree.insert(
                "", "end", iid=str(i),
                values=(e.comment, e.row, e.col, e.vari_count, ids_str),
            )
        self._cm_rebuild()

    def _cm_var_add(self) -> None:
        """Dialogo para anadir entrada a variations.dat."""
        dlg = tk.Toplevel(self.root)
        dlg.title(I18n.instance().t("var_add_title"))
        dlg.transient(self.root)
        dlg.resizable(False, False)
        t = I18n.instance()
        fields = [
            ("Comment:", ""),
            ("Row:", "0"),
            ("Col:", "0"),
            ("Variations:", "0"),
            ("Next IDs (space-separated):", ""),
        ]
        fvars = {}
        body = ttk.Frame(dlg, padding=10)
        body.pack()
        for i, (lbl, default) in enumerate(fields):
            ttk.Label(body, text=lbl).grid(row=i, column=0, sticky="w", padx=(0, 5), pady=2)
            v = tk.StringVar(value=default)
            fvars[lbl] = v
            ttk.Entry(body, textvariable=v, width=25).grid(row=i, column=1, pady=2)
        result = {"ok": False}
        def _ok():
            result["ok"] = True
            dlg.destroy()
        btns = ttk.Frame(body)
        btns.grid(row=len(fields), column=0, columnspan=2, pady=(10, 0))
        ttk.Button(btns, text=t.t("ok"), command=_ok).pack(side="right", padx=(5, 0))
        ttk.Button(btns, text=t.t("cancel"), command=dlg.destroy).pack(side="right")
        dlg.bind("<Return>", lambda e: _ok())
        dlg.bind("<Escape>", lambda e: dlg.destroy())
        dlg.update_idletasks()
        pw, ph = self.root.winfo_width(), self.root.winfo_height()
        px, py = self.root.winfo_rootx(), self.root.winfo_rooty()
        dw, dh = dlg.winfo_width(), dlg.winfo_height()
        dlg.geometry(f"+{px + (pw - dw)//2}+{py + (ph - dh)//2}")
        dlg.grab_set()
        self.root.wait_window(dlg)
        if not result["ok"]:
            return
        try:
            row = int(fvars["Row:"].get())
            col = int(fvars["Col:"].get())
            vc = int(fvars["Variations:"].get())
            nids = [int(x) for x in fvars["Next IDs (space-separated):"].get().split()]
            comment = fvars["Comment:"].get()
        except ValueError:
            return
        from mugen_hook import VariationEntry
        self._cm_var_data.append(VariationEntry(
            row=row, col=col, vari_count=vc, next_ids=nids, comment=comment))
        self._cm_save_variations()
        self._cm_rebuild_variations()

    def _cm_var_edit(self) -> None:
        """Dialogo para editar entrada seleccionada de variations."""
        sel = self._cm_var_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if idx < 0 or idx >= len(self._cm_var_data):
            return
        e = self._cm_var_data[idx]
        dlg = tk.Toplevel(self.root)
        dlg.title(I18n.instance().t("var_edit_title"))
        dlg.transient(self.root)
        dlg.resizable(False, False)
        t = I18n.instance()
        fields = [
            ("Comment:", e.comment),
            ("Row:", str(e.row)),
            ("Col:", str(e.col)),
            ("Variations:", str(e.vari_count)),
            ("Next IDs (space-separated):", " ".join(str(x) for x in e.next_ids)),
        ]
        fvars = {}
        body = ttk.Frame(dlg, padding=10)
        body.pack()
        for i, (lbl, default) in enumerate(fields):
            ttk.Label(body, text=lbl).grid(row=i, column=0, sticky="w", padx=(0, 5), pady=2)
            v = tk.StringVar(value=default)
            fvars[lbl] = v
            ttk.Entry(body, textvariable=v, width=25).grid(row=i, column=1, pady=2)
        result = {"ok": False}
        def _ok():
            result["ok"] = True
            dlg.destroy()
        btns = ttk.Frame(body)
        btns.grid(row=len(fields), column=0, columnspan=2, pady=(10, 0))
        ttk.Button(btns, text=t.t("ok"), command=_ok).pack(side="right", padx=(5, 0))
        ttk.Button(btns, text=t.t("cancel"), command=dlg.destroy).pack(side="right")
        dlg.bind("<Return>", lambda e: _ok())
        dlg.bind("<Escape>", lambda e: dlg.destroy())
        dlg.update_idletasks()
        pw, ph = self.root.winfo_width(), self.root.winfo_height()
        px, py = self.root.winfo_rootx(), self.root.winfo_rooty()
        dw, dh = dlg.winfo_width(), dlg.winfo_height()
        dlg.geometry(f"+{px + (pw - dw)//2}+{py + (ph - dh)//2}")
        dlg.grab_set()
        self.root.wait_window(dlg)
        if not result["ok"]:
            return
        try:
            row = int(fvars["Row:"].get())
            col = int(fvars["Col:"].get())
            vc = int(fvars["Variations:"].get())
            nids = [int(x) for x in fvars["Next IDs (space-separated):"].get().split()]
            comment = fvars["Comment:"].get()
        except ValueError:
            return
        self._cm_var_data[idx] = VariationEntry(
            row=row, col=col, vari_count=vc, next_ids=nids, comment=comment)
        self._cm_save_variations()
        self._cm_rebuild_variations()

    def _cm_var_delete(self) -> None:
        """Elimina entrada seleccionada de variations."""
        sel = self._cm_var_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if idx < 0 or idx >= len(self._cm_var_data):
            return
        t = I18n.instance()
        entry = self._cm_var_data[idx]
        if not messagebox.askyesno(t.t("app_title"), t.t("var_delete_confirm", entry.row, entry.col)):
            return
        self._cm_var_data.pop(idx)
        self._cm_save_variations()
        self._cm_rebuild_variations()

    def _cm_save_variations(self) -> None:
        """Escribe variations.dat con backup."""
        if not self.mugen_root:
            return
        vp = find_variations(self.mugen_root)
        if vp:
            if self._backup_or_warn(vp):
                write_variations(vp, self._cm_var_data)

    def _cm_edit_variations_file(self) -> None:
        """Abre variations.dat con el programa predeterminado."""
        if not self.mugen_root:
            return
        vp = find_variations(self.mugen_root)
        if not vp or not vp.is_file():
            return
        try:
            os.startfile(str(vp))
        except OSError as e:
            messagebox.showerror(I18n.instance().t("error"), str(e))

    # ---------- animatedPortraits.dat methods ----------
    def _cm_load_animated(self) -> None:
        """Carga datos de cfg/animatedPortraits.dat."""
        if not self.mugen_root:
            return
        # Detectar modo desde mugenhook.ini
        mode = 0
        for key, val, _ in getattr(self, "_hook_data", {}).get("Settings", []):
            if key.lower() == "ianimatedportraitsoperationtype":
                try:
                    mode = int(val)
                except ValueError:
                    pass
                break
        self._cm_anim_mode = mode
        ap = find_animated_portraits(self.mugen_root)
        if ap:
            self._cm_anim_data = parse_animated_portraits(ap, mode=mode)
        else:
            self._cm_anim_data = []
        self._cm_setup_anim_columns(mode)
        self._cm_rebuild_animated()

    def _cm_setup_anim_columns(self, mode: int) -> None:
        """Configura columnas del treeview segun modo."""
        t = I18n.instance()
        if mode == 1:
            self._cm_anim_tree.heading("id1", text=t.t("anim_col_charid"))
            self._cm_anim_tree.column("id1", width=50, anchor="center")
            self._cm_anim_tree.heading("id2", text="")
            self._cm_anim_tree.column("id2", width=0, anchor="center")
            self._cm_anim_tree.configure(displaycolumns=("id1", "anim", "altp2", "sel", "altsel", "file", "sx", "sy"))
        else:
            self._cm_anim_tree.heading("id1", text=t.t("anim_col_row"))
            self._cm_anim_tree.column("id1", width=50, anchor="center")
            self._cm_anim_tree.heading("id2", text=t.t("anim_col_col"))
            self._cm_anim_tree.column("id2", width=5, anchor="center")
            self._cm_anim_tree.configure(displaycolumns=("id1", "id2", "anim", "altp2", "sel", "altsel", "file", "sx", "sy"))

    def _cm_rebuild_animated(self) -> None:
        """Reconstruye el Treeview de animatedPortraits."""
        for item in self._cm_anim_tree.get_children():
            self._cm_anim_tree.delete(item)
        if not self._cm_anim_data:
            return
        for i, e in enumerate(self._cm_anim_data):
            self._cm_anim_tree.insert(
                "", "end", iid=str(i),
                values=(
                    e.rowcol, e.col if self._cm_anim_mode == 0 else "",
                    e.animation, e.alt_anim_p2, e.select_anim, e.alt_select_anim_p2,
                    e.filename, e.scale_x, e.scale_y,
                ),
            )

    def _cm_save_animated(self) -> None:
        """Escribe animatedPortraits.dat desde self._cm_anim_data."""
        if not self.mugen_root:
            return
        ap = find_animated_portraits(self.mugen_root)
        if ap:
            if self._backup_or_warn(ap):
                write_animated_portraits(ap, self._cm_anim_data, self._cm_anim_mode)

    def _cm_anim_add(self) -> None:
        """Dialogo para anadir una entrada a animatedPortraits.dat."""
        t = I18n.instance()
        dlg = tk.Toplevel(self.root)
        dlg.title(I18n.instance().t("entry_add_title"))
        dlg.transient(self.root)
        dlg.resizable(False, False)
        mode = self._cm_anim_mode

        if mode == 1:
            fields = [
                ("CharID:", "0"),
                ("Animation:", "0"),
                ("AltP2 Anim:", "0"),
                ("Select Anim:", "0"),
                ("AltSelect Anim:", "0"),
                ("Filename:", ""),
                ("ScaleX:", "0"),
                ("ScaleY:", "0"),
            ]
        else:
            fields = [
                ("Row:", "0"),
                ("Col:", "0"),
                ("Animation:", "0"),
                ("AltP2 Anim:", "0"),
                ("Select Anim:", "0"),
                ("AltSelect Anim:", "0"),
                ("Filename:", ""),
                ("ScaleX:", "0"),
                ("ScaleY:", "0"),
            ]
        fvars = {}
        body = ttk.Frame(dlg, padding=10)
        body.pack()
        for i, (lbl, default) in enumerate(fields):
            ttk.Label(body, text=lbl).grid(row=i, column=0, sticky="w", padx=(0, 5), pady=2)
            v = tk.StringVar(value=default)
            fvars[lbl] = v
            ttk.Entry(body, textvariable=v, width=25).grid(row=i, column=1, pady=2)

        result = {"ok": False}
        def _ok() -> None:
            result["ok"] = True
            dlg.destroy()
        def _cancel() -> None:
            dlg.destroy()

        btns = ttk.Frame(body)
        btns.grid(row=len(fields), column=0, columnspan=2, pady=(10, 0))
        ttk.Button(btns, text=t.t("ok"), command=_ok).pack(side="right", padx=(5, 0))
        ttk.Button(btns, text=t.t("cancel"), command=_cancel).pack(side="right")

        dlg.bind("<Return>", lambda e: _ok())
        dlg.bind("<Escape>", lambda e: _cancel())
        dlg.update_idletasks()
        pw, ph = self.root.winfo_width(), self.root.winfo_height()
        px, py = self.root.winfo_rootx(), self.root.winfo_rooty()
        dw, dh = dlg.winfo_width(), dlg.winfo_height()
        dlg.geometry(f"+{px + (pw - dw)//2}+{py + (ph - dh)//2}")
        dlg.grab_set()
        self.root.wait_window(dlg)
        if not result["ok"]:
            return

        try:
            rc = int(fvars["CharID:" if mode == 1 else "Row:"].get())
            cl = int(fvars["Col:"].get()) if mode == 0 else 0
            an = int(fvars["Animation:"].get())
            ap = int(fvars["AltP2 Anim:"].get())
            sa = int(fvars["Select Anim:"].get())
            asa = int(fvars["AltSelect Anim:"].get())
            fn = fvars["Filename:"].get()
            sx = int(fvars["ScaleX:"].get())
            sy = int(fvars["ScaleY:"].get())
        except ValueError:
            return

        from mugen_hook import AnimPortraitEntry
        self._cm_anim_data.append(AnimPortraitEntry(
            rowcol=rc, col=cl, animation=an, alt_anim_p2=ap,
            select_anim=sa, alt_select_anim_p2=asa,
            filename=fn, scale_x=sx, scale_y=sy,
        ))
        self._cm_save_animated()
        self._cm_rebuild_animated()

    def _cm_anim_edit(self) -> None:
        """Dialogo para editar la entrada seleccionada."""
        sel = self._cm_anim_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if idx < 0 or idx >= len(self._cm_anim_data):
            return
        e = self._cm_anim_data[idx]
        mode = self._cm_anim_mode
        t = I18n.instance()

        dlg = tk.Toplevel(self.root)
        dlg.title(I18n.instance().t("entry_edit_title"))
        dlg.transient(self.root)
        dlg.resizable(False, False)

        if mode == 1:
            fields = [
                ("CharID:", str(e.rowcol)),
                ("Animation:", str(e.animation)),
                ("AltP2 Anim:", str(e.alt_anim_p2)),
                ("Select Anim:", str(e.select_anim)),
                ("AltSelect Anim:", str(e.alt_select_anim_p2)),
                ("Filename:", e.filename),
                ("ScaleX:", str(e.scale_x)),
                ("ScaleY:", str(e.scale_y)),
            ]
        else:
            fields = [
                ("Row:", str(e.rowcol)),
                ("Col:", str(e.col)),
                ("Animation:", str(e.animation)),
                ("AltP2 Anim:", str(e.alt_anim_p2)),
                ("Select Anim:", str(e.select_anim)),
                ("AltSelect Anim:", str(e.alt_select_anim_p2)),
                ("Filename:", e.filename),
                ("ScaleX:", str(e.scale_x)),
                ("ScaleY:", str(e.scale_y)),
            ]
        fvars = {}
        body = ttk.Frame(dlg, padding=10)
        body.pack()
        for i, (lbl, default) in enumerate(fields):
            ttk.Label(body, text=lbl).grid(row=i, column=0, sticky="w", padx=(0, 5), pady=2)
            v = tk.StringVar(value=default)
            fvars[lbl] = v
            ttk.Entry(body, textvariable=v, width=25).grid(row=i, column=1, pady=2)

        result = {"ok": False}
        def _ok() -> None:
            result["ok"] = True
            dlg.destroy()
        def _cancel() -> None:
            dlg.destroy()

        btns = ttk.Frame(body)
        btns.grid(row=len(fields), column=0, columnspan=2, pady=(10, 0))
        ttk.Button(btns, text=t.t("ok"), command=_ok).pack(side="right", padx=(5, 0))
        ttk.Button(btns, text=t.t("cancel"), command=_cancel).pack(side="right")

        dlg.bind("<Return>", lambda e: _ok())
        dlg.bind("<Escape>", lambda e: _cancel())
        dlg.update_idletasks()
        pw, ph = self.root.winfo_width(), self.root.winfo_height()
        px, py = self.root.winfo_rootx(), self.root.winfo_rooty()
        dw, dh = dlg.winfo_width(), dlg.winfo_height()
        dlg.geometry(f"+{px + (pw - dw)//2}+{py + (ph - dh)//2}")
        dlg.grab_set()
        self.root.wait_window(dlg)
        if not result["ok"]:
            return

        try:
            rc = int(fvars["CharID:" if mode == 1 else "Row:"].get())
            cl = int(fvars["Col:"].get()) if mode == 0 else 0
            an = int(fvars["Animation:"].get())
            ap = int(fvars["AltP2 Anim:"].get())
            sa = int(fvars["Select Anim:"].get())
            asa = int(fvars["AltSelect Anim:"].get())
            fn = fvars["Filename:"].get()
            sx = int(fvars["ScaleX:"].get())
            sy = int(fvars["ScaleY:"].get())
        except ValueError:
            return

        self._cm_anim_data[idx] = AnimPortraitEntry(
            rowcol=rc, col=cl, animation=an, alt_anim_p2=ap,
            select_anim=sa, alt_select_anim_p2=asa,
            filename=fn, scale_x=sx, scale_y=sy,
        )
        self._cm_save_animated()
        self._cm_rebuild_animated()

    def _cm_anim_delete(self) -> None:
        """Elimina la entrada seleccionada de animatedPortraits."""
        sel = self._cm_anim_tree.selection()
        if not sel:
            return
        idx = int(sel[0])
        if idx < 0 or idx >= len(self._cm_anim_data):
            return
        t = I18n.instance()
        entry = self._cm_anim_data[idx]
        fn = entry.filename or f"ID {entry.rowcol}"
        if not messagebox.askyesno(t.t("app_title"), t.t("entry_delete_confirm", fn)):
            return
        self._cm_anim_data.pop(idx)
        self._cm_save_animated()
        self._cm_rebuild_animated()

    def _cm_edit_animated_file(self) -> None:
        """Abre animatedPortraits.dat con el programa predeterminado."""
        if not self.mugen_root:
            return
        ap = find_animated_portraits(self.mugen_root)
        if not ap or not ap.is_file():
            return
        try:
            os.startfile(str(ap))
        except OSError as e:
            messagebox.showerror(I18n.instance().t("error"), str(e))

    def _cm_refresh_texts(self) -> None:
        """Actualiza textos de Character Manager al cambiar idioma."""
        t = I18n.instance()
        for child in self.tab_char_manager.winfo_children():
            if isinstance(child, ttk.LabelFrame):
                child.configure(text="select.def")
        self._cm_rebuild()
        self.lbl_cm_status.configure(
            text=t.t("char_manager_status_loaded", sum(1 for c in self._cm_data if not c.is_empty)),
        )
        # Refrescar variations
        self._cm_rebuild_variations()
        for col, key in [("comment","var_col_comment"),("row","var_col_row"),
                         ("col","var_col_col"),("count","var_col_count"),("ids","var_col_ids")]:
            self._cm_var_tree.heading(col, text=t.t(key),
                                      command=lambda c=col: self._sort_var_tree(c))
        # Refrescar columnas del treeview anim
        self._cm_setup_anim_columns(self._cm_anim_mode)
        self._cm_rebuild_animated()
        # Refrescar headings de anim
        for col, key in [("anim","anim_col_anim"),("altp2","anim_col_altp2"),
                         ("sel","anim_col_selanim"),("altsel","anim_col_altsel"),
                         ("file","anim_col_file"),("sx","anim_col_scalex"),("sy","anim_col_scaley")]:
            self._cm_anim_tree.heading(col, text=t.t(key))

    # ====================================================================
    # Character Select tab
    # ====================================================================
    def _build_char_select_tab(self, parent: ttk.Frame) -> None:
        """Pestana que dibuja la grilla del character select."""
        t = I18n.instance()
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(1, weight=1)

        # Top: status info
        top = ttk.Frame(parent)
        top.grid(row=0, column=0, sticky="ew", padx=5, pady=5)

        self.var_cs_select = tk.StringVar(value="")
        self.var_cs_system = tk.StringVar(value="")
        ttk.Label(top, text="select.def:").grid(row=0, column=0, sticky="w", padx=(0, 5))
        ttk.Entry(top, textvariable=self.var_cs_select,
                  state="readonly").grid(row=0, column=1, sticky="ew", padx=(0, 10))
        ttk.Label(top, text="system.def:").grid(row=0, column=2, sticky="w", padx=(0, 5))
        ttk.Entry(top, textvariable=self.var_cs_system,
                  state="readonly").grid(row=0, column=3, sticky="ew")
        top.columnconfigure(1, weight=1)
        top.columnconfigure(3, weight=1)

        self._cs_undo_btn = ttk.Button(top, text=t.t("char_select_undo"),
                                       command=self._cs_undo, state="disabled")
        self._cs_undo_btn.grid(row=0, column=4, padx=(10, 0))
        self._i18n(self._cs_undo_btn, "char_select_undo")

        self.var_cs_photos = tk.BooleanVar(value=getattr(self.session, "cs_photos", True))
        chk_photos = ttk.Checkbutton(top, variable=self.var_cs_photos, command=self._cs_draw)
        self._i18n(chk_photos, "char_select_photos")
        chk_photos.grid(row=0, column=5, padx=(10, 0))
        # (raiz, personaje, ruta, sprite) -> foto PIL o None si no tiene
        self._cs_portraits: dict[tuple, Image.Image | None] = {}
        self._cs_portrait_tk: dict[tuple, ImageTk.PhotoImage] = {}
        self._cs_portrait_busy = False

        # Canvas con scrollbars
        canvas_frame = ttk.Frame(parent)
        canvas_frame.grid(row=1, column=0, sticky="nsew", padx=5, pady=5)
        canvas_frame.columnconfigure(0, weight=1)
        canvas_frame.rowconfigure(0, weight=1)

        self._cs_canvas = tk.Canvas(canvas_frame, borderwidth=0, highlightthickness=0,
                                    background="white", relief="sunken")
        self._cs_canvas.grid(row=0, column=0, sticky="nsew")

        sb_v = ttk.Scrollbar(canvas_frame, orient="vertical",
                             command=self._cs_canvas.yview)
        sb_v.grid(row=0, column=1, sticky="ns")
        sb_h = ttk.Scrollbar(canvas_frame, orient="horizontal",
                             command=self._cs_canvas.xview)
        sb_h.grid(row=1, column=0, sticky="ew")
        self._cs_canvas.configure(yscrollcommand=sb_v.set,
                                 xscrollcommand=sb_h.set)

        self._cs_info = {}
        self._cs_chars: list = []
        self._cs_var_map: dict[tuple[int, int], list[str]] = {}
        self._cs_var_ref_ids: set[int] = set()
        self._cs_resize_id: str | None = None
        self._cs_hovered_item: int | None = None
        self._cs_cell_tip_timer: str | None = None
        self._cs_cell_tip_window: tk.Toplevel | None = None
        self._cs_name_font = tkfont.Font(family="Segoe UI", size=8, weight="bold")
        self._cs_arrow_pil = _load_arrow_imgs()
        self._cs_arrow_imgs = _arrow_imgs_to_tk(self._cs_arrow_pil)
        self._cs_drag_src: tuple[int, int] | None = None
        self._cs_drag_highlight: int | None = None
        self._cs_undo_data: list | None = None
        # Bind canvas resize to redraw with debounce
        self._cs_canvas.bind("<Configure>", self._cs_on_resize)
        self._cs_canvas.bind("<Button-1>", self._cs_on_arrow_click)
        self._cs_canvas.bind("<B1-Motion>", self._cs_on_cell_drag)
        self._cs_canvas.bind("<ButtonRelease-1>", self._cs_on_cell_drop)
        self._cs_canvas.bind("<Motion>", self._cs_on_arrow_hover)
        self._cs_canvas.bind("<Leave>", self._cs_hide_cell_tip)
        self._cs_canvas.bind("<Button-3>", self._cs_on_right_click)

    def _cs_on_resize(self, event=None) -> None:
        """Debounced redraw on canvas resize."""
        if self._cs_resize_id:
            try:
                self.root.after_cancel(self._cs_resize_id)
            except tk.TclError:
                pass
        self._cs_resize_id = self.root.after(50, self._cs_draw)

    def _cs_on_arrow_click(self, event) -> None:
        """Maneja clics: flechas (swap) o celdas (inicia drag)."""
        tags = self._cs_canvas.gettags("current")
        swap_tag = None
        cell_tag = None
        for t in tags:
            if t.startswith("swap_"):
                swap_tag = t
                break
            if t.startswith("cell_"):
                cell_tag = t

        if swap_tag:
            # Arrow click: perform swap immediately
            parts = swap_tag.split("_")
            if len(parts) != 4:
                return
            r, c, direc = int(parts[1]), int(parts[2]), parts[3]
            cols = self._cs_cols
            if direc == "up":
                tr, tc = r - 1, c
            elif direc == "down":
                tr, tc = r + 1, c
            elif direc == "left":
                tr, tc = r, c - 1
            elif direc == "right":
                tr, tc = r, c + 1
            else:
                return
            if tr < 0 or tr >= self._cs_rows or tc < 0 or tc >= cols:
                return
            cid = r * cols + c
            tid = tr * cols + tc
            if cid >= len(self._cm_data) or tid >= len(self._cm_data):
                return
            self._cs_undo_data = list(self._cm_data)
            self._cm_data[cid], self._cm_data[tid] = self._cm_data[tid], self._cm_data[cid]
            self._cm_save_and_rebuild()
            self._refresh_char_select()
            self._cs_update_undo_btn()
        elif cell_tag:
            # Cell click: start drag mode
            parts = cell_tag.split("_")
            if len(parts) == 3:
                self._cs_drag_src = (int(parts[1]), int(parts[2]))

    def _cs_cell_at(self, event) -> tuple[int, int] | None:
        """Celda (fila, columna) bajo el raton, sin depender de lo dibujado encima."""
        sx, sy = self._cs_sp_used
        x = self._cs_canvas.canvasx(event.x) - self._cs_cell_margin
        y = self._cs_canvas.canvasy(event.y) - self._cs_cell_margin
        col, row = int(x // (self._cs_cell_w + sx)), int(y // (self._cs_cell_h + sy))
        return (row, col) if 0 <= row < self._cs_rows and 0 <= col < self._cs_cols else None

    def _cs_on_cell_drag(self, event) -> None:
        """Resalta celda origen (verde) y destino (azul) durante el arrastre."""
        if self._cs_drag_src is None:
            return
        cell = self._cs_cell_at(event)
        if cell is None:
            self._cs_clear_drag_highlight()
            return
        dr, dc = cell
        self._cs_clear_drag_highlight()
        margin = getattr(self, "_cs_cell_margin", 6)
        sx, sy = getattr(self, "_cs_sp_used", (2, 2))
        cw = getattr(self, "_cs_cell_w", 60)
        ch = getattr(self, "_cs_cell_h", 50)

        # Source cell: green border
        sr, sc = self._cs_drag_src
        src_x1 = margin + sc * (cw + sx)
        src_y1 = margin + sr * (ch + sy)
        self._cs_canvas.create_rectangle(
            src_x1, src_y1, src_x1 + cw, src_y1 + ch,
            outline="#00cc00", width=3, tags="drag_hl")

        # Destination cell: blue border
        x1 = margin + dc * (cw + sx)
        y1 = margin + dr * (ch + sy)
        x2 = x1 + cw
        y2 = y1 + ch
        self._cs_canvas.create_rectangle(
            x1, y1, x2, y2,
            outline="#0066ff", width=3, tags="drag_hl")

    def _cs_clear_drag_highlight(self) -> None:
        """Elimina el resalte de arrastre."""
        self._cs_canvas.delete("drag_hl")
        self._cs_drag_highlight = None

    def _cs_on_cell_drop(self, event) -> None:
        """Finaliza el arrastre: desplaza (shift) el personaje a la celda destino."""
        if self._cs_drag_src is None:
            return
        src_r, src_c = self._cs_drag_src
        self._cs_drag_src = None
        self._cs_clear_drag_highlight()

        cell = self._cs_cell_at(event)
        if cell is None:
            return
        dr, dc = cell
        if dr == src_r and dc == src_c:
            return  # Same cell

        cols = self._cs_cols
        src_idx = src_r * cols + src_c
        dst_idx = dr * cols + dc
        if src_idx >= len(self._cm_data) or dst_idx >= len(self._cm_data):
            return

        # Shift: remove from source, insert at destination
        self._cs_undo_data = list(self._cm_data)
        entry = self._cm_data.pop(src_idx)
        self._cm_data.insert(dst_idx, entry)
        self._cm_save_and_rebuild()
        self._refresh_char_select()
        self._cs_update_undo_btn()

    def _cs_undo(self) -> None:
        """Restaura el estado anterior de _cm_data."""
        if self._cs_undo_data is None:
            return
        self._cm_data = self._cs_undo_data
        self._cs_undo_data = None
        self._cm_save_and_rebuild()
        self._refresh_char_select()
        self._cs_update_undo_btn()

    def _cs_on_right_click(self, event) -> None:
        """Menu contextual al hacer click derecho sobre un slot empty o randomselect."""
        tags = self._cs_canvas.gettags("current")
        cell_tag = None
        for t in tags:
            if t.startswith("cell_"):
                cell_tag = t
                break
        if not cell_tag:
            return
        parts = cell_tag.split("_")
        if len(parts) != 3:
            return
        r, c = int(parts[1]), int(parts[2])
        cid = r * self._cs_cols + c
        chars = getattr(self, "_cm_data", [])
        if cid >= len(chars):
            return
        entry = chars[cid]
        t = I18n.instance()
        menu = tk.Menu(self.root, tearoff=0)
        if entry.name.lower() == "randomselect":
            menu.add_command(label=t.t("char_select_remove_random"),
                             command=lambda: self._cs_remove_random(cid))
        elif not getattr(entry, 'is_empty', False):
            menu.add_command(label=t.t("char_select_remove_character"),
                             command=lambda: self._cs_remove_character(cid))
        else:
            menu.add_command(label=t.t("char_select_add_character"),
                             command=lambda: self._cs_add_character_at(cid))
            menu.add_command(label=t.t("char_select_replace_random"),
                             command=lambda: self._cs_replace_with_random(cid))
        menu.tk_popup(event.x_root, event.y_root)
        menu.grab_release()

    def _cs_replace_with_random(self, cid: int) -> None:
        """Reemplaza un slot empty con randomselect."""
        from scanner_select import CharMgrEntry
        self._cs_undo_data = list(self._cm_data)
        self._cm_data[cid] = CharMgrEntry(
            name="randomselect", path="", order=1,
            commented=False, raw="", tail="",
            is_empty=True,
        )
        self._cm_save_and_rebuild()
        self._refresh_char_select()
        self._cs_update_undo_btn()

    def _cs_add_character_at(self, cid: int) -> None:
        """Abre explorador en chars/ y reemplaza un slot empty con personaje."""
        from tkinter import filedialog
        from scanner_select import CharMgrEntry
        t = I18n.instance()
        chars_dir = (self.mugen_root / "chars") if self.mugen_root else Path("chars")
        file_path = filedialog.askopenfilename(
            parent=self.root,
            title=t.t("char_manager_add_browse"),
            initialdir=str(chars_dir),
            filetypes=[("Character .def", "*.def")],
        )
        if not file_path:
            return
        selected = Path(file_path)
        name = selected.stem
        # Chequeo duplicado
        existing = any(not getattr(c, 'is_empty', False) and c.name.lower() == name.lower() for c in self._cm_data)
        if existing:
            if not messagebox.askyesno(t.t("app_title"), t.t("char_manager_add_duplicate", name)):
                return
        real_id = sum(1 for prior in self._cm_data[:cid] if not prior.is_empty)
        # Advertencia variaciones
        if not messagebox.askyesno(t.t("app_title"), t.t("char_select_add_confirm", name, real_id)):
            return
        if self.mugen_root:
            try:
                rel_path = str(selected.relative_to(self.mugen_root))
            except ValueError:
                rel_path = str(selected)
        else:
            rel_path = str(selected)
        # MUGEN no acepta prefijo "chars/" en la ruta del personaje
        if rel_path.lower().startswith("chars/") or rel_path.lower().startswith("chars\\"):
            rel_path = rel_path[6:]
        self._cs_undo_data = list(self._cm_data)
        self._cm_data[cid] = CharMgrEntry(
            name=name, path=rel_path, order=1,
            commented=False, raw="", tail="",
        )
        self._cm_save_and_rebuild()
        self._refresh_char_select()
        self._cs_update_undo_btn()

    def _cs_remove_random(self, cid: int) -> None:
        """Reemplaza un slot randomselect con empty."""
        from scanner_select import CharMgrEntry
        self._cs_undo_data = list(self._cm_data)
        self._cm_data[cid] = CharMgrEntry(
            name="empty", path="", order=1,
            commented=False, raw="", tail="",
            is_empty=True,
        )
        self._cm_save_and_rebuild()
        self._refresh_char_select()
        self._cs_update_undo_btn()

    def _cs_remove_character(self, cid: int) -> None:
        """Confirma y reemplaza un personaje con empty."""
        entry = self._cm_data[cid]
        real_id = sum(1 for prior in self._cm_data[:cid] if not prior.is_empty)
        name = entry.name
        t = I18n.instance()
        if not messagebox.askyesno(
            t.t("app_title"),
            t.t("char_select_remove_confirm", name, real_id),
        ):
            return
        from scanner_select import CharMgrEntry
        self._cs_undo_data = list(self._cm_data)
        self._cm_data[cid] = CharMgrEntry(
            name="empty", path="", order=1,
            commented=False, raw="", tail="",
            is_empty=True,
        )
        self._cm_save_and_rebuild()
        self._refresh_char_select()
        self._cs_update_undo_btn()

    def _cs_update_undo_btn(self) -> None:
        """Habilita/deshabilita el boton deshacer segun haya undo disponible."""
        state = "normal" if self._cs_undo_data is not None else "disabled"
        try:
            self._cs_undo_btn.configure(state=state)
        except tk.TclError:
            pass

    def _cs_on_arrow_hover(self, event) -> None:
        """Maneja hover en flechas y celdas con tooltip retardado."""
        # Cancel previous cell tip timer
        if self._cs_cell_tip_timer:
            try:
                self.root.after_cancel(self._cs_cell_tip_timer)
            except tk.TclError:
                pass
            self._cs_cell_tip_timer = None
        # Hide existing cell tip window
        self._cs_hide_cell_tip()

        imgs = self._cs_arrow_imgs
        # Restore previous arrow hovered item
        if self._cs_hovered_item is not None:
            prev = self._cs_hovered_item
            for pt in self._cs_canvas.gettags(prev):
                if pt.startswith("swap_"):
                    pp = pt.split("_")
                    if len(pp) == 4:
                        pdir = pp[3]
                        enabled = True
                        if pdir == "up" and int(pp[1]) == 0: enabled = False
                        elif pdir == "down" and int(pp[1]) == self._cs_rows - 1: enabled = False
                        elif pdir == "left" and int(pp[2]) == 0: enabled = False
                        elif pdir == "right" and int(pp[2]) == self._cs_cols - 1: enabled = False
                        if pdir in imgs:
                            vname = "normal" if enabled else "disabled"
                            self._cs_canvas.itemconfig(prev, image=imgs[pdir][vname])
                    break
            self._cs_hovered_item = None
        # Check current item
        tags = self._cs_canvas.gettags("current")
        swap_tag = None
        cell_tag = None
        for t in tags:
            if t.startswith("swap_"):
                swap_tag = t
                break
            if t.startswith("cell_"):
                cell_tag = t
        if swap_tag:
            parts = swap_tag.split("_")
            if len(parts) == 4:
                hdir = parts[3]
                if hdir in imgs:
                    items = self._cs_canvas.find_withtag("current")
                    if items:
                        self._cs_canvas.itemconfig(items[0], image=imgs[hdir]["hover"])
                        self._cs_hovered_item = items[0]
        elif cell_tag:
            parts = cell_tag.split("_")
            if len(parts) == 3:
                cr, cc = int(parts[1]), int(parts[2])
                # Start 1000ms timer to show tooltip
                self._cs_cell_tip_timer = self.root.after(
                    1000, lambda r=cr, c=cc, ev=event: self._cs_show_cell_tip(r, c, ev))

    def _cs_show_cell_tip(self, r: int, c: int, event) -> None:
        """Muestra tooltip con Row/Col sobre el cursor."""
        self._cs_hide_cell_tip()
        tip = tk.Toplevel(self.root)
        tip.wm_overrideredirect(True)
        x = event.x_root + 12
        y = event.y_root + 8
        tip.wm_geometry(f"+{x}+{y}")
        text = f"Row {r}, Col {c}"
        cid = r * self._cs_cols + c
        if self.var_cs_photos.get() and cid < len(self._cs_chars):
            # Con fotos el nombre puede ir recortado y las variaciones no caben
            text = "\n".join([text, self._cs_chars[cid].name, *self._cs_var_map.get((r, c), [])[1:]])
        ttk.Label(tip, text=text,
                  background="#ffffcc", foreground="#333",
                  relief="solid", borderwidth=1,
                  padding=(4, 2), font=("", 8)).pack()
        self._cs_cell_tip_window = tip

    def _cs_hide_cell_tip(self, event=None) -> None:
        """Oculta el tooltip de celda si existe."""
        if self._cs_cell_tip_window is not None:
            try:
                self._cs_cell_tip_window.destroy()
            except tk.TclError:
                pass
            self._cs_cell_tip_window = None

    def _cs_portrait_key(self, entry) -> tuple:
        return (str(self.mugen_root), entry.name, entry.path, getattr(self, "_cs_sprite", (9000, 0)))

    def _cs_load_portraits(self, missing: list[tuple]) -> None:
        """Lee las fotos en un hilo y va redibujando la grilla con las que llegan."""
        if self._cs_portrait_busy or not missing:
            return
        self._cs_portrait_busy = True
        done: list[tuple] = []

        def work() -> None:
            for key in missing:
                img = None
                try:
                    img = load_portrait(Path(key[0]), *key[1:])
                except Exception:  # un fichero roto no debe parar el resto
                    pass
                done.append((key, img))

        def poll(taken: int = 0) -> None:
            alive = thread.is_alive()
            ready = len(done)
            self._cs_portraits.update(done[taken:ready])
            if not alive and ready == len(done):
                self._cs_portrait_busy = False
                self._cs_draw()  # si entretanto cambio el juego, pide las que falten
                return
            if ready > taken:
                self._cs_draw()
            self.root.after(150, poll, ready)

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        self.root.after(80, poll)

    def _cs_draw_photo(self, entry, img: Image.Image, box: tuple, tag: str,
                       real_id: int, is_variation: bool, n_vars: int) -> None:
        """Celda con foto: imagen completa y el nombre en una franja abajo."""
        x1, y1, x2, y2 = box
        w, h = x2 - x1 - 2, y2 - y1 - 2
        scale = min(w / img.width, h / img.height)
        size = (max(1, int(img.width * scale)), max(1, int(img.height * scale)))
        key = (*self._cs_portrait_key(entry), size)
        photo = self._cs_portrait_tk.get(key)
        if photo is None:
            photo = ImageTk.PhotoImage(img.resize(size, Image.Resampling.LANCZOS))
        self._cs_photo_used[key] = photo
        cv = self._cs_canvas
        cv.create_image((x1 + x2) // 2, (y1 + y2) // 2, image=photo, tags=tag)
        cv.create_rectangle(x1 + 1, y2 - 14, x2 - 1, y2 - 1, fill="white", outline="", tags=tag)
        cv.create_text((x1 + x2) // 2, y2 - 8, text=self._fit_text(entry.name, w - 2, self._cs_name_font), tags=tag,
                       fill="gray" if is_variation else "black", font=self._cs_name_font)
        cv.create_text(x1 + 2, y1 + 1, anchor="nw", text=str(real_id), fill="#888", font=("", 7), tags=tag)
        if n_vars:
            cv.create_text(x1 + 2, y2 - 15, anchor="sw", text=f"+{n_vars}", fill="red",
                           font=("", 8, "bold"), tags=tag)

    def _update_project_label(self) -> None:
        """Nombre de la carpeta del juego activo, recortado al hueco junto al banner."""
        root = self.mugen_root
        width = self._project_box.winfo_width() - 15
        self.lbl_project.configure(
            text=self._fit_text(root.name or str(root), width, self._project_font) if root else "")

    def _show_project_tip(self, event) -> None:
        """Ruta completa del juego activo, por si el nombre sale recortado."""
        self._hide_tooltip()
        if not self.mugen_root:
            return
        self._tooltip = tk.Toplevel(self.root)
        self._tooltip.wm_overrideredirect(True)
        self._tooltip.wm_geometry(f"+{event.x_root + 12}+{event.y_root + 8}")
        ttk.Label(self._tooltip, text=str(self.mugen_root), background="#ffffcc",
                  foreground="#333", relief="solid", borderwidth=1,
                  padding=(4, 2), font=("", 8)).pack()

    @staticmethod
    def _fit_text(text: str, width: int, font: tkfont.Font) -> str:
        """Recorta el texto con puntos suspensivos para que quepa en width pixeles."""
        if font.measure(text) <= width:
            return text
        while text and font.measure(text + "\u2026") > width:
            text = text[:-1]
        return text + "\u2026"

    def _cs_draw(self) -> None:
        """Dibuja la grilla ajustada al tamano actual del canvas."""
        rows = self._cs_rows if hasattr(self, "_cs_rows") else 0
        cols = self._cs_cols if hasattr(self, "_cs_cols") else 0
        if rows <= 0 or cols <= 0:
            return
        chars = self._cs_chars
        var_map = self._cs_var_map
        sx, sy = self._cs_spacing if hasattr(self, "_cs_spacing") else (2, 2)
        cw = self._cs_canvas.winfo_width()
        ch = self._cs_canvas.winfo_height()
        if cw < 20 or ch < 20:
            return
        margin = 6
        avail_w = cw - 2 * margin - (cols - 1) * sx
        avail_h = ch - 2 * margin - (rows - 1) * sy
        cell_w = max(20, avail_w // cols)
        cell_h = max(20, avail_h // rows)
        self._cs_cell_w = cell_w
        self._cs_cell_h = cell_h
        self._cs_cell_margin = margin
        self._cs_sp_used = (sx, sy)

        show_photos = self.var_cs_photos.get()
        missing: list[tuple] = []
        self._cs_photo_used: dict[tuple, ImageTk.PhotoImage] = {}
        self._cs_canvas.delete("all")
        for r in range(rows):
            for c in range(cols):
                cid = r * cols + c
                x1 = margin + c * (cell_w + sx)
                y1 = margin + r * (cell_h + sy)
                x2 = x1 + cell_w
                y2 = y1 + cell_h
                is_valid_slot = cid < len(chars)
                is_empty_slot = is_valid_slot and getattr(chars[cid], 'is_empty', False)
                is_random_slot = is_valid_slot and is_empty_slot and chars[cid].name.lower() == "randomselect"
                cname = chars[cid].name if is_valid_slot and not is_empty_slot else ""
                fill = "white" if cname or is_random_slot else "#e0e0e0"

                self._cs_canvas.create_rectangle(
                    x1, y1, x2, y2, fill=fill, outline="#888", width=1,
                    tags=f"cell_{r}_{c}")

                portrait = None
                if show_photos and cname and self.mugen_root:
                    pkey = self._cs_portrait_key(chars[cid])
                    if pkey in self._cs_portraits:
                        portrait = self._cs_portraits[pkey]
                    else:
                        missing.append(pkey)

                if is_valid_slot:
                    if portrait is not None:
                        real_id = sum(1 for prior in chars[:cid]
                                      if not getattr(prior, 'is_empty', False))
                        self._cs_draw_photo(
                            chars[cid], portrait, (x1, y1, x2, y2), f"cell_{r}_{c}", real_id,
                            real_id in getattr(self, "_cs_var_ref_ids", set()),
                            max(0, len(var_map.get((r, c), [])) - 1))
                    elif is_empty_slot and chars[cid].name.lower() == "randomselect":
                        # randomselect slot: white background, "Random" text in green
                        self._cs_canvas.create_text(
                            (x1 + x2) // 2, y1 + 14,
                            text=I18n.instance().t("char_select_random"), fill="forest green",
                            font=("", 10, "bold"))
                    elif is_empty_slot:
                        empty_text = I18n.instance().t("char_select_empty")
                        self._cs_canvas.create_text(
                            (x1 + x2) // 2, y1 + cell_h // 2,
                            text=empty_text, fill="gray",
                            font=("", 8))
                    elif cname:
                        # Check if this char is referenced as a variation by another slot
                        name_fill = "black"
                        real_id = sum(1 for prior in chars[:cid]
                                      if not getattr(prior, 'is_empty', False))
                        if real_id in getattr(self, "_cs_var_ref_ids", set()):
                            name_fill = "gray"
                        display_name = "random" if cname.lower() == "randomselect" else cname
                        self._cs_canvas.create_text(
                            (x1 + x2) // 2, y1 + 14,
                            text=display_name, fill=name_fill,
                            font=("", 10, "bold"))
                        if name_fill == "gray":
                            self._cs_canvas.create_text(
                                (x1 + x2) // 2, y1 + 28,
                                text="variations", fill="gray",
                                font=("", 7))
                        # Small ID number at bottom-left
                        self._cs_canvas.create_text(
                            x1 + 2, y2 - 2, anchor="sw",
                            text=str(real_id), fill="#aaa",
                            font=("", 7))
                        
                        var_names = var_map.get((r, c), [])
                        if var_names:
                            for vi, vn in enumerate(var_names):
                                oy = 28 + vi * 13
                                if oy < cell_h - 4:
                                    self._cs_canvas.create_text(
                                        (x1 + x2) // 2, y1 + oy,
                                        text=vn, fill="red",
                                        font=("", 8))
                                        
                    # Draw directional arrows with PNG images for ALL valid slots (both character and empty)
                    cx = (x1 + x2) // 2
                    cy = (y1 + y2) // 2
                    imgs = self._cs_arrow_imgs
                    # Con foto, las flechas van a los lados para no taparla
                    ax, down_y = (x2 - 10, y2 - 23) if portrait is not None else (cx, y2 - 10)
                    for direc, can, posx, posy, key in [
                        ("up",    r > 0,          ax, y1 + 10, "up"),
                        ("down",  r < rows - 1,   ax, down_y, "down"),
                        ("left",  c > 0,          x1 + 10, cy, "left"),
                        ("right", c < cols - 1,   x2 - 10, cy, "right"),
                    ]:
                        if key in imgs:
                            vname = "normal" if can else "disabled"
                            img = imgs[key][vname]
                            tag = f"swap_{r}_{c}_{direc}"
                            self._cs_canvas.create_image(
                                posx, posy, image=img, tags=tag)
        self._cs_portrait_tk = self._cs_photo_used  # solo las del tamano actual
        self._cs_load_portraits(missing)

    def _refresh_char_select(self) -> None:
        """Carga los datos y dibuja la grilla."""
        try:
            sys_path_str = self.var_system_path.get() if hasattr(self, "var_system_path") else ""
            sd_path = self.var_sm_path.get() if hasattr(self, "var_sm_path") else ""
            self.var_cs_select.set(sd_path)
            self.var_cs_system.set(sys_path_str)

            sys_path = Path(sys_path_str) if sys_path_str else None
            if sys_path and sys_path.is_file():
                info = parse_select_info(sys_path)
            else:
                info = {"rows": 2, "columns": 8, "pos": (0, 0),
                        "cell_size": (100, 80), "cell_spacing": (2, 2)}

            self._cs_sprite = portrait_sprite(sys_path)
            self._cs_rows = info["rows"]
            self._cs_cols = info["columns"]
            self._cs_spacing = info["cell_spacing"]

            chars = list(getattr(self, "_cm_data", []))
            # Build mapping: real_id -> char entry (skip empties)
            real_to_entry: list = []
            for c in chars:
                if not getattr(c, 'is_empty', False):
                    real_to_entry.append(c)
            vars_data = getattr(self, "_cm_var_data", [])

            var_map: dict[tuple[int, int], list[str]] = {}
            var_ref_ids: set[int] = set()
            for v in vars_data:
                key = (v.row, v.col)
                nnames = []
                for idx_n, nid in enumerate(v.next_ids):
                    if 0 <= nid < len(real_to_entry):
                        c = real_to_entry[nid]
                        if c.name:
                            nnames.append(c.name)
                            # Collect referenced IDs (skip first = base char)
                            if idx_n > 0:
                                var_ref_ids.add(nid)
                if nnames:
                    var_map.setdefault(key, []).extend(nnames)

            self._cs_chars = chars
            self._cs_var_map = var_map
            self._cs_var_ref_ids = var_ref_ids
            self._cs_draw()
        except Exception as e:
            self._cs_canvas.delete("all")
            self._cs_canvas.create_text(
                10, 10, anchor="nw", text=f"{I18n.instance().t('error')}: {e}",
                fill="red", font=("", 10))

    def _load_char_select(self) -> None:
        """Carga los datos y redibuja la grilla (siempre detecta desde el root actual)."""
        if not self.mugen_root:
            return
        # Force detect all paths from current mugen_root
        self._auto_detect_system_def()
        self._auto_detect_mugenhook()
        self._auto_detect_stage_manager()
        # Always reload character and variation data
        self._load_character_manager()
        self._cm_load_variations()
        self._cm_load_animated()
        # Reintentar los que no tenian foto, por si se han anadido sus ficheros
        self._cs_portraits = {k: v for k, v in self._cs_portraits.items() if v is not None}
        self._refresh_char_select()


# ---------------------------------------------------------------------------
# Arrow image loading for Character Select grid
# ---------------------------------------------------------------------------

_ARROW_DIR = Path(__file__).parent / "assets" / "arrows"


def _load_arrow_imgs() -> dict:
    """Carga las flechas PNG, reduce a 16x16 y genera variantes de color.
    Devuelve dict con PIL.Image objects (no PhotoImage).
    Llamar a _arrow_imgs_to_tk() despues de crear la ventana."""
    names = ("up", "down", "left", "right")
    variants = {"normal": "#333333", "hover": "#00cc00", "disabled": "#cccccc"}
    result: dict[str, dict[str, Image.Image]] = {}
    for name in names:
        p = _ARROW_DIR / f"{name}.png"
        if not p.is_file():
            continue
        try:
            img = Image.open(p).convert("RGBA")
        except Exception:
            continue
        img = img.resize((16, 16), Image.LANCZOS)
        _, _, _, a = img.split()
        result[name] = {}
        for vname, hex_color in variants.items():
            color_img = Image.new("RGBA", (16, 16), hex_color)
            color_img.putalpha(a)
            result[name][vname] = color_img
    return result


def _arrow_imgs_to_tk(pil_dict: dict) -> dict[str, dict[str, tk.PhotoImage]]:
    """Convierte los PIL.Image a PhotoImage de Tkinter (requiere root window)."""
    result: dict[str, dict[str, tk.PhotoImage]] = {}
    for name, variants in pil_dict.items():
        result[name] = {}
        for vname, pil_img in variants.items():
            result[name][vname] = ImageTk.PhotoImage(pil_img)
    return result


def main() -> int:
    root = tk.Tk()
    root.withdraw()  # no mostrarla hasta que tenga su icono
    root.geometry("1000x700")
    root.minsize(820, 560)

    icon_path = _find_app_icon_path()
    _set_window_icon(root, icon_path)
    root.deiconify()
    root.update_idletasks()

    app = App(root)
    root.update_idletasks()
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
