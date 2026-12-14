# Fredgif

**Turn a video, GIF or image into a transparent-background GIF, WebP, APNG or PNG sequence.** It runs as a local web app: click the subject you want to keep, the whole clip is matted around it, you preview the animation, then export.

[中文说明](README.zh-CN.md)

## Features

- **Input:** mp4, mov, mkv, avi, webm, gif and other video, plus png, jpg and webp images.
- **Video matting (default, needs an NVIDIA GPU):** SAM 2.1 locks onto and tracks the subject, MatAnyone 2 draws fine edges such as hair and motion blur. Both keep memory across frames, so limbs don't vanish and edges don't flicker.
- **Click to pick the subject:** click to keep, Shift+click or right-click to exclude. With no click, BiRefNet picks the main subject of the first frame.
- **Four models in the menu:**

  | Menu item | Model | Use it for |
  | --- | --- | --- |
  | Video matting (recommended) | SAM 2.1 + MatAnyone 2 | Video, especially people. Needs an NVIDIA GPU |
  | Fine single-frame | BiRefNet lite | Single images, products and objects |
  | Fast single-frame | ISNet general | No GPU; simple backgrounds |
  | Anime / illustration | ISNet anime | Cartoon and illustrated characters |

- **Crop, feather, grow or shrink, alpha threshold**, with a live preview.
- **Animated preview** on a checkerboard, dark or light background, with pause, scrub and frame stepping.
- **Output:** GIF (most compatible, hard edges), WebP and APNG (full 0–255 alpha, smooth hair edges), or a ZIP of PNG frames.
- **Presets, persistent jobs** that survive a restart, cancel at any time, and an English / Simplified Chinese UI that switches without a reload.
- Watermark removal is out of scope; use [video-watermark-cleaner](https://github.com/Freddy16861/video-watermark-cleaner) first.

## Quick start (Windows)

Double-click `start-server.bat`. On the first run it creates `.venv` and installs the GPU build if an NVIDIA card is found, the CPU build otherwise, then opens <http://127.0.0.1:5057/>. `stop-server.bat` stops it. Logs are in `logs/app.log`.

Manual install (Python 3.10+, tested on 3.12), pick one:

```bash
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-gpu.txt   # NVIDIA GPU (recommended, about 6 GB)
.venv\Scripts\python.exe -m pip install -r requirements.txt       # CPU only
```

ffmpeg is bundled through `imageio-ffmpeg`. Models download on first use: SAM 2.1 Base+ (about 320 MB) and MatAnyone 2 to `~/.cache/huggingface`, BiRefNet (about 220 MB) to `~/.rembg/models`, ISNet to `~/.u2net`.

## Configuration (environment variables, all optional)

| Variable | Default | Meaning |
| --- | --- | --- |
| `GIFWEB_PORT` / `GIFWEB_HOST` | `5057` / `127.0.0.1` | Listen address (local only by default) |
| `GIFWEB_MAX_UPLOAD_MB` | `500` | Upload size limit |
| `GIFWEB_MAX_FRAMES` | `600` | Max frames decoded from a video |
| `GIFWEB_MAX_WIDTH` | `4096` | Max output width |
| `GIFWEB_MAX_JOBS` | `2` | Concurrent jobs |
| `GIFWEB_JOB_TTL_HOURS` | `24` | How long jobs and outputs are kept |
| `GIFWEB_FFMPEG` | auto | Path to ffmpeg |
| `GIFWEB_DEVICE` | `auto` | `auto`, `cuda` or `cpu` |

On an RTX 5070 Ti laptop GPU, video matting of a 480-wide, 62-frame clip takes about 20 seconds once models are loaded, with under 2 GB of VRAM.

## Tests

```bash
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
```

Tests need no model downloads. They cover the image functions, mask fallback, click mapping, output formats, option parsing, presets, persistence, cleanup, path-traversal guards and a full upload-preview-export run.

## Security

The server listens on `127.0.0.1` only and has no login, so don't expose it to the internet. Model names, upload extensions and download paths are whitelisted.

## License

Fredgif's own code is [MIT](LICENSE).

Third-party parts keep their own licenses, so check them before any commercial use:

- `third_party/matanyone2` (MatAnyone 2) is bundled under the **NTU S-Lab License 1.0, non-commercial use only**. See `third_party/matanyone2/LICENSE.txt`.
- SAM 2.1 is Apache-2.0. BiRefNet, ISNet and the other rembg models have their own licenses.
