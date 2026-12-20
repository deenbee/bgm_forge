"""Lectura/escritura de metadatos estandar de ficheros de audio (mp3/ogg).

MP3 -> ID3v2 (TIT2/TPE1/TALB/TCON/TDRC+TYER/TRCK/COMM + frames TXXX).
OGG -> Vorbis comments (title/artist/album/genre/date/tracknumber/comment
       + cualquier otro comentario libre, equivalente a TXXX).
WAV -> no soportado (se informa como tal).

Requiere `mutagen` (opcional, igual que en audio_player.py). Si no esta
instalado, las funciones devuelven el flag correspondiente para que la UI
muestre un aviso en lugar de fallar.
"""

from __future__ import annotations

from pathlib import Path


META_FIELDS = ("title", "artist", "album", "genre", "year", "track", "comment")

# Claves vorbis que ya estan mapeadas a META_FIELDS (resto = extras/TXXX)
_STANDARD_VORBIS = {
    "title", "artist", "album", "genre", "date",
    "tracknumber", "comment",
}


def empty_tags() -> dict[str, str]:
    return {k: "" for k in META_FIELDS}


def is_supported(path: Path) -> bool:
    return path.suffix.lower() in (".mp3", ".ogg")


def has_tags(path: Path) -> bool | None:
    """Indica si el fichero trae algun metadato (estandar o extra).

    Devuelve True/False, o None si no se puede saber (formato no
    soportado, mutagen ausente o error de lectura). Hace una sola
    apertura del fichero para no penalizar el refresco de la tabla.
    """
    suffix = path.suffix.lower()
    if suffix not in (".mp3", ".ogg"):
        return None
    try:
        import mutagen  # noqa: F401
    except ImportError:
        return None
    try:
        if suffix == ".mp3":
            from mutagen.id3 import ID3, ID3NoHeaderError

            try:
                audio = ID3(str(path))
            except ID3NoHeaderError:
                return False
            for fid in ("TIT2", "TPE1", "TALB", "TCON", "TDRC", "TYER", "TRCK"):
                if fid in audio:
                    try:
                        if audio[fid].text and str(audio[fid].text[0]).strip():
                            return True
                    except (AttributeError, IndexError):
                        continue
            for key in audio.keys():
                if key.startswith("COMM"):
                    try:
                        if audio[key].text and str(audio[key].text[0]).strip():
                            return True
                    except (AttributeError, IndexError):
                        continue
                if key.startswith("TXXX"):
                    return True
            return False
        else:  # .ogg
            from mutagen.oggvorbis import OggVorbis

            audio = OggVorbis(str(path))
            for key in audio.keys():
                try:
                    if any(str(v).strip() for v in audio[key]):
                        return True
                except (AttributeError, TypeError):
                    continue
            return False
    except Exception:
        return None


def read_tags(path: Path) -> tuple[dict[str, str], str | None]:
    """Devuelve (tags, error). error es None si OK, o clave de mensaje si fallo."""
    tags = empty_tags()
    suffix = path.suffix.lower()
    if suffix not in (".mp3", ".ogg"):
        return tags, "unsupported"
    try:
        import mutagen  # noqa: F401
    except ImportError:
        return tags, "no_mutagen"
    try:
        if suffix == ".mp3":
            from mutagen.id3 import ID3, ID3NoHeaderError

            try:
                audio = ID3(str(path))
            except ID3NoHeaderError:
                return tags, None
            def _text(frame_id: str) -> str:
                if frame_id in audio:
                    try:
                        vals = audio[frame_id].text
                        if vals:
                            return str(vals[0]).strip()
                    except (AttributeError, IndexError):
                        pass
                return ""
            tags["title"] = _text("TIT2")
            tags["artist"] = _text("TPE1")
            tags["album"] = _text("TALB")
            tags["genre"] = _text("TCON")
            year = _text("TDRC") or _text("TYER")
            tags["year"] = year.split("-")[0].strip() if year else ""
            track = _text("TRCK")
            tags["track"] = track.split("/")[0].strip() if track else ""
            # Comentario: primer frame COMM
            comment = ""
            for key in audio.keys():
                if key.startswith("COMM"):
                    try:
                        vals = audio[key].text
                        if vals:
                            comment = str(vals[0]).strip()
                            break
                    except (AttributeError, IndexError):
                        continue
            tags["comment"] = comment
            return tags, None
        else:  # .ogg
            from mutagen.oggvorbis import OggVorbis

            audio = OggVorbis(str(path))
            def _vc(name: str) -> str:
                try:
                    vals = audio.get(name, [])
                    if vals:
                        return str(vals[0]).strip()
                except (AttributeError, IndexError):
                    pass
                return ""
            tags["title"] = _vc("title")
            tags["artist"] = _vc("artist")
            tags["album"] = _vc("album")
            tags["genre"] = _vc("genre")
            date = _vc("date")
            tags["year"] = date.split("-")[0].strip() if date else ""
            tags["track"] = _vc("tracknumber").split("/")[0].strip()
            tags["comment"] = _vc("comment")
            return tags, None
    except Exception:
        return empty_tags(), "read_error"


def write_tags(path: Path, tags: dict[str, str]) -> str | None:
    """Escribe los tags dados. Devuelve None si OK o clave de error.

    Solo actualiza: los valores vacios borran ese campo del fichero.
    """
    suffix = path.suffix.lower()
    if suffix not in (".mp3", ".ogg"):
        return "unsupported"
    try:
        import mutagen  # noqa: F401
    except ImportError:
        return "no_mutagen"
    try:
        if suffix == ".mp3":
            from mutagen.id3 import (
                COMM,
                TALB,
                TCON,
                TDRC,
                TIT2,
                TPE1,
                TRCK,
                ID3,
                ID3NoHeaderError,
            )

            try:
                audio = ID3(str(path))
            except ID3NoHeaderError:
                audio = ID3()
            # Borrar frames que vamos a gestionar y re-crear solo si hay valor
            for fid in ("TIT2", "TPE1", "TALB", "TCON", "TDRC", "TYER", "TRCK"):
                if fid in audio:
                    del audio[fid]
            for key in list(audio.keys()):
                if key.startswith("COMM"):
                    del audio[key]
            v = {k: (tags.get(k) or "").strip() for k in META_FIELDS}
            if v["title"]:
                audio.add(TIT2(encoding=3, text=v["title"]))
            if v["artist"]:
                audio.add(TPE1(encoding=3, text=v["artist"]))
            if v["album"]:
                audio.add(TALB(encoding=3, text=v["album"]))
            if v["genre"]:
                audio.add(TCON(encoding=3, text=v["genre"]))
            if v["year"]:
                audio.add(TDRC(encoding=3, text=v["year"]))
            if v["track"]:
                audio.add(TRCK(encoding=3, text=v["track"]))
            if v["comment"]:
                audio.add(COMM(encoding=3, lang="eng", desc="", text=v["comment"]))
            audio.save(str(path))
            return None
        else:  # .ogg
            from mutagen.oggvorbis import OggVorbis

            audio = OggVorbis(str(path))
            v = {k: (tags.get(k) or "").strip() for k in META_FIELDS}
            mapping = {
                "title": "title",
                "artist": "artist",
                "album": "album",
                "genre": "genre",
                "year": "date",
                "track": "tracknumber",
                "comment": "comment",
            }
            for field, vc_key in mapping.items():
                if v[field]:
                    audio[vc_key] = [v[field]]
                else:
                    if vc_key in audio:
                        del audio[vc_key]
            audio.save()
            return None
    except Exception:
        return "write_error"


def read_extra_tags(path: Path) -> tuple[list[tuple[str, str]], str | None]:
    """Devuelve ([(nombre, valor)], error).

    MP3: todos los frames TXXX (desc -> texto). COMM sigue en el campo
    principal 'comment', aqui no se duplica.
    OGG: todos los comentarios vorbis fuera del set estandar (nombre tal
    cual aparece en el fichero).
    """
    suffix = path.suffix.lower()
    if suffix not in (".mp3", ".ogg"):
        return [], "unsupported"
    try:
        import mutagen  # noqa: F401
    except ImportError:
        return [], "no_mutagen"
    try:
        if suffix == ".mp3":
            from mutagen.id3 import ID3, ID3NoHeaderError

            try:
                audio = ID3(str(path))
            except ID3NoHeaderError:
                return [], None
            extras: list[tuple[str, str]] = []
            for frame in audio.getall("TXXX"):
                try:
                    desc = str(frame.desc or "").strip()
                    vals = frame.text or []
                    value = str(vals[0]).strip() if vals else ""
                    if desc:
                        extras.append((desc, value))
                except (AttributeError, IndexError):
                    continue
            return extras, None
        else:  # .ogg
            from mutagen.oggvorbis import OggVorbis

            audio = OggVorbis(str(path))
            extras = []
            for key in audio.keys():
                if key.lower() in _STANDARD_VORBIS:
                    continue
                try:
                    for v in audio[key]:
                        extras.append((str(key), str(v).strip()))
                except (AttributeError, TypeError):
                    continue
            return extras, None
    except Exception:
        return [], "read_error"


def write_extra_tags(path: Path, extras: list[tuple[str, str]]) -> str | None:
    """Reemplaza los frames extra (TXXX / comentarios libres).

    Los TXXX existentes se borran y se re-crean desde la lista dada, asi
    quitar una fila del dialogo elimina ese frame del fichero. Los campos
    estandar no se tocan. Devuelve None si OK o clave de error.
    """
    suffix = path.suffix.lower()
    if suffix not in (".mp3", ".ogg"):
        return "unsupported"
    try:
        import mutagen  # noqa: F401
    except ImportError:
        return "no_mutagen"
    try:
        if suffix == ".mp3":
            from mutagen.id3 import ID3, ID3NoHeaderError, TXXX

            try:
                audio = ID3(str(path))
            except ID3NoHeaderError:
                audio = ID3()
            audio.delall("TXXX")
            for desc, value in extras:
                desc = (desc or "").strip()
                if not desc:
                    continue
                audio.add(TXXX(encoding=3, desc=desc, text=(value or "").strip()))
            audio.save(str(path))
            return None
        else:  # .ogg
            from mutagen.oggvorbis import OggVorbis

            audio = OggVorbis(str(path))
            for key in [k for k in audio.keys() if k.lower() not in _STANDARD_VORBIS]:
                del audio[key]
            for name, value in extras:
                name = (name or "").strip()
                if not name:
                    continue
                audio[name] = [(value or "").strip()]
            audio.save()
            return None
    except Exception:
        return "write_error"
