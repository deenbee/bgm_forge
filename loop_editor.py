"""Editor visual de loop (waveform + barras arrastrables) para banco de sonidos."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Optional

import numpy as np
import pygame
import soundfile as sf
import tkinter as tk
from tkinter import filedialog, messagebox

import matplotlib
matplotlib.use("TkAgg")
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure
from matplotlib.transforms import blended_transform_factory


class LoopEditor(tk.Toplevel):
    """Editor visual de loopstart/loopend con waveform y reproduccion exacta por muestra."""

    def __init__(
        self,
        parent: tk.Misc,
        bank_entry,
        bank,
        bank_save_callback,
        mugen_root: Optional[Path] = None,
    ) -> None:
        super().__init__(parent)
        self.transient(parent)
        self.grab_set()
        self.resizable(True, True)
        from i18n import I18n
        self.title(I18n.instance().t("loop_editor_title"))
        self.geometry("1280x720")

        self.bank_entry = bank_entry
        self.bank = bank
        self._bank_save = bank_save_callback
        self.mugen_root = mugen_root

        # Datos de audio
        self.file_path: Optional[Path] = None
        self.audio_data: Optional[np.ndarray] = None  # array original (mono o stereo)
        self.audio_data_mono: Optional[np.ndarray] = None
        self.sample_rate: int = 0
        self.total_samples: int = 0
        self.loop_start_val: int = 0
        self.loop_end_val: int = 0
        self._orig_start: int = 0
        self._orig_end: int = 0
        self._playhead_pos: int = 0

        # Control de reproduccion
        self.is_playing = False
        self.playback_thread: Optional[threading.Thread] = None

        self._build_ui()
        self.update()
        self._load_from_entry()
        self._try_load_audio()

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        from i18n import I18n
        t = I18n.instance()
        # Panel superior
        control = tk.Frame(self)
        control.pack(side=tk.TOP, fill=tk.X, padx=10, pady=10)



        self.lbl_start = tk.Label(control, text=t.t("loop_editor_ls", "0"))
        self.lbl_start.pack(side=tk.LEFT, padx=10)

        self.lbl_end = tk.Label(control, text=t.t("loop_editor_le", "0"))
        self.lbl_end.pack(side=tk.LEFT, padx=10)

        self.lbl_info = tk.Label(control, text="", foreground="gray")
        self.lbl_info.pack(side=tk.LEFT, padx=10)

        # Boton guardar/cerrar
        ttk = __import__("tkinter.ttk", fromlist=["Button", "Scrollbar"])
        self.btn_save = ttk.Button(control, text=t.t("loop_editor_save_close"), command=self._save_and_close)
        self.btn_save.pack(side=tk.RIGHT, padx=5)

        # Barra inferior: scrollbar horizontal + botones zoom
        # (se empaqueta ANTES que chart_frame para que nunca se oculte si la ventana es pequeña)
        bottom = ttk.Frame(self)
        bottom.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=10)
        grip = tk.Canvas(bottom, width=16, height=16, highlightthickness=0,
                         cursor="bottom_right_corner", bd=0)
        grip.create_polygon(16, 0, 16, 16, 0, 16, fill="red", outline="")
        grip.pack(side=tk.RIGHT)
        grip.bind("<Button-1>", self._grip_press)
        grip.bind("<B1-Motion>", self._grip_drag)
        self.vol_frame = ttk.Frame(bottom)
        self.vol_frame.pack(side=tk.RIGHT, padx=(15, 0))
        ttk.Label(self.vol_frame, text="\U0001F50A").pack(side=tk.LEFT)
        self.vol_slider = ttk.Scale(self.vol_frame, from_=0.0, to=1.0, value=0.5,
                                    orient="horizontal", length=260,
                                    command=self._on_volume_change)
        self.vol_slider.pack(side=tk.LEFT, padx=5)

        self.btn_stop = tk.Button(bottom, text=t.t("loop_editor_stop"),
                                  command=self.stop_loop_test)
        self.btn_stop.pack(side=tk.RIGHT, padx=(2, 10))

        self.btn_play = tk.Button(bottom, text=t.t("loop_editor_play"),
                                  command=self.start_loop_test)
        self.btn_play.pack(side=tk.RIGHT, padx=2)
        self._update_play_buttons()

        self.btn_zoomin_b = ttk.Button(bottom, text="\U0001F50D+",
                                       command=lambda: self._zoom_at(0.75), width=4)
        self.btn_zoomin_b.pack(side=tk.RIGHT, padx=2)
        self.btn_zoomout_b = ttk.Button(bottom, text="\U0001F50D\u2212",
                                        command=lambda: self._zoom_at(1.33), width=4)
        self.btn_zoomout_b.pack(side=tk.RIGHT, padx=2)
        self.btn_fit_b = ttk.Button(bottom, text=t.t("loop_editor_fit"), command=self._zoom_fit, width=4)
        self.btn_fit_b.pack(side=tk.RIGHT, padx=2)
        self.scrollbar = ttk.Scrollbar(bottom, orient="horizontal", command=self._on_scroll)
        self.scrollbar.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 5))

        # Matplotlib figure
        chart_frame = tk.Frame(self)
        chart_frame.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=10, pady=10)

        from i18n import I18n
        _t = I18n.instance()
        self.fig = Figure(figsize=(12, 6), dpi=100)
        self.fig.subplots_adjust(left=0.06, right=0.98, top=0.90, bottom=0.12)
        self.ax = self.fig.add_subplot(111)
        self.ax.set_title(_t.t("loop_editor_title_chart"))
        self.ax.set_xlabel(_t.t("loop_editor_xlabel"))
        self.ax.set_ylabel(_t.t("loop_editor_ylabel"))

        self.canvas = FigureCanvasTkAgg(self.fig, master=chart_frame)
        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)
        self.canvas.get_tk_widget().bind("<MouseWheel>", self._on_mousewheel)
        self.canvas.get_tk_widget().bind("<Button-4>", self._on_mousewheel_linux_up)
        self.canvas.get_tk_widget().bind("<Button-5>", self._on_mousewheel_linux_down)

        self.line_start: Optional[matplotlib.lines.Line2D] = None
        self.line_end: Optional[matplotlib.lines.Line2D] = None
        self.handle_start: Optional[matplotlib.lines.Line2D] = None
        self.handle_end: Optional[matplotlib.lines.Line2D] = None
        self.handle_play: Optional[matplotlib.lines.Line2D] = None
        self.playhead: Optional[matplotlib.lines.Line2D] = None
        self._reg_left: Optional[matplotlib.patches.Rectangle] = None
        self._reg_mid: Optional[matplotlib.patches.Rectangle] = None
        self._reg_right: Optional[matplotlib.patches.Rectangle] = None
        self._wf_left: Optional[matplotlib.lines.Line2D] = None
        self._wf_mid: Optional[matplotlib.lines.Line2D] = None
        self._wf_right: Optional[matplotlib.lines.Line2D] = None
        self.play_start_time: float = 0.0
        self.active_line: Optional[str] = None
        self.preview_volume: float = 0.5
        self._active_sound = None
        self._playhead_start_offset: int = 0

        # Atajo para cerrar con Escape
        self.bind("<Escape>", lambda e: self._save_and_close())
        # Space para Play/Stop
        self.bind("<space>", lambda e: self._toggle_play())
        self.bind("<Map>", self._on_first_map)
        self.protocol("WM_DELETE_WINDOW", self._save_and_close)

    def _on_volume_change(self, val) -> None:
        try:
            self.preview_volume = float(val)
            if hasattr(self, '_active_sound') and self._active_sound:
                self._active_sound.set_volume(self.preview_volume)
        except ValueError:
            pass

    # ------------------------------------------------------------------
    # Carga de datos
    # ------------------------------------------------------------------

    def _load_from_entry(self) -> None:
        ls = self.bank_entry.loopstart.strip()
        le = self.bank_entry.loopend.strip()
        try:
            self.loop_start_val = int(ls) if ls else 0
        except ValueError:
            self.loop_start_val = 0
        try:
            self.loop_end_val = int(le) if le else 0
        except ValueError:
            self.loop_end_val = 0
        # -1 significa fin de archivo; se resuelve al cargar el audio

    def _try_load_audio(self) -> None:
        path_str = self.bank_entry.path
        if not path_str:
            return
        # Resolver ruta
        p = Path(path_str)
        if not p.is_file() and self.mugen_root:
            p = self.mugen_root / path_str
        if not p.is_file():
            from i18n import I18n
            self.lbl_info.configure(text=I18n.instance().t("loop_editor_audio_not_found"), foreground="red")
            return
        self._load_audio_file(p)

    def _load_audio_file(self, path: Path) -> None:
        try:
            data, sr = sf.read(str(path))
        except Exception as e:
            from i18n import I18n
            _t = I18n.instance()
            messagebox.showerror(_t.t("loop_editor_load_error"), _t.t("loop_editor_load_error_msg", str(e)), parent=self)
            return

        self.file_path = path
        self.audio_data = data
        self.sample_rate = sr
        self.total_samples = len(data)

        # Promediar a mono para visualizacion rapida
        if len(data.shape) > 1:
            self.audio_data_mono = np.mean(data, axis=1)
        else:
            self.audio_data_mono = data

        # Loopstart/loopend por defecto si estan en 0
        if self.loop_start_val == 0 and self.loop_end_val == 0:
            self.loop_start_val = int(self.total_samples * 0.2)
            self.loop_end_val = int(self.total_samples * 0.8)
        elif self.loop_end_val == -1:
            self.loop_end_val = self.total_samples - 1
        self._orig_start = self.loop_start_val
        self._orig_end = self.loop_end_val
        self._playhead_pos = self.loop_start_val

        from i18n import I18n
        self.lbl_info.configure(
            text=I18n.instance().t("loop_editor_info", path.name, str(sr), f"{self.total_samples:,}"),
            foreground="gray",
        )
        self._update_labels()
        self.draw_waveform()

    def _on_first_map(self, event=None) -> None:
        """Re-dibuja el canvas cuando la ventana se muestra por primera vez."""
        try:
            self.fig.tight_layout()
            self.canvas.draw_idle()
        except Exception:
            pass
        self.unbind("<Map>")

    # ------------------------------------------------------------------
    # Waveform
    # ------------------------------------------------------------------

    def draw_waveform(self) -> None:
        from i18n import I18n
        _t = I18n.instance()
        self.ax.clear()
        self._draw_regions()
        self._draw_waveform_line()
        self.ax.set_xlim(0, self.total_samples)
        self.ax.set_ylim(-1.1, 1.1)
        
        self.ax.set_title(_t.t("loop_editor_title_chart"))
        self.ax.set_xlabel(_t.t("loop_editor_xlabel"))
        self.ax.set_ylabel(_t.t("loop_editor_ylabel"))
        
        self._redraw_waveform_line()

        self.line_start = self.ax.axvline(
            x=self.loop_start_val, color="green", linestyle="--", linewidth=2,
        )
        self.line_end = self.ax.axvline(
            x=self.loop_end_val, color="red", linestyle="--", linewidth=2,
        )

        trans = blended_transform_factory(self.ax.transData, self.ax.transAxes)
        self.handle_start = self.ax.plot(
            self.loop_start_val, 0.94, marker="s", color="green", markersize=10,
            transform=trans, picker=5, clip_on=True,
        )[0]
        self.handle_end = self.ax.plot(
            self.loop_end_val, 0.06, marker="s", color="red", markersize=10,
            transform=trans, picker=5, clip_on=True,
        )[0]

        self.playhead = self.ax.axvline(
            x=self._playhead_pos, color="dodgerblue", linestyle="-", linewidth=1.5, zorder=2,
        )
        self.handle_play = self.ax.plot(
            self._playhead_pos, 0.83, marker="s", color="dodgerblue", markersize=10,
            transform=trans, picker=5, clip_on=True,
        )[0]

        self.ax.text(self.loop_start_val, 0.95, f"{self.loop_start_val:,}",
                     color="green", ha="center", fontsize=8,
                     transform=self.ax.get_xaxis_transform(), clip_on=True)
        self.ax.text(self.loop_end_val, 0.95, f"{self.loop_end_val:,}",
                     color="red", ha="center", fontsize=8,
                     transform=self.ax.get_xaxis_transform(), clip_on=True)

        self.canvas.draw()
        self.canvas.mpl_connect("button_press_event", self._on_press)
        self.canvas.mpl_connect("motion_notify_event", self._on_motion)
        self.canvas.mpl_connect("button_release_event", self._on_release)
        self.canvas.mpl_connect("pick_event", self._on_pick)

    def _draw_regions(self) -> None:
        """Dibuja rectangulos de color (axvspan) detras del waveform."""
        total = self.total_samples
        ls = self.loop_start_val
        le = self.loop_end_val
        self._reg_left = self.ax.axvspan(0, ls, color="#666666", alpha=0.15, zorder=0)
        self._reg_mid = self.ax.axvspan(ls, le, color="royalblue", alpha=0.25, zorder=0)
        self._reg_right = self.ax.axvspan(le, total, color="#666666", alpha=0.15, zorder=0)

    def _draw_waveform_line(self) -> None:
        """Inicializa las lineas del waveform (izq, medio, der) vacias."""
        self._wf_left = self.ax.plot(
            [], [], color="#999999", alpha=0.85, linewidth=1.0, zorder=1
        )[0]
        self._wf_mid = self.ax.plot(
            [], [], color="royalblue", alpha=1.0, linewidth=1.0, zorder=1
        )[0]
        self._wf_right = self.ax.plot(
            [], [], color="#999999", alpha=0.85, linewidth=1.0, zorder=1
        )[0]

    def _redraw_waveform_line(self) -> None:
        """Redibuja las lineas del waveform con resolucion adaptativa al zoom y coloreo."""
        if self._wf_left is None or self.audio_data_mono is None:
            return
        mono = self.audio_data_mono
        total = self.total_samples
        xmin, xmax = self.ax.get_xlim()
        
        start = max(0, int(xmin))
        end = min(total, int(xmax) + 1)
        if end - start < 2:
            return
            
        visible = end - start
        num_pixels = 3000
        
        if visible <= num_pixels:
            x_data = np.arange(start, end)
            y_data = mono[x_data]
        else:
            chunk_size = visible // num_pixels
            length = (visible // chunk_size) * chunk_size
            if length == 0:
                return
                
            data_slice = mono[start:start+length]
            reshaped = data_slice.reshape(-1, chunk_size)
            
            mins = reshaped.min(axis=1)
            maxs = reshaped.max(axis=1)
            
            x_chunks = np.arange(start, start + length, chunk_size)
            
            x_data = np.empty(mins.size * 2, dtype=x_chunks.dtype)
            x_data[0::2] = x_chunks
            x_data[1::2] = x_chunks
            
            y_data = np.empty(mins.size * 2, dtype=mins.dtype)
            y_data[0::2] = mins
            y_data[1::2] = maxs

        ls = self.loop_start_val
        le = self.loop_end_val

        # Dividir los datos en 3 segmentos para pintarlos de colores distintos
        mask_left = x_data <= ls
        mask_mid = (x_data >= ls) & (x_data <= le)
        mask_right = x_data >= le

        self._wf_left.set_data(x_data[mask_left], y_data[mask_left])
        self._wf_mid.set_data(x_data[mask_mid], y_data[mask_mid])
        self._wf_right.set_data(x_data[mask_right], y_data[mask_right])

    def _on_mousewheel(self, event) -> None:
        """Zoom in/out centrado en la barra azul del playhead (solo en stop)."""
        if self.is_playing:
            return
        factor = 0.85 if event.delta > 0 else 1.18
        xmin, xmax = self.ax.get_xlim()
        width = xmax - xmin
        new_width = max(200, min(self.total_samples, width * factor))
        center = self._playhead_pos
        ratio = new_width / width
        new_xmin = center - (center - xmin) * ratio
        new_xmin = max(0, min(new_xmin, self.total_samples - new_width))
        self.ax.set_xlim(new_xmin, new_xmin + new_width)
        self._redraw_waveform_line()
        self._update_scrollbar()
        self.canvas.draw_idle()

    def _on_mousewheel_linux_up(self, event) -> None:
        """Linux scroll up: simular delta positivo."""
        class _E: pass
        e = _E()
        e.delta = 120
        self._on_mousewheel(e)

    def _on_mousewheel_linux_down(self, event) -> None:
        """Linux scroll down: simular delta negativo."""
        class _E: pass
        e = _E()
        e.delta = -120
        self._on_mousewheel(e)

    def _zoom_at(self, factor: float) -> None:
        """Zoom in (factor<1) o out (factor>1) centrado en el playhead (solo en stop)."""
        if self.is_playing:
            return
        xmin, xmax = self.ax.get_xlim()
        width = xmax - xmin
        new_width = max(200, min(self.total_samples, width * factor))
        center = self._playhead_pos
        new_xmin = center - new_width / 2
        new_xmin = max(0, min(new_xmin, self.total_samples - new_width))
        self.ax.set_xlim(new_xmin, new_xmin + new_width)
        self._redraw_waveform_line()
        self._update_scrollbar()
        self.canvas.draw_idle()

    def _zoom_fit(self) -> None:
        """Vista completa (solo en stop)."""
        if self.is_playing:
            return
        self.ax.set_xlim(0, self.total_samples)
        self._redraw_waveform_line()
        self._update_scrollbar()
        self.canvas.draw_idle()

    def _grip_press(self, event) -> None:
        self._grip_x = event.x_root
        self._grip_y = event.y_root
        self._grip_w = self.winfo_width()
        self._grip_h = self.winfo_height()

    def _grip_drag(self, event) -> None:
        dx = event.x_root - self._grip_x
        dy = event.y_root - self._grip_y
        new_w = max(400, self._grip_w + dx)
        new_h = max(200, self._grip_h + dy)
        self.geometry(f"{new_w}x{new_h}")

    def _on_scroll(self, *args) -> None:
        """Mueve la vista al arrastrar el scrollbar."""
        xmin, xmax = self.ax.get_xlim()
        view = xmax - xmin
        if args[0] == "moveto":
            frac = float(args[1])
            new_min = frac * (self.total_samples - view)
        elif args[0] == "scroll":
            direction = -1 if args[1] == "1" else 1
            new_min = xmin + direction * view * 0.15
        else:
            return
        new_min = max(0, min(new_min, self.total_samples - view))
        self.ax.set_xlim(new_min, new_min + view)
        self._redraw_waveform_line()
        self.canvas.draw_idle()

    def _update_scrollbar(self) -> None:
        """Sincroniza el scrollbar con el xlim actual."""
        xmin, xmax = self.ax.get_xlim()
        view = xmax - xmin
        total = self.total_samples
        if total <= 0:
            return
        if view >= total:
            self.scrollbar.set(0, 1)
            return
        lo = xmin / (total - view)
        hi = (xmin + view) / total
        self.scrollbar.set(lo, hi)

    def _update_waveform_colors(self) -> None:
        """Recalcula las regiones de color segun loopstart/loopend."""
        total = self.total_samples
        ls = self.loop_start_val
        le = self.loop_end_val
        for reg, xmin, w in [(self._reg_left, 0, ls),
                              (self._reg_mid, ls, le - ls),
                              (self._reg_right, le, total - le)]:
            if reg is None:
                continue
            w = max(0, w)
            if xmin >= total or w <= 0:
                reg.set_visible(False)
            else:
                reg.set_x(xmin)
                reg.set_width(w)
                reg.set_visible(True)

    # ------------------------------------------------------------------
    # Arrastre de barras
    # ------------------------------------------------------------------

    def _on_press(self, event) -> None:
        """El arrastre solo se inicia desde los handles (pick_event)."""
        pass

    def _on_pick(self, event) -> None:
        """Detecta click en los handles cuadrados de las barras."""
        if self.is_playing:
            return
        if event.mouseevent.xdata is None:
            return
        if event.artist == self.handle_start:
            self.active_line = "start"
        elif event.artist == self.handle_end:
            self.active_line = "end"
        elif event.artist == self.handle_play:
            self.active_line = "playhead"

    def _on_motion(self, event) -> None:
        if self.active_line is None or event.xdata is None:
            return
        new_val = int(np.clip(event.xdata, 0, self.total_samples))
        if self.active_line == "start" and new_val < self.loop_end_val:
            self.loop_start_val = new_val
            if self.line_start:
                self.line_start.set_xdata([new_val])
            if self.handle_start:
                self.handle_start.set_xdata([new_val])
            # La azul no puede quedar a la izquierda de la verde
            if self._playhead_pos < new_val:
                self._playhead_pos = new_val
                if self.playhead:
                    self.playhead.set_xdata([new_val])
                if self.handle_play:
                    self.handle_play.set_xdata([new_val])
        elif self.active_line == "end" and new_val > self.loop_start_val:
            self.loop_end_val = new_val
            if self.line_end:
                self.line_end.set_xdata([new_val])
            if self.handle_end:
                self.handle_end.set_xdata([new_val])
            # La azul no puede quedar a la derecha de la roja
            if self._playhead_pos > new_val:
                self._playhead_pos = new_val
                if self.playhead:
                    self.playhead.set_xdata([new_val])
                if self.handle_play:
                    self.handle_play.set_xdata([new_val])
        elif self.active_line == "playhead" and not self.is_playing:
            new_val = int(np.clip(new_val, self.loop_start_val, self.loop_end_val))
            self._playhead_pos = new_val
            if self.playhead:
                self.playhead.set_xdata([new_val])
            if self.handle_play:
                self.handle_play.set_xdata([new_val])
        self._update_labels()
        self._update_annotations()
        self._update_waveform_colors()
        self._redraw_waveform_line()
        self.canvas.draw_idle()

    def _on_release(self, event) -> None:
        self.active_line = None

    def _update_labels(self) -> None:
        from i18n import I18n
        _t = I18n.instance()
        self.lbl_start.configure(text=_t.t("loop_editor_ls", f"{self.loop_start_val:,}"))
        self.lbl_end.configure(text=_t.t("loop_editor_le", f"{self.loop_end_val:,}"))

    def _update_annotations(self) -> None:
        if not self.ax:
            return
        for txt in self.ax.texts:
            txt.remove()
        trans = blended_transform_factory(self.ax.transData, self.ax.transAxes)
        self.ax.text(self.loop_start_val, 0.95, f"{self.loop_start_val:,}",
                     color="green", ha="center", fontsize=8,
                     transform=self.ax.get_xaxis_transform(), clip_on=True)
        self.ax.text(self.loop_end_val, 0.95, f"{self.loop_end_val:,}",
                     color="red", ha="center", fontsize=8,
                     transform=self.ax.get_xaxis_transform(), clip_on=True)
        # Handles (solo posicion X, Y fijo en axes coords)
        if self.handle_start:
            self.handle_start.set_xdata([self.loop_start_val])
        if self.handle_end:
            self.handle_end.set_xdata([self.loop_end_val])
        if self.handle_play:
            self.handle_play.set_xdata([self._playhead_pos])

    def _update_playhead(self) -> None:
        if not self.is_playing or self.playhead is None:
            return
        elapsed = time.perf_counter() - self.play_start_time
        loop_len = self.loop_end_val - self.loop_start_val
        if loop_len > 0:
            pos_in_loop = int((elapsed * self.sample_rate + self._playhead_start_offset) % loop_len)
            abs_pos = self.loop_start_val + pos_in_loop
            self._playhead_pos = abs_pos
            self.playhead.set_xdata([abs_pos])
            if self.handle_play:
                self.handle_play.set_xdata([abs_pos])
            self.canvas.draw_idle()
        self.after(50, self._update_playhead)

    # ------------------------------------------------------------------
    # Reproduccion (exacta por muestra)
    # ------------------------------------------------------------------

    def _update_play_buttons(self) -> None:
        """Colorea los botones Play/Stop y la barra azul segun el estado."""
        if self.is_playing:
            self.btn_play.configure(bg="SystemButtonFace", fg="black")
            self.btn_stop.configure(bg="red", fg="white")
            play_color = "deepskyblue"
        else:
            self.btn_play.configure(bg="green", fg="white")
            self.btn_stop.configure(bg="SystemButtonFace", fg="black")
            play_color = "dodgerblue"
        ph = getattr(self, 'playhead', None)
        hp = getattr(self, 'handle_play', None)
        if ph:
            ph.set_color(play_color)
        if hp:
            hp.set_color(play_color)
        try:
            self.canvas.draw_idle()
        except Exception:
            pass

    def _toggle_play(self) -> None:
        if self.is_playing:
            self.stop_loop_test()
        else:
            self.start_loop_test()

    def start_loop_test(self) -> None:
        if self.audio_data is None:
            from i18n import I18n
            _t = I18n.instance()
            messagebox.showwarning(_t.t("loop_editor_no_audio"), _t.t("loop_editor_no_audio_msg"), parent=self)
            return
        if self.is_playing:
            self.stop_loop_test()

        # Asegurar mixer iniciado con el sample rate y canales correctos
        channels = 2 if len(self.audio_data.shape) > 1 else 1
        is_init = pygame.mixer.get_init()
        if is_init and (is_init[0] != self.sample_rate or is_init[2] != channels):
            pygame.mixer.quit()
        if not pygame.mixer.get_init():
            pygame.mixer.init(frequency=self.sample_rate, size=-16, channels=channels, buffer=4096)

        if self._playhead_pos < self.loop_start_val or self._playhead_pos >= self.loop_end_val:
            self._playhead_pos = self.loop_start_val
            
        self._playhead_start_offset = self._playhead_pos - self.loop_start_val

        self.is_playing = True
        self.play_start_time = time.perf_counter()
        self.playback_thread = threading.Thread(target=self._play_worker, daemon=True)
        self.playback_thread.start()
        # Iniciar actualizacion del playhead
        self._update_playhead()
        self._update_play_buttons()

    def _play_worker(self) -> None:
        # Asegurar mixer listo con el sample rate y canales correctos
        channels = 2 if len(self.audio_data.shape) > 1 else 1
        is_init = pygame.mixer.get_init()
        if is_init and (is_init[0] != self.sample_rate or is_init[2] != channels):
            pygame.mixer.quit()
        if not pygame.mixer.get_init():
            pygame.mixer.init(frequency=self.sample_rate, size=-16, channels=channels, buffer=4096)
        # Detener cualquier sonido previo
        pygame.mixer.stop()

        # Recortar seccion del loop exacta por muestra
        loop_section = self.audio_data[self.loop_start_val:self.loop_end_val]
        if len(loop_section) == 0:
            self.is_playing = False
            return

        if self._playhead_start_offset > 0 and self._playhead_start_offset < len(loop_section):
            part1 = loop_section[self._playhead_start_offset:]
            part2 = loop_section[:self._playhead_start_offset]
            loop_section = np.concatenate((part1, part2))

        # Convertir a int16 para pygame
        if loop_section.dtype == np.float32 or loop_section.dtype == np.float64:
            loop_section = (loop_section * 32767).astype(np.int16)

        channels = 2 if len(loop_section.shape) > 1 else 1
        try:
            snd = pygame.mixer.Sound(buffer=loop_section)
        except Exception:
            self.is_playing = False
            return

        self._active_sound = snd
        self._active_sound.set_volume(self.preview_volume)

        # Reproducir infinitamente a nivel de motor C (gapless)
        snd.play(loops=-1)
        
        # Ajustamos el timer visual para que parta exacto con el inicio del audio
        self.play_start_time = time.perf_counter()

        while self.is_playing:
            pygame.time.wait(50)

    def stop_loop_test(self) -> None:
        self.is_playing = False
        try:
            pygame.mixer.stop()
        except Exception:
            pass
        self._update_play_buttons()

    # ------------------------------------------------------------------
    # Guardar
    # ------------------------------------------------------------------

    def _save_and_close(self) -> None:
        # Verificar si hubo cambios
        changed = (self.loop_start_val != self._orig_start or
                   self.loop_end_val != self._orig_end)
        if changed:
            from i18n import I18n
            t = I18n.instance()
            if not messagebox.askyesno(
                t.t("app_title"),
                t.t("loop_editor_confirm_apply"),
                parent=self,
            ):
                self.destroy()
                return
        # Guardar en el entry del banco
        self.bank_entry.loopstart = str(self.loop_start_val)
        # Si loopend esta al final del audio, guardar como -1 (EOF)
        if self.total_samples > 0 and self.loop_end_val >= self.total_samples - 1:
            self.bank_entry.loopend = "-1"
        else:
            self.bank_entry.loopend = str(self.loop_end_val)
        self._bank_save()
        self.destroy()
