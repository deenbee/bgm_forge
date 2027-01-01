# BGM Forge

[English](README.md)

**BGM Forge** es una aplicación de Windows, gratuita y de código abierto, para editar la música, el sonido y el roster de juegos M.U.G.E.N e IKEMEN GO. Interfaz en español, inglés, portugués y ruso.

**[Descargar la última versión para Windows](https://github.com/deenbee/bgm_forge/releases/latest)** — un solo `.exe`, sin instalación.

![Lista de stages](screenshot/1-stages.png)

![Character Select con fotos](screenshot/8-char-select.png)

## Pestañas

| Pestaña | Para qué sirve |
|---------|----------------|
| **Lista de stages** | Escanea los stages y cambia música, volumen y loop en varios a la vez |
| **Música del sistema** | Edita los slots de música y efectos de menú de `system.def` |
| **Banco de sonidos** | Biblioteca de audio con grupos, escucha previa, columnas de metadatos y editor de loop |
| **Import Stages** | Copia stages (`.def`, `.sff` y audio) desde otra carpeta M.U.G.E.N |
| **Mugen-Hook** | Configura `mugenhook.ini` y `cfg/soundAnn.dat` |
| **Stage Manager** | Asigna stages a personajes y gestiona ExtraStages |
| **Character Manager** | Edita el roster de `select.def`, variaciones y retratos animados |
| **Character Select** | Editor visual de la rejilla de selección, con la foto de cada personaje leída de sus ficheros (opcional) |
| **Grid Config** | Edita `[Select Info]` de `system.def` |

Las capturas de cada pestaña están en el [README en inglés](README.md#screenshots).

## Inicio rápido

1. Descarga `bgm_forge_<versión>_win64.exe` y ejecútalo.
2. Pulsa **Examinar** junto a la raíz MUGEN y elige la carpeta del juego.
3. Pulsa **Auto** para detectar stages y archivos de configuración. Si el juego tiene más de un `select.def` o `system.def`, BGM Forge pregunta cuál usar, con el activo ya elegido.
4. Usa las pestañas para editar.

Coloca los audios en la carpeta `sound/` del juego. Los backups se guardan en `backups/<game_id>/` junto a la aplicación.

## Avisos del antivirus

El ejecutable no tiene firma digital, así que algunos antivirus (Avast, por ejemplo) pueden bloquear o aislar una versión nueva. Un síntoma típico es el mensaje `Failed to start embedded python interpreter!`.

Cada release incluye un archivo `.sha256`. Comprueba que tu descarga coincide:

```powershell
Get-FileHash .\bgm_forge_<versión>_win64.exe
```

Si coincide, puedes agregar una excepción para ese archivo en tu antivirus y reportar el falso positivo al fabricante. Si prefieres no hacerlo, ejecuta BGM Forge desde el código.

## Ejecutar desde el código

Requiere Windows y Python 3.13.

```powershell
pip install -r requirements.txt
python main.py
```

Opcional, para cargar más rápido: con [Rust](https://rustup.rs) instalado, ejecuta una vez `python build_native.py` para compilar el lector nativo de escenarios. Sin él la aplicación funciona igual, solo que más lenta.

## Licencia

Copyright (C) 2026 dnbstartrek. Software libre bajo la [GNU GPL v3.0](LICENSE) o posterior, sin garantía.
