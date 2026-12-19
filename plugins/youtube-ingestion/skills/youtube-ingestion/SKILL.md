---
name: youtube-ingestion
description: Ingests a YouTube or other video/audio URL as compact video chunks for multimodal readers or as a timestamped transcript. Use when the user wants to watch, summarize, quote, or inspect slides and charts from a video URL.
---

# YouTube ingestion

Without this, agents either drop on-screen slides and charts by forcing text-only transcripts, or download oversized videos that trip inline media limits or silently truncate past the first minute.

## Choose the mode

- **Video mode (`--mode video`)** when your `read_file` tool supports video (`VideoOptions`) and you are watching, summarizing, or inspecting slides, charts, code, or speaker cues. Fall back to `--mode transcript` if video preparation fails.
- **Transcript mode (`--mode transcript`)** when your harness has no video `read_file`, or when the user only wants a text transcript, exact quote lookup, or a quick read of pure speech.

## Run the script

`<skill-dir>` is the directory containing this `SKILL.md`. Playlists, channels, and active live streams are refused; pass a single video or audio URL.

```sh
uv run --script <skill-dir>/scripts/yt_ingest.py --mode video '<url>'
uv run --script <skill-dir>/scripts/yt_ingest.py --mode transcript '<url>'
```

## Reading prepared video chunks

`--mode video` transcodes to `<=480p @ 0.5 fps` H.264 + mono 16 kHz AAC (`.mp4`, or `.m4a` for audio-only), split into `<=20 min` and `<=16 MiB` chunks with 30 s overlap. The 16 MiB cap stays under `agy`'s 24 MiB base64 (~18 MiB raw) inline media ceiling, and 20 min at `0.5 fps` fits in one 600-frame `read_file` window.

- Pass explicit `VideoOptions` on every `.mp4` read (`StartTime: 0`, `EndTime: <chunk duration_ms>`, `FPS: 0.5` or `0.2`, `MediaResolution: "low"` or `"medium"`). Omitting `StartTime`/`EndTime`/`FPS` truncates at `read_file`'s 60-frame (1-minute) default.
- `StartTime`/`EndTime` are **chunk-relative** (`0` to each chunk's `duration_ms`); add the chunk's `start_s` offset when citing full-video timestamps.
- For dense slides, small numbers, or code, zoom into specific chunk-relative windows with `ContentLayers: ["frames"]` and `MediaResolution: "high"`, or re-prepare with `--max-height 720`.
- For audio-only chunks (`.m4a`), pass explicit `AudioOptions` (`StartTime: 0`, `EndTime: <chunk duration_ms>`); omitting them truncates at `AudioOptions`'s 5-minute (`300000 ms`) default.

## Reading transcripts

`--mode transcript` tries human captions, then auto-captions (matching regional keys like `en-orig`/`en-US`, with one HTTP 429 retry), then local ASR via `scripts/yt_asr.py` (Parakeet for European languages, Whisper for the rest). It prints the path to `transcript.md` (with `metadata.json` beside it).

Machine transcripts mangle proper nouns, tickers, and names—verify before relying on them. No frames are read in transcript mode.

## Local environment and maintenance

- Cache default: `${XDG_CACHE_HOME:-~/.cache}/rickdiculousli-tools/youtube-ingestion/<id>/` (Windows: `%LOCALAPPDATA%/rickdiculousli-tools/youtube-ingestion/cache/<id>/`).
- ASR model overrides: `YT_PARAKEET_MODEL` and `YT_WHISPER_MODEL`.
- Requires `ffmpeg` and `ffprobe` on `PATH` (or `~/.local/bin`) for video mode and audio fallback.
- If YouTube downloads start failing, refresh `yt-dlp`:

```sh
uv run --upgrade-package yt-dlp --script <skill-dir>/scripts/yt_ingest.py --mode video '<url>'
```
