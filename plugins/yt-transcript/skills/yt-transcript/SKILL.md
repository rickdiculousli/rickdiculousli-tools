---
name: yt-transcript
description: Writes a timestamped transcript of a YouTube video from its captions or its audio. Use when you need to read, summarize, quote or check what a YouTube video says.
---

# YouTube transcript

Run the bundled script whenever you need to read a video, then read the transcript
it prints the path of:

```sh
uv run --script <skill-dir>/scripts/yt_transcript.py <url> [<url> ...]
```

`<skill-dir>` is the directory containing this SKILL.md. Quote each URL (they
contain `?` and `&`) and a script path with spaces. `uv` downloads the script's
dependencies on first run.

It tries human captions first, then YouTube's auto-captions (json3, one retry after
an HTTP 429), and falls back to transcribing the audio when captions are missing or
rate-limited. Parakeet takes English and other European languages (`parakeet-mlx` on
Apple Silicon, `onnx-asr` on CPU on Linux and Windows) and Whisper takes the rest.
Intel Macs use Whisper (`faster-whisper` on CPU) for every language, slower and with
about 2 GB of RAM. The spoken language comes from
YouTube's metadata, or from `--lang` when the video has none, so pass `--lang` for a
non-English video. It needs `ffmpeg` on PATH, internet access to YouTube, and access
to download the speech model on first audio transcription. Windows execution has not
been verified; report first-run failures.

Flags:

- `--audio auto|never|always`: `auto` (default) transcribes the audio only without captions.
- `--engine auto|parakeet|whisper`: force a speech model, e.g. Whisper when Parakeet
  garbles a video.
- `--lang <code>`: caption language, default `en`.
- `--out <dir>`: default `${XDG_CACHE_HOME:-~/.cache}/rickdiculousli-tools/youtube`.
  Output is `<out>/<video-id>/transcript.md` plus `metadata.json`.
- `YT_PARAKEET_MODEL` and `YT_WHISPER_MODEL` override the models.

The transcript header records the source, engine and blind spots. Machine
transcripts mangle proper nouns, so verify any name, company or ticker before
relying on it. No frames are read: on-screen slides and charts are not seen.

If YouTube downloads start failing, refresh yt-dlp:
`uv run --upgrade-package yt-dlp --script <skill-dir>/scripts/yt_transcript.py <url>`.
