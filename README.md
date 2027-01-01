# BGM Forge

[Español](README.es.md)

**BGM Forge** is a free, open source Windows application for editing the music, sound and roster configuration of M.U.G.E.N and IKEMEN GO games. Interface available in Español, English, Português and Русский.

**[Download the latest Windows release](https://github.com/deenbee/bgm_forge/releases/latest)** — a single `.exe`, no installation needed.

![Stage list](screenshot/1-stages.png)

## Tabs

| Tab | What it does |
|-----|--------------|
| **Stage List** | Scan stages and set music, volume and loop points on many at once |
| **System Music** | Edit the `system.def` music slots and menu sound effects |
| **Sound Bank** | Persistent audio library with groups, preview, metadata columns and waveform loop editor |
| **Import Stages** | Copy stages (`.def`, `.sff` and audio) from another M.U.G.E.N folder |
| **Mugen-Hook** | Configure `mugenhook.ini` and `cfg/soundAnn.dat` |
| **Stage Manager** | Assign stages to characters and manage ExtraStages |
| **Character Manager** | Edit the `select.def` roster, variations and animated portraits |
| **Character Select** | Visual grid editor for the character select screen, with each character's portrait read from its own files (optional) |
| **Grid Config** | Edit `[Select Info]` in `system.def` |

## Screenshots

| | |
|---|---|
| ![System music](screenshot/2-system.png) | ![Sound bank](screenshot/3-bank.png) |
| ![Import stages](screenshot/4-import.png) | ![Mugen-Hook](screenshot/5-hook.png) |
| ![Stage manager](screenshot/6-stage-manager.png) | ![Character manager](screenshot/7-char-manager.png) |
| ![Character select](screenshot/8-char-select.png) | ![Grid config](screenshot/9-grid-config.png) |
| ![Sound bank metadata columns](screenshot/10-bank-metadata.png) | ![Choosing between several select.def files](screenshot/11-choose-file.png) |

## Quick start

1. Download `bgm_forge_<version>_win64.exe` and run it.
2. Click **Browse** next to the M.U.G.E.N root and select your game folder.
3. Click **Auto** to detect stages and configuration files. If the game has more than one `select.def` or `system.def`, BGM Forge asks which one to use, with the active one preselected.
4. Use the tabs to edit.

Put your audio files in the `sound/` folder of the game. The sound bank and the per-game session are stored there too. Backups are written to `backups/<game_id>/` next to the application.

## Antivirus warnings

The executable is not digitally signed, so some antivirus programs (Avast, for example) may block or sandbox a new release. A typical symptom is the message `Failed to start embedded python interpreter!`.

Each release includes a `.sha256` file. Check that your download matches it:

```powershell
Get-FileHash .\bgm_forge_<version>_win64.exe
```

If it matches, you can add an exception for that file in your antivirus and report the false positive to its vendor. If you prefer not to, run BGM Forge from source.

## Run from source

Requires Windows and Python 3.13.

```powershell
pip install -r requirements.txt
python main.py
```

Optional, for faster loading: with [Rust](https://rustup.rs) installed, run `python build_native.py` once to compile the native stage reader. Without it the app works the same, only slower.

Build the executable:

```powershell
pip install pyinstaller==6.12.0 "setuptools<81"
pyinstaller main.spec
```

Pushing a tag such as `bgm2.2.1` builds the executable on GitHub Actions and publishes the release.

## License

Copyright (C) 2026 dnbstartrek

BGM Forge is free software, released under the [GNU General Public License v3.0](LICENSE) or later. It comes with no warranty.

M.U.G.E.N, IKEMEN GO and the game content shown in the screenshots belong to their respective owners.

## Support

[Donate with PayPal](https://www.paypal.com/paypalme/dnbstartrek)
