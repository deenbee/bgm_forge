"""Reproductor de audio basado en pygame.mixer.

Soporta:
- Play/Stop basico de archivos .mp3, .ogg, .wav.
- Loop de rango: play_loop_range(path, loopstart, loopend) que reproduce
  desde loopstart hasta loopend y luego hace loop.
- Posicion actual en samples (consultable).
- Callback de progreso (sin threading, polling simple).
- pygame es opcional: si no esta instalado, las funciones devuelven False.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Callable, Optional

try:
    import pygame  # type: ignore
    _PYGAME_OK = True
except ImportError:
    _PYGAME_OK = False


class AudioPlayer:
    """Wrapper simple sobre pygame.mixer.music para play/stop/loop."""

    def __init__(self) -> None:
        self._initialized = False
        self._current: Optional[Path] = None
        self._lock = threading.Lock()
        # Posicion y duracion en segundos (pygame no expone samples directamente)
        self._position_s: float = 0.0
        self._duration_s: float = 0.0
        self._play_started_at: float = 0.0
        self._paused_at: float = 0.0
        self._is_paused: bool = False
        # Loop range
        self._loop_start_s: float = 0.0
        self._loop_end_s: float = 0.0
        self._loop_active: bool = False
        # sample rate (lo pedimos a pygame tras cargar el archivo)
        self._sample_rate: int = 44100

    def _ensure_init(self) -> bool:
        if not _PYGAME_OK:
            return False
        if not self._initialized:
            try:
                pygame.mixer.init()
                self._initialized = True
            except Exception:
                return False
        return True

    def is_available(self) -> bool:
        return _PYGAME_OK

    def is_playing(self) -> bool:
        if not _PYGAME_OK or not self._initialized:
            return False
        try:
            return pygame.mixer.music.get_busy()
        except Exception:
            return False

    def is_paused(self) -> bool:
        return self._is_paused

    def current(self) -> Optional[Path]:
        return self._current

    def get_position_s(self) -> float:
        """Posicion actual de reproduccion en segundos."""
        if self._is_paused:
            return self._paused_at
        if not self.is_playing():
            return 0.0
        elapsed = time.monotonic() - self._play_started_at
        pos = self._position_s + elapsed
        # Si hay loop activo, clamp al rango
        if self._loop_active and pos > self._loop_end_s:
            pos = self._loop_end_s
        return pos

    def get_duration_s(self) -> float:
        return self._duration_s

    def get_sample_rate(self) -> int:
        return self._sample_rate

    def get_position_samples(self) -> int:
        """Posicion actual en samples."""
        return int(self.get_position_s() * self._sample_rate)

    def get_duration_samples(self) -> int:
        """Duracion total en samples."""
        return int(self._duration_s * self._sample_rate)

    def get_loop_start_samples(self) -> int:
        return int(self._loop_start_s * self._sample_rate)

    def get_loop_end_samples(self) -> int:
        return int(self._loop_end_s * self._sample_rate)

    def play(self, path: Path) -> tuple[bool, str]:
        """Inicia reproduccion normal. Devuelve (ok, mensaje)."""
        with self._lock:
            if not _PYGAME_OK:
                return False, "pygame_no_instalado"
            if not self._ensure_init():
                return False, "init_failed"
            if not path.is_file():
                return False, f"file_not_found: {path}"
            try:
                self.stop_internal()
                pygame.mixer.music.load(str(path))
                pygame.mixer.music.play()
                # pygame no expone duracion directamente, la estimamos
                self._duration_s = self._estimate_duration_s(path)
                self._position_s = 0.0
                self._play_started_at = time.monotonic()
                self._is_paused = False
                self._paused_at = 0.0
                self._loop_active = False
                self._loop_start_s = 0.0
                self._loop_end_s = 0.0
                self._current = path
                return True, ""
            except Exception as e:
                return False, f"play_error: {e}"

    def play_loop_range(
        self, path: Path, loopstart_samples: int, loopend_samples: int
    ) -> tuple[bool, str]:
        """Reproduce en loop el rango [loopstart, loopend] (en samples).
        Si loopstart >= loopend, reproduce normal sin loop."""
        with self._lock:
            if not _PYGAME_OK:
                return False, "pygame_no_instalado"
            if not self._ensure_init():
                return False, "init_failed"
            if not path.is_file():
                return False, f"file_not_found: {path}"
            try:
                self.stop_internal()
                # Si loopstart/loopend son invalidos, reproducir normal
                if loopstart_samples < 0:
                    loopstart_samples = 0
                if loopend_samples <= loopstart_samples:
                    # Loop deshabilitado, reproduccion normal
                    pygame.mixer.music.load(str(path))
                    pygame.mixer.music.play()
                    self._loop_active = False
                    self._loop_start_s = 0.0
                    self._loop_end_s = 0.0
                else:
                    # Pygame no soporta loop range nativo de forma fiable con .mp3.
                    # Usamos play() normal y un timer que cuando llegue a loop_end
                    # reinicie la reproduccion desde loop_start manualmente.
                    # Para .ogg .wav .mp3 esto da un loop natural con un click
                    # audible; para .ogg es mucho mejor.
                    pygame.mixer.music.load(str(path))
                    self._duration_s = self._estimate_duration_s(path)
                    # Asegurar que sample_rate es correcto tras cargar
                    if self._sample_rate <= 0:
                        self._sample_rate = 44100
                    # Calcular offsets en segundos
                    self._loop_start_s = loopstart_samples / self._sample_rate
                    self._loop_end_s = min(
                        loopend_samples / self._sample_rate,
                        self._duration_s,
                    )
                    # Iniciar desde loopstart
                    if self._loop_start_s > 0:
                        try:
                            pygame.mixer.music.play(start=self._loop_start_s)
                        except TypeError:
                            pygame.mixer.music.play()
                    else:
                        pygame.mixer.music.play()
                    self._loop_active = True
                    self._position_s = self._loop_start_s
                    self._play_started_at = time.monotonic() - self._loop_start_s
                self._is_paused = False
                self._paused_at = 0.0
                self._current = path
                return True, ""
            except Exception as e:
                return False, f"play_error: {e}"

    def _estimate_duration_s(self, path: Path) -> float:
        """Estima la duracion del archivo. Para .ogg usa pygame, para .mp3
        usa mutagen si esta disponible, si no devuelve un valor estimado."""
        # Intentar con pygame.sndarray (no soportado en pygame.mixer)
        # Fallback: usar mutagen si esta disponible
        try:
            import mutagen  # type: ignore
            from mutagen.oggvorbis import OggVorbis  # type: ignore
            from mutagen.mp3 import MP3  # type: ignore
            from mutagen.wave import WAVE  # type: ignore
            if path.suffix.lower() == ".ogg":
                m = OggVorbis(str(path))
            elif path.suffix.lower() == ".mp3":
                m = MP3(str(path))
            elif path.suffix.lower() == ".wav":
                m = WAVE(str(path))
            else:
                return 0.0
            self._sample_rate = m.info.sample_rate
            return float(m.info.length)
        except ImportError:
            # mutagen no disponible, intentar con pygame
            return self._estimate_with_pygame(path)
        except Exception:
            return 0.0

    def _estimate_with_pygame(self, path: Path) -> float:
        """Estima duracion cargando con pygame.Sound (no mixer)."""
        if not _PYGAME_OK or not self._initialized:
            return 0.0
        try:
            snd = pygame.Sound(str(path))
            length_s = snd.get_length()
            # pygame.Sound no expone sample_rate directamente;
            # el mixer fue inicializado con un sample rate por defecto.
            # Usamos el sample rate del mixer o 44100 por defecto.
            try:
                mixer_init = pygame.mixer.get_init()
                if mixer_init:
                    self._sample_rate = mixer_init[0]  # frequency
            except Exception:
                pass
            return length_s
        except Exception:
            return 0.0

    def check_loop_reset(self) -> bool:
        """Si hay loop activo y se llego a loop_end, rebobina a loop_start.
        Devuelve True si se reinicio."""
        if not self._loop_active:
            return False
        if not self.is_playing():
            return False
        pos = self.get_position_s()
        if pos >= self._loop_end_s:
            # Reiniciar desde loop_start
            try:
                pygame.mixer.music.play(start=self._loop_start_s)
                self._play_started_at = time.monotonic() - self._loop_start_s
                return True
            except Exception:
                return False
        return False

    def stop(self) -> None:
        with self._lock:
            self.stop_internal()

    def seek_s(self, position_s: float) -> None:
        """Salta a la posicion dada en segundos.
        Si hay un loop activo y la posicion esta fuera del rango, se ajusta."""
        with self._lock:
            if not _PYGAME_OK or not self._initialized or not self._current:
                return
            # Si hay loop, ajustar
            if self._loop_active and position_s > self._loop_end_s:
                position_s = self._loop_end_s
            if self._loop_active and position_s < self._loop_start_s:
                position_s = self._loop_start_s
            try:
                pygame.mixer.music.play(start=position_s)
                self._position_s = position_s
                self._play_started_at = time.monotonic() - position_s
                self._is_paused = False
            except TypeError:
                # play() sin start en versiones viejas
                pygame.mixer.music.play()
            except Exception:
                pass

    def seek_samples(self, position_samples: int) -> None:
        """Salta a la posicion en samples."""
        self.seek_s(position_samples / max(self._sample_rate, 1))

    def stop_internal(self) -> None:
        if not _PYGAME_OK or not self._initialized:
            return
        try:
            pygame.mixer.music.stop()
        except Exception:
            pass
        self._current = None
        self._loop_active = False
        self._position_s = 0.0
        self._is_paused = False

    def toggle(self, path: Path) -> tuple[bool, str]:
        """Si el mismo archivo esta sonando, lo para. Si no, lo reproduce."""
        if self._current == path and self.is_playing():
            self.stop()
            return False, "stopped"
        self.stop()
        return self.play(path)

    def shutdown(self) -> None:
        if _PYGAME_OK and self._initialized:
            try:
                pygame.mixer.quit()
            except Exception:
                pass
            self._initialized = False


def format_time_s(seconds: float) -> str:
    """Formatea segundos a mm:ss.cs (centésimas). Si > 99min, formato h:mm:ss."""
    if seconds < 0:
        seconds = 0
    total_cs = int(seconds * 100)
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    m = (total_s // 60) % 60
    h = total_s // 3600
    if h > 0:
        return f"{h}:{m:02d}:{s:02d}.{cs:02d}"
    return f"{m:02d}:{s:02d}.{cs:02d}"
