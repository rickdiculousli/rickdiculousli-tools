#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "parakeet-mlx; sys_platform == 'darwin' and platform_machine == 'arm64'",
#     "mlx-whisper; sys_platform == 'darwin' and platform_machine == 'arm64'",
#     "onnx-asr; sys_platform != 'darwin'",
#     "onnxruntime; sys_platform != 'darwin'",
#     "huggingface_hub; sys_platform != 'darwin'",
#     "faster-whisper; sys_platform != 'darwin' or platform_machine != 'arm64'",
#     "av<19; sys_platform != 'darwin' or platform_machine != 'arm64'",  # faster-whisper needs the older PyAV API
# ]
# ///
"""Transcribe a local audio file to JSON segments using Parakeet or Whisper.

Invoked lazily by yt_ingest.py only when captions are unavailable or --audio always is set,
so caption and video-chunk runs never install or load speech-recognition packages.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_MODELS = {
    "mlx_whisper": "mlx-community/whisper-large-v3-turbo",
    "faster_whisper": "large-v3-turbo",
}
PARAKEET_MODELS = {
    "parakeet_mlx": {
        "en": "mlx-community/parakeet-tdt-0.6b-v2",
        "eu": "mlx-community/parakeet-tdt-0.6b-v3",
    },
    "onnx_asr": {
        "en": "nemo-parakeet-tdt-0.6b-v2",
        "eu": "nemo-parakeet-tdt-0.6b-v3",
    },
}
# Languages parakeet-tdt-0.6b-v3 transcribes.
PARAKEET_LANGS = {
    "bg", "cs", "da", "de", "el", "en", "es", "et", "fi", "fr", "hr", "hu", "it",
    "lt", "lv", "mt", "nl", "pl", "pt", "ro", "ru", "sk", "sl", "sv", "uk",
}


def installed(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def resolve_ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "ffmpeg"
    if local.is_file():
        return str(local)
    sys.exit("ffmpeg not found on PATH; install ffmpeg to transcribe audio with onnx-asr")


def whisper_backend() -> str:
    for name in DEFAULT_MODELS:
        if installed(name):
            return name
    sys.exit("no Whisper backend installed (mlx-whisper or faster-whisper)")


def pick_engine(choice: str, spoken: str) -> tuple[str, str]:
    """Select (backend, model): Parakeet for supported European languages, else Whisper."""
    lang = (spoken or "en").replace("_", "-").split("-")[0].lower()
    if choice != "whisper":
        parakeet = next((name for name in PARAKEET_MODELS if installed(name)), None)
        if choice == "parakeet" and parakeet is None:
            sys.exit("--engine parakeet is not supported on Intel Macs (no current onnxruntime)")
        if parakeet and (choice == "parakeet" or lang in PARAKEET_LANGS):
            default = PARAKEET_MODELS[parakeet]["en" if lang == "en" else "eu"]
            return parakeet, os.environ.get("YT_PARAKEET_MODEL") or default
    backend = whisper_backend()
    return backend, os.environ.get("YT_WHISPER_MODEL") or DEFAULT_MODELS[backend]


def run_asr(backend: str, model: str, audio: Path) -> list[tuple[float, str]]:
    audio_path = audio.resolve()
    if backend == "parakeet_mlx":
        from parakeet_mlx import from_pretrained

        result = from_pretrained(model).transcribe(str(audio_path), chunk_duration=120, overlap_duration=15)
        pairs = [(s.start, s.text) for s in result.sentences]
    elif backend == "onnx_asr":
        import onnx_asr

        ffmpeg = resolve_ffmpeg()
        with tempfile.TemporaryDirectory(prefix="yt-asr-wav-", dir=audio_path.parent) as tmp:
            wav = Path(tmp) / "audio.16k.wav"
            p = subprocess.run(
                [ffmpeg, "-y", "-loglevel", "error", "-i", str(audio_path), "-ar", "16000", "-ac", "1", str(wav)],
                capture_output=True, text=True,
            )
            if p.returncode != 0:
                sys.exit(f"ffmpeg failed converting audio:\n{p.stderr.strip()}")
            asr = onnx_asr.load_model(model).with_vad(onnx_asr.load_vad("silero"))
            pairs = [(s.start, s.text) for s in asr.recognize(str(wav))]
    elif backend == "mlx_whisper":
        import mlx_whisper

        segments = mlx_whisper.transcribe(str(audio_path), path_or_hf_repo=model)["segments"]
        pairs = [(s["start"], s["text"]) for s in segments]
    else:
        from faster_whisper import WhisperModel

        segments, _ = WhisperModel(model, device="cpu", compute_type="int8").transcribe(str(audio_path))
        pairs = [(s.start, s.text) for s in segments]
    return [(float(start), (text or "").strip()) for start, text in pairs if (text or "").strip()]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("audio", type=Path)
    ap.add_argument("--lang", default="en")
    ap.add_argument("--engine", choices=["auto", "parakeet", "whisper"], default="auto")
    ap.add_argument("--out-json", type=Path, default=None)
    args = ap.parse_args()

    audio_path = args.audio.resolve()
    if not audio_path.is_file():
        sys.exit(f"audio file not found: {audio_path}")

    backend, model = pick_engine(args.engine, args.lang)
    print(f"  transcribing with {backend} {model} (this takes a while)", file=sys.stderr)
    segments = run_asr(backend, model, audio_path)
    payload = {
        "engine": f"{backend} {model}, audio only",
        "backend": backend,
        "model": model,
        "segments": [[start, text] for start, text in segments],
    }
    encoded = json.dumps(payload, ensure_ascii=False)
    if args.out_json is not None:
        out_path = args.out_json.resolve()
        out_path.write_text(encoded + "\n", encoding="utf-8")
    else:
        print(encoded)


if __name__ == "__main__":
    main()
