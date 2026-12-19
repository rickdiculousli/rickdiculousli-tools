#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = [
#     "yt-dlp[default]",
# ]
# ///
"""Ingest a single YouTube or other yt-dlp video/audio URL as video chunks or a transcript.

Modes:
  --mode video       Download, probe, and transcode to <=480p @ 0.5 fps H.264 + mono 16 kHz AAC
                     (.mp4, or .m4a for audio-only), split into <=20 min and <=16 MiB overlapping
                     chunks for multimodal readers.
  --mode transcript  Fetch human captions, then auto-captions (matching regional tracks like
                     en-orig / en-US, with one retry on HTTP 429), falling back to local ASR
                     via sibling yt_asr.py (Parakeet or Whisper). Default mode.

Playlists, channels, and active live streams are refused cleanly. Raw downloads are deleted after
transcoding; processed outputs are cached under ${XDG_CACHE_HOME:-~/.cache}/rickdiculousli-tools/youtube-ingestion.

Refresh yt-dlp when YouTube changes:
  uv run --upgrade-package yt-dlp --script yt_ingest.py --mode video '<url>'
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Mapping
from urllib.parse import parse_qs, urlsplit

PLUGIN_NAME = "youtube-ingestion"
WATCH_PREFIX = "https://www.youtube.com/watch?v="
ASR_SCRIPT = Path(__file__).resolve().with_name("yt_asr.py")

BLOCK_SECONDS = 18
DEFAULT_MAX_HEIGHT = 480
DEFAULT_FPS = 0.5
DEFAULT_MAX_CHUNK_MINUTES = 20.0
DEFAULT_MAX_CHUNK_MB = 16.0
MIN_CHUNK_SECONDS = 60.0
CHUNK_OVERLAP_SECONDS = 30.0
MAX_SPLIT_DEPTH = 4
AUDIO_SAMPLE_RATE = 16000
VIDEO_AUDIO_BITRATE = "24k"
AUDIO_ONLY_BITRATE = "32k"

_YT_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_DIGITS = re.compile(r"\d+")
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
_VTT_CUE = re.compile(
    r"^(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*(?:(\d{1,2}):)?(\d{2}):(\d{2})[.,](\d{3})"
)
_VTT_TAG = re.compile(r"<[^>]+>")
_YT_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "www.youtu.be", "music.youtube.com"})
_YT_SHORT_HOSTS = frozenset({"youtu.be", "www.youtu.be"})
_YT_ONE_VIDEO = frozenset({"shorts", "live", "embed"})
_VIMEO_HOSTS = frozenset({"vimeo.com", "www.vimeo.com", "player.vimeo.com"})
_X_HOSTS = frozenset({"x.com", "www.x.com", "mobile.x.com", "twitter.com", "www.twitter.com", "mobile.twitter.com"})


class IngestError(Exception):
    """Actionable failure during URL validation, download, probing, transcoding, or transcription."""


@dataclass(frozen=True)
class ProbeInfo:
    duration_s: float | None
    has_video: bool
    has_audio: bool
    width: int | None = None
    height: int | None = None


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_path, path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _norm_lang(lang: str) -> str:
    return (lang or "en").strip().lower().replace("_", "-")


def _is_abs_for_platform(raw: str, is_windows: bool) -> bool:
    if not raw or not raw.strip():
        return False
    if is_windows:
        return PureWindowsPath(raw).is_absolute()
    return os.path.isabs(raw)


def default_cache_dir(
    env: Mapping[str, str] | None = None,
    platform: str | None = None,
    home: Path | None = None,
) -> Path:
    """Resolve platform XDG cache root, treating empty or relative overrides as unset."""
    env_map = os.environ if env is None else env
    plat = sys.platform if platform is None else platform
    is_win = plat == "win32"
    home_dir = Path.home() if home is None else home

    xdg = env_map.get("XDG_CACHE_HOME", "")
    if _is_abs_for_platform(xdg, is_win):
        return Path(xdg) / "rickdiculousli-tools" / PLUGIN_NAME

    if is_win:
        local = env_map.get("LOCALAPPDATA", "")
        base = Path(local) if _is_abs_for_platform(local, True) else (home_dir / "AppData" / "Local")
        return base / "rickdiculousli-tools" / PLUGIN_NAME / "cache"

    return home_dir / ".cache" / "rickdiculousli-tools" / PLUGIN_NAME


def _host_matches(host: str, group: frozenset[str]) -> bool:
    return any(host == h or host.endswith("." + h) for h in group)


def youtube_video_id(url: str) -> str | None:
    """Extract the 11-character YouTube video ID from a single-video URL, else None."""
    text = url.strip()
    try:
        u = urlsplit(text if "://" in text else "https://" + text)
        host = (u.hostname or "").lower()
    except ValueError:
        return None
    parts = [p for p in u.path.split("/") if p]
    if host in _YT_SHORT_HOSTS and len(parts) == 1:
        vid = parts[0]
    elif host in _YT_HOSTS and host not in _YT_SHORT_HOSTS and parts == ["watch"]:
        vid = (parse_qs(u.query).get("v") or [""])[0]
    elif host in _YT_HOSTS and host not in _YT_SHORT_HOSTS and len(parts) == 2 and parts[0] in _YT_ONE_VIDEO:
        vid = parts[1]
    else:
        return None
    return vid if _YT_ID.fullmatch(vid) else None


def _is_x_clip_path(parts: list[str]) -> bool:
    if len(parts) >= 3 and parts[1] == "status" and _DIGITS.fullmatch(parts[2]):
        return True
    if len(parts) >= 4 and parts[0] == "i" and parts[1] == "web" and parts[2] == "status" and _DIGITS.fullmatch(parts[3]):
        return True
    if len(parts) >= 3 and parts[0] == "i" and parts[1] in ("status", "broadcasts", "spaces"):
        return True
    return False


def canonicalize_url(url: str) -> str:
    """Validate and normalize a single video/audio URL; raise IngestError for playlists or channels."""
    text = url.strip()
    try:
        u = urlsplit(text)
    except ValueError as e:
        raise IngestError(f"invalid URL: {text}") from e
    if u.scheme.lower() not in ("http", "https") or not u.hostname:
        raise IngestError(f"not an http(s) URL: {text}")
    host = u.hostname.lower()
    parts = [p for p in u.path.split("/") if p]

    if _host_matches(host, _YT_HOSTS):
        vid = youtube_video_id(text)
        if vid is None:
            raise IngestError(
                "playlists and channels are not supported; pass a single YouTube video, short, or live URL"
            )
        return WATCH_PREFIX + vid

    if _host_matches(host, _VIMEO_HOSTS):
        if host == "player.vimeo.com" and len(parts) >= 2 and parts[0] == "video" and _DIGITS.fullmatch(parts[1]):
            return f"https://vimeo.com/{parts[1]}"
        if parts and _DIGITS.fullmatch(parts[0]):
            return text
        if len(parts) >= 3 and parts[0] == "channels" and _DIGITS.fullmatch(parts[2]):
            return text
        if len(parts) >= 4 and parts[0] == "groups" and parts[2] == "videos" and _DIGITS.fullmatch(parts[3]):
            return text
        raise IngestError("Vimeo channels, groups, and showcases are not supported; pass a single video URL")

    if _host_matches(host, _X_HOSTS):
        if _is_x_clip_path(parts):
            return text
        raise IngestError("X/Twitter profiles and feeds are not supported; pass a single post or broadcast URL")

    if host in ("soundcloud.com", "www.soundcloud.com"):
        if len(parts) < 2 or parts[1] == "sets" or parts[0] in ("discover", "stream", "search", "you"):
            raise IngestError("SoundCloud profiles and playlists are not supported; pass a single track URL")
        return text

    if host == "podcasts.apple.com":
        if "i" not in parse_qs(u.query):
            raise IngestError("Apple Podcasts show feeds are not supported; pass a single episode URL")
        return text

    return text


def is_playlist_meta(meta: dict) -> bool:
    if meta.get("_type") in ("playlist", "multi_video"):
        return True
    return isinstance(meta.get("entries"), list)


def is_active_live_meta(meta: dict) -> bool:
    return bool(meta.get("is_live")) or meta.get("live_status") == "is_live"


def cache_key_for(meta: dict, canonical_url: str) -> str:
    yt_id = youtube_video_id(canonical_url)
    if yt_id:
        return yt_id
    extractor = str(meta.get("extractor_key") or meta.get("extractor") or "media").lower()
    raw_id = str(meta.get("id") or "").strip()
    if raw_id:
        safe = _SAFE_NAME.sub("-", f"{extractor}-{raw_id}").strip(".-")
        if safe and safe not in (".", ".."):
            return safe[:80]
    return "media-" + hashlib.sha256(canonical_url.encode()).hexdigest()[:16]


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def yt_dlp(*args: str, runner=run) -> subprocess.CompletedProcess:
    """Run the yt-dlp pinned in this script's environment, always refusing playlists."""
    return runner([sys.executable, "-m", "yt_dlp", "--no-playlist", "--no-warnings", *args])


def resolve_binary(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    local = Path.home() / ".local" / "bin" / name
    if local.is_file():
        return str(local)
    raise IngestError(f"{name} not found on PATH; install ffmpeg/ffprobe to prepare video or transcribe audio")


def _optional_binary(name: str) -> str | None:
    try:
        return resolve_binary(name)
    except IngestError:
        return None


def resolve_uv() -> str:
    found = shutil.which("uv")
    if found:
        return found
    local = Path.home() / ".local" / "bin" / "uv"
    if local.is_file():
        return str(local)
    raise IngestError("uv not found on PATH; uv is required to run the audio transcription fallback")


def fetch_metadata(canonical_url: str, *, runner=run) -> dict:
    p = yt_dlp("--skip-download", "--dump-single-json", "--", canonical_url, runner=runner)
    if p.returncode != 0:
        raise IngestError(
            f"yt-dlp metadata failed for {canonical_url}:\n{p.stderr.strip()}\n"
            "If YouTube changed something, retry with: uv run --upgrade-package yt-dlp --script ..."
        )
    lines = [line for line in (p.stdout or "").splitlines() if line.strip()]
    if not lines:
        raise IngestError(f"yt-dlp returned empty metadata for {canonical_url}")
    try:
        meta = json.loads(lines[0])
    except ValueError as e:
        raise IngestError(f"yt-dlp returned invalid metadata JSON: {e}") from e
    if not isinstance(meta, dict):
        raise IngestError("yt-dlp returned unexpected metadata structure")
    if is_playlist_meta(meta):
        raise IngestError("playlists and channels are not supported; pass a single video or audio URL")
    if is_active_live_meta(meta):
        raise IngestError("active live streams are not supported; wait until the broadcast finishes")
    return meta


def write_metadata(workdir: Path, meta: dict) -> Path:
    keep = ("id", "title", "channel", "uploader", "upload_date", "duration", "webpage_url", "description")
    path = workdir / "metadata.json"
    _write_text_atomic(path, json.dumps({k: meta.get(k) for k in keep}, ensure_ascii=False, indent=2) + "\n")
    return path


def match_caption_lang(available: Mapping[str, object] | None, lang: str) -> str | None:
    """Match requested caption language against subtitle keys, preferring exact, -orig, then regional variants."""
    if not available or not isinstance(available, Mapping):
        return None
    target = _norm_lang(lang)
    if not target:
        return None
    keys = [str(k) for k in available.keys()]
    by_lower = {k.lower().replace("_", "-"): k for k in keys}
    if target in by_lower:
        return by_lower[target]
    orig = f"{target}-orig"
    if orig in by_lower:
        return by_lower[orig]
    base = target.split("-")[0]
    if base != target:
        if base in by_lower:
            return by_lower[base]
        if f"{base}-orig" in by_lower:
            return by_lower[f"{base}-orig"]
    regional = sorted(
        (norm, orig_key)
        for norm, orig_key in by_lower.items()
        if norm.startswith(f"{base}-")
    )
    if regional:
        return regional[0][1]
    return None


def json3_segments(path: Path) -> list[tuple[float, str]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("json3 root is not an object")
    segs: list[tuple[float, str]] = []
    for ev in data.get("events") or []:
        if not isinstance(ev, dict):
            continue
        raw_segs = ev.get("segs")
        if not isinstance(raw_segs, list):
            continue
        text = "".join(s.get("utf8", "") for s in raw_segs if isinstance(s, dict)).replace("\n", " ").strip()
        if text:
            segs.append((float(ev.get("tStartMs") or 0) / 1000.0, text))
    return segs


def vtt_segments(path: Path) -> list[tuple[float, str]]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    segs: list[tuple[float, str]] = []
    i = 0
    while i < len(lines):
        m = _VTT_CUE.match(lines[i].strip())
        if not m:
            i += 1
            continue
        hrs = int(m.group(1) or 0)
        mins = int(m.group(2))
        secs = int(m.group(3))
        ms = int(m.group(4))
        start_s = hrs * 3600 + mins * 60 + secs + ms / 1000.0
        i += 1
        cue_lines: list[str] = []
        while i < len(lines) and lines[i].strip():
            cleaned = _VTT_TAG.sub("", lines[i]).strip()
            if cleaned:
                cue_lines.append(cleaned)
            i += 1
        text = " ".join(cue_lines).strip()
        if text and (not segs or segs[-1][1] != text):
            segs.append((start_s, text))
    return segs


def fetch_captions(
    canonical_url: str,
    workdir: Path,
    lang: str,
    meta: dict,
    *,
    runner=run,
    sleep=time.sleep,
) -> tuple[list[tuple[float, str]], str] | None:
    """Fetch captions (json3 preferred, vtt fallback), parse segments, and delete temporary caption files."""
    attempts: list[tuple[str, str, str]] = []
    human_key = match_caption_lang(meta.get("subtitles"), lang)
    if human_key:
        attempts.append(("--write-sub", human_key, "human captions"))
    auto_key = match_caption_lang(meta.get("automatic_captions"), lang)
    if auto_key:
        attempts.append(("--write-auto-sub", auto_key, "YouTube auto-captions"))

    for flag, sub_lang, kind in attempts:
        for attempt in range(2):
            with tempfile.TemporaryDirectory(prefix="yt-ingest-cap-", dir=workdir) as cap_dir:
                cap_path = Path(cap_dir)
                p = yt_dlp(
                    "--skip-download", flag, "--sub-lang", sub_lang, "--sub-format", "json3/vtt",
                    "-o", str(cap_path / "vid.%(ext)s"), "--", canonical_url,
                    runner=runner,
                )
                json3_files = sorted(cap_path.glob("vid*.json3"))
                vtt_files = sorted(cap_path.glob("vid*.vtt"))
                if json3_files:
                    try:
                        segs = json3_segments(json3_files[0])
                    except (OSError, ValueError, TypeError):
                        segs = []
                    if segs:
                        return segs, kind
                    break
                if vtt_files:
                    try:
                        segs = vtt_segments(vtt_files[0])
                    except OSError:
                        segs = []
                    if segs:
                        return segs, kind
                    break
                if "429" in (p.stderr or "") and attempt == 0:
                    print("  captions rate-limited (429); retrying in 20s", file=sys.stderr)
                    sleep(20)
                    continue
                break
    return None


def run_asr_fallback(
    canonical_url: str,
    workdir: Path,
    spoken_lang: str,
    engine_choice: str,
    *,
    runner=run,
    asr_script: Path = ASR_SCRIPT,
) -> tuple[list[tuple[float, str]], str]:
    if not asr_script.is_file():
        raise IngestError(f"ASR fallback script missing at {asr_script}")
    uv_bin = resolve_uv()
    ffmpeg = _optional_binary("ffmpeg")
    with tempfile.TemporaryDirectory(prefix="yt-ingest-audio-", dir=workdir) as tmp:
        tmp_dir = Path(tmp)
        dl_args: list[str] = []
        if ffmpeg and Path(ffmpeg).is_absolute():
            dl_args += ["--ffmpeg-location", ffmpeg]
        dl_args += ["-f", "bestaudio/b", "-o", str(tmp_dir / "audio.%(ext)s"), "--", canonical_url]
        p = yt_dlp(*dl_args, runner=runner)
        audio = next(
            (a for a in sorted(tmp_dir.glob("audio.*")) if a.suffix not in (".part", ".ytdl", ".temp")),
            None,
        )
        if p.returncode != 0 or audio is None:
            raise IngestError(f"audio download failed:\n{(p.stderr or '').strip()}")
        out_json = tmp_dir / "asr.json"
        cmd = [
            uv_bin, "run", "--script", str(asr_script),
            "--lang", spoken_lang,
            "--engine", engine_choice,
            "--out-json", str(out_json),
            str(audio),
        ]
        ap = runner(cmd)
        if ap.returncode != 0 or not out_json.is_file():
            detail = (ap.stderr or ap.stdout or "no message").strip()
            raise IngestError(f"audio transcription failed:\n{detail}")
        try:
            payload = json.loads(out_json.read_text(encoding="utf-8"))
        except ValueError as e:
            raise IngestError(f"ASR fallback returned invalid JSON: {e}") from e
        segs = [(float(s[0]), str(s[1])) for s in payload.get("segments", []) if len(s) == 2 and str(s[1]).strip()]
        engine = str(payload.get("engine") or "local ASR, audio only")
        return segs, engine


def stamp(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    h, m, s = s // 3600, s % 3600 // 60, s % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def format_upload_date(raw: object) -> str | None:
    s = str(raw or "").strip()
    if len(s) == 8 and s.isdigit():
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return None


def to_blocks(segs: list[tuple[float, str]]) -> list[str]:
    blocks: list[str] = []
    start: float | None = None
    words: list[str] = []
    for t, text in segs:
        if start is None:
            start = t
        elif t - start >= BLOCK_SECONDS:
            blocks.append(f"[{stamp(start)}] " + " ".join(words))
            start, words = t, []
        words.append(text)
    if words and start is not None:
        blocks.append(f"[{stamp(start)}] " + " ".join(words))
    return [re.sub(r"\s+", " ", b) for b in blocks]


def _cached_transcript(workdir: Path, lang: str, audio: str, force: bool) -> dict | None:
    if force or audio == "always":
        return None
    transcript = workdir / "transcript.md"
    marker = workdir / ".transcript-cache.json"
    if not transcript.is_file() or transcript.stat().st_size == 0 or not marker.is_file():
        return None
    try:
        info = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(info, dict) or _norm_lang(str(info.get("lang") or "")) != _norm_lang(lang):
        return None
    if audio == "never" and not info.get("from_captions"):
        return None
    return {
        "mode": "transcript",
        "cached": True,
        "id": info.get("id") or workdir.name,
        "url": info.get("url"),
        "title": info.get("title"),
        "channel": info.get("channel"),
        "published": info.get("published"),
        "engine": info.get("engine"),
        "lang": _norm_lang(lang),
        "from_captions": bool(info.get("from_captions")),
        "transcript_path": str(transcript.resolve()),
        "metadata_path": str((workdir / "metadata.json").resolve()),
    }


def ingest_transcript(
    url: str,
    out_root: Path,
    *,
    audio: str = "auto",
    engine_choice: str = "auto",
    lang: str = "en",
    force: bool = False,
    runner=run,
    sleep=time.sleep,
    asr_script: Path = ASR_SCRIPT,
) -> dict:
    out_root = out_root.resolve()
    norm_lang = _norm_lang(lang)
    canonical = canonicalize_url(url)
    yt_id = youtube_video_id(canonical)
    if yt_id:
        cached = _cached_transcript(out_root / yt_id, norm_lang, audio, force)
        if cached is not None:
            return cached

    meta = fetch_metadata(canonical, runner=runner)
    key = cache_key_for(meta, canonical)
    workdir = out_root / key
    cached = _cached_transcript(workdir, norm_lang, audio, force)
    if cached is not None:
        return cached

    workdir.mkdir(parents=True, exist_ok=True)
    meta_path = write_metadata(workdir, meta)
    print(f"{key}: {meta.get('title')}", file=sys.stderr)

    caps = None if audio == "always" else fetch_captions(canonical, workdir, norm_lang, meta, runner=runner, sleep=sleep)
    from_captions = caps is not None
    if caps is not None:
        segs, engine = caps
    elif audio == "never":
        raise IngestError(f"{key}: no captions available and --audio never")
    else:
        segs, engine = run_asr_fallback(
            canonical,
            workdir,
            str(meta.get("language") or norm_lang),
            engine_choice,
            runner=runner,
            asr_script=asr_script,
        )

    if not segs:
        raise IngestError(f"{key}: produced an empty transcript")

    blind = ["no frames read, so on-screen charts, slides, lower-thirds and speaker names were not seen"]
    if engine != "human captions":
        blind.append("machine transcription mangles proper nouns (tickers, names, companies); verify before relying on one")

    published = format_upload_date(meta.get("upload_date")) or "unknown"
    channel = meta.get("channel") or meta.get("uploader") or "unknown"
    title = meta.get("title") or "unknown"
    blocks = to_blocks(segs)
    header = [
        f"# {channel} — \"{title}\"",
        "",
        f"- source: {meta.get('webpage_url') or canonical}",
        f"- published: {published} | runtime: {stamp(meta.get('duration') or 0)}",
        f"- engine: {engine}",
        f"- fetched: {date.today().isoformat()} | {len(blocks)} blocks, ~{sum(len(b.split()) for b in blocks)} words",
        *[f"- blind spot: {b}" for b in blind],
        "",
    ]
    path = workdir / "transcript.md"
    _write_text_atomic(path, "\n".join(header) + "\n" + "\n\n".join(blocks) + "\n")
    record = {
        "mode": "transcript",
        "cached": False,
        "id": key,
        "url": canonical,
        "title": meta.get("title"),
        "channel": meta.get("channel") or meta.get("uploader"),
        "published": format_upload_date(meta.get("upload_date")),
        "engine": engine,
        "lang": norm_lang,
        "from_captions": from_captions,
        "transcript_path": str(path.resolve()),
        "metadata_path": str(meta_path.resolve()),
    }
    _write_text_atomic(workdir / ".transcript-cache.json", json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    return record


def _parse_duration(raw: object) -> float | None:
    if raw is None:
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    return val if val > 0 else None


def parse_probe(raw_json: str) -> ProbeInfo:
    try:
        data = json.loads(raw_json)
    except ValueError as e:
        raise IngestError(f"ffprobe returned invalid JSON: {e}") from e
    if not isinstance(data, dict):
        raise IngestError("ffprobe returned unexpected JSON structure")
    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    video_streams = [
        s for s in streams
        if isinstance(s, dict)
        and s.get("codec_type") == "video"
        and not (s.get("disposition") or {}).get("attached_pic")
    ]
    audio_streams = [s for s in streams if isinstance(s, dict) and s.get("codec_type") == "audio"]
    duration_s = _parse_duration(fmt.get("duration"))
    if duration_s is None:
        for s in video_streams + audio_streams:
            duration_s = _parse_duration(s.get("duration"))
            if duration_s is not None:
                break
    width = video_streams[0].get("width") if video_streams else None
    height = video_streams[0].get("height") if video_streams else None
    return ProbeInfo(
        duration_s=duration_s,
        has_video=bool(video_streams),
        has_audio=bool(audio_streams),
        width=int(width) if isinstance(width, int) else None,
        height=int(height) if isinstance(height, int) else None,
    )


def plan_chunks(
    duration_s: float | None,
    *,
    max_chunk_s: float = DEFAULT_MAX_CHUNK_MINUTES * 60.0,
    overlap_s: float = CHUNK_OVERLAP_SECONDS,
) -> list[tuple[float, float]]:
    if max_chunk_s <= 0:
        raise ValueError("max_chunk_s must be positive")
    if overlap_s < 0 or overlap_s >= max_chunk_s:
        raise ValueError("overlap_s must be in [0, max_chunk_s)")
    if duration_s is None or duration_s <= 0:
        return [(0.0, 0.0)]
    if duration_s <= max_chunk_s:
        return [(0.0, float(duration_s))]
    windows: list[tuple[float, float]] = []
    start = 0.0
    while start < duration_s:
        end = min(start + max_chunk_s, float(duration_s))
        windows.append((round(start, 3), round(end, 3)))
        if end >= duration_s:
            break
        start = end - overlap_s
    return windows


def split_window(
    start_s: float,
    end_s: float,
    parts: int,
    *,
    overlap_s: float = CHUNK_OVERLAP_SECONDS,
) -> list[tuple[float, float]]:
    if parts < 2:
        raise ValueError("parts must be at least 2")
    span = end_s - start_s
    if span <= 0:
        raise ValueError("window span must be positive")
    ov = min(max(0.0, overlap_s), span / (parts * 2))
    chunk_len = (span + (parts - 1) * ov) / parts
    stride = chunk_len - ov
    out: list[tuple[float, float]] = []
    for i in range(parts):
        w_start = start_s if i == 0 else start_s + i * stride
        w_end = end_s if i == parts - 1 else min(end_s, w_start + chunk_len)
        out.append((round(w_start, 3), round(w_end, 3)))
    return out


def build_ffmpeg_cmd(
    src: Path,
    dst: Path,
    *,
    has_video: bool,
    has_audio: bool,
    max_height: int = DEFAULT_MAX_HEIGHT,
    fps: float = DEFAULT_FPS,
    start_s: float | None = None,
    duration_s: float | None = None,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    if not has_video and not has_audio:
        raise IngestError("media file has neither video nor audio streams")
    cmd = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]
    if start_s is not None and start_s > 0:
        cmd += ["-ss", f"{start_s:.3f}"]
    cmd += ["-i", str(src)]
    if duration_s is not None and duration_s > 0:
        cmd += ["-t", f"{duration_s:.3f}"]
    if has_video:
        vf = f"fps={fps:g},scale=-2:'min({max_height},ih)',pad=ceil(iw/2)*2:ceil(ih/2)*2"
        cmd += [
            "-map", "0:V:0",
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "30", "-pix_fmt", "yuv420p",
        ]
        if has_audio:
            cmd += [
                "-map", "0:a:0?",
                "-c:a", "aac", "-ac", "1", "-ar", str(AUDIO_SAMPLE_RATE), "-b:a", VIDEO_AUDIO_BITRATE,
            ]
        else:
            cmd += ["-an"]
        cmd += ["-movflags", "+faststart", str(dst)]
    else:
        cmd += [
            "-vn",
            "-map", "0:a:0",
            "-c:a", "aac", "-ac", "1", "-ar", str(AUDIO_SAMPLE_RATE), "-b:a", AUDIO_ONLY_BITRATE,
            "-movflags", "+faststart", str(dst),
        ]
    return cmd


def _cached_video(
    workdir: Path,
    *,
    max_height: int,
    fps: float,
    max_chunk_minutes: float,
    max_chunk_bytes: int,
    force: bool,
) -> dict | None:
    if force:
        return None
    manifest_path = workdir / "manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if (
        data.get("max_height") != max_height
        or data.get("fps") != fps
        or data.get("max_chunk_minutes") != max_chunk_minutes
        or data.get("max_chunk_bytes") != max_chunk_bytes
    ):
        return None
    chunks = data.get("chunks")
    if not isinstance(chunks, list) or not chunks:
        return None
    for c in chunks:
        if not isinstance(c, dict):
            return None
        p = Path(str(c.get("path", "")))
        if not p.is_file() or p.stat().st_size == 0:
            return None
    return {**data, "cached": True, "manifest_path": str(manifest_path.resolve())}


def transcode_chunks(
    src: Path,
    stage_dir: Path,
    *,
    info: ProbeInfo,
    duration_s: float | None,
    max_height: int,
    fps: float,
    max_chunk_s: float,
    max_chunk_bytes: int,
    ffmpeg_bin: str,
    ffprobe_bin: str,
    runner=run,
) -> list[dict]:
    ext = ".mp4" if info.has_video else ".m4a"
    overlap_s = min(CHUNK_OVERLAP_SECONDS, max_chunk_s / 4.0)
    initial = plan_chunks(duration_s, max_chunk_s=max_chunk_s, overlap_s=overlap_s)
    single_initial = len(initial) == 1
    pending: list[tuple[float, float, int]] = [(s, e, 0) for s, e in initial]
    kept: list[tuple[float, float, Path, int]] = []
    seq = 0
    split_target = max(1, int(max_chunk_bytes * 0.8))

    while pending:
        start_s, end_s, depth = pending.pop(0)
        seq += 1
        use_slice = (not single_initial) or depth > 0
        span = (end_s - start_s) if end_s > start_s else None
        part = stage_dir / f"part-{seq:03d}{ext}"
        cmd = build_ffmpeg_cmd(
            src,
            part,
            has_video=info.has_video,
            has_audio=info.has_audio,
            max_height=max_height,
            fps=fps,
            start_s=start_s if use_slice else None,
            duration_s=span if use_slice else None,
            ffmpeg_bin=ffmpeg_bin,
        )
        p = runner(cmd)
        if p.returncode != 0:
            raise IngestError(f"ffmpeg transcode failed:\n{(p.stderr or '').strip()}")
        if not part.is_file() or part.stat().st_size == 0:
            raise IngestError(f"ffmpeg produced an empty output file for chunk {seq}")
        size = part.stat().st_size
        if size > max_chunk_bytes:
            if span is None and depth < MAX_SPLIT_DEPTH:
                rp = runner([ffprobe_bin, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(part)])
                if rp.returncode == 0:
                    try:
                        recovered = parse_probe(rp.stdout).duration_s
                    except IngestError:
                        recovered = None
                    if recovered is not None and recovered > 0:
                        end_s = start_s + recovered
                        span = recovered
            part.unlink(missing_ok=True)
            if span is not None and span > MIN_CHUNK_SECONDS and depth < MAX_SPLIT_DEPTH:
                max_parts = max(2, int(span // MIN_CHUNK_SECONDS))
                parts = min(max(2, math.ceil(size / split_target)), max_parts)
                sub_windows = split_window(start_s, end_s, parts, overlap_s=overlap_s)
                pending = [(ws, we, depth + 1) for ws, we in sub_windows] + pending
                continue
            raise IngestError(
                f"compressed chunk ({size / (1024 * 1024):.1f} MiB) exceeds the "
                f"{max_chunk_bytes / (1024 * 1024):.1f} MiB cap"
            )
        kept.append((start_s, end_s, part, size))

    total = len(kept)
    out: list[dict] = []
    for idx, (start_s, end_s, part, size) in enumerate(kept, 1):
        dst = stage_dir / f"chunk-{idx:03d}{ext}"
        part.rename(dst)
        if end_s <= start_s:
            rp = runner([ffprobe_bin, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(dst)])
            if rp.returncode == 0:
                try:
                    recovered = parse_probe(rp.stdout).duration_s
                except IngestError:
                    recovered = None
                if recovered is not None and recovered > 0:
                    end_s = round(start_s + recovered, 3)
        dur_ms = int(round((end_s - start_s) * 1000)) if end_s > start_s else None
        out.append({
            "index": idx,
            "total": total,
            "start_s": start_s,
            "end_s": end_s,
            "duration_ms": dur_ms,
            "label": f"{stamp(start_s)}–{stamp(end_s)}" if end_s > start_s else f"chunk {idx}",
            "size_bytes": size,
            "path": str(dst.resolve()),
        })
    return out


def ingest_video(
    url: str,
    out_root: Path,
    *,
    max_height: int = DEFAULT_MAX_HEIGHT,
    fps: float = DEFAULT_FPS,
    max_chunk_minutes: float = DEFAULT_MAX_CHUNK_MINUTES,
    max_chunk_mb: float = DEFAULT_MAX_CHUNK_MB,
    force: bool = False,
    runner=run,
    ffmpeg_bin: str | None = None,
    ffprobe_bin: str | None = None,
) -> dict:
    if max_height <= 0:
        raise IngestError("--max-height must be positive")
    if fps <= 0 or fps > 24:
        raise IngestError("--fps must be in (0, 24]")
    if max_chunk_minutes <= 0:
        raise IngestError("--max-chunk-minutes must be positive")
    if max_chunk_mb <= 0:
        raise IngestError("--max-chunk-mb must be positive")

    max_chunk_bytes = int(round(max_chunk_mb * 1024 * 1024))
    if max_chunk_bytes < 1:
        raise IngestError("--max-chunk-mb is too small (must be at least 1 byte)")
    max_chunk_s = max_chunk_minutes * 60.0
    out_root = out_root.resolve()
    canonical = canonicalize_url(url)

    yt_id = youtube_video_id(canonical)
    if yt_id:
        cached = _cached_video(
            out_root / yt_id,
            max_height=max_height,
            fps=fps,
            max_chunk_minutes=max_chunk_minutes,
            max_chunk_bytes=max_chunk_bytes,
            force=force,
        )
        if cached is not None:
            return cached

    ffmpeg = ffmpeg_bin or resolve_binary("ffmpeg")
    ffprobe = ffprobe_bin or resolve_binary("ffprobe")

    meta = fetch_metadata(canonical, runner=runner)
    key = cache_key_for(meta, canonical)
    workdir = out_root / key
    cached = _cached_video(
        workdir,
        max_height=max_height,
        fps=fps,
        max_chunk_minutes=max_chunk_minutes,
        max_chunk_bytes=max_chunk_bytes,
        force=force,
    )
    if cached is not None:
        return cached

    workdir.mkdir(parents=True, exist_ok=True)
    meta_path = write_metadata(workdir, meta)
    print(f"{key}: {meta.get('title')}", file=sys.stderr)

    with tempfile.TemporaryDirectory(prefix="yt-ingest-raw-", dir=workdir) as raw_tmp:
        raw_dir = Path(raw_tmp)
        dl_args: list[str] = []
        if Path(ffmpeg).is_absolute():
            dl_args += ["--ffmpeg-location", ffmpeg]
        fmt = f"bv*[height<={max_height}]+ba/b[height<={max_height}]/bv*+ba/b"
        dl_args += ["-f", fmt, "-o", str(raw_dir / "source.%(ext)s"), "--", canonical]
        dp = yt_dlp(*dl_args, runner=runner)
        candidates = sorted(
            p for p in raw_dir.iterdir()
            if p.is_file() and not p.name.endswith((".part", ".ytdl", ".temp"))
        )
        if dp.returncode != 0 or not candidates:
            raise IngestError(f"media download failed:\n{(dp.stderr or '').strip()}")
        src = candidates[0]

        pp = runner([ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(src)])
        if pp.returncode != 0:
            raise IngestError(f"ffprobe failed:\n{(pp.stderr or '').strip()}")
        info = parse_probe(pp.stdout)
        duration_s = info.duration_s if info.duration_s is not None else _parse_duration(meta.get("duration"))
        if not info.has_video and not info.has_audio:
            raise IngestError("downloaded file has no usable video or audio stream")

        stage_dir = Path(tempfile.mkdtemp(prefix="chunks.tmp-", dir=workdir))
        try:
            chunks = transcode_chunks(
                src,
                stage_dir,
                info=info,
                duration_s=duration_s,
                max_height=max_height,
                fps=fps,
                max_chunk_s=max_chunk_s,
                max_chunk_bytes=max_chunk_bytes,
                ffmpeg_bin=ffmpeg,
                ffprobe_bin=ffprobe,
                runner=runner,
            )
            if duration_s is None and chunks and chunks[-1]["end_s"] > 0:
                duration_s = chunks[-1]["end_s"]
            final_chunks_dir = workdir / "chunks"
            old_chunks_dir = workdir / f"chunks.old-{os.getpid()}"
            if final_chunks_dir.exists():
                shutil.rmtree(old_chunks_dir, ignore_errors=True)
                final_chunks_dir.rename(old_chunks_dir)
            try:
                stage_dir.rename(final_chunks_dir)
            except BaseException:
                if old_chunks_dir.exists() and not final_chunks_dir.exists():
                    old_chunks_dir.rename(final_chunks_dir)
                raise
            finally:
                shutil.rmtree(old_chunks_dir, ignore_errors=True)

            for c in chunks:
                c["path"] = str((final_chunks_dir / Path(c["path"]).name).resolve())
        except BaseException:
            shutil.rmtree(stage_dir, ignore_errors=True)
            raise

    media_kind = "video" if info.has_video else "audio"
    manifest_path = workdir / "manifest.json"
    record = {
        "mode": "video",
        "cached": False,
        "id": key,
        "url": canonical,
        "title": meta.get("title"),
        "channel": meta.get("channel") or meta.get("uploader"),
        "published": format_upload_date(meta.get("upload_date")),
        "duration_s": duration_s,
        "media_kind": media_kind,
        "has_video": info.has_video,
        "has_audio": info.has_audio,
        "max_height": max_height,
        "fps": fps,
        "max_chunk_minutes": max_chunk_minutes,
        "max_chunk_bytes": max_chunk_bytes,
        "prepared_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "metadata_path": str(meta_path.resolve()),
        "manifest_path": str(manifest_path.resolve()),
        "chunks": chunks,
    }
    _write_text_atomic(manifest_path, json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    return record


def format_video_output(record: dict) -> str:
    dur = stamp(record["duration_s"]) if record.get("duration_s") else "unknown"
    kind = record.get("media_kind")
    fps_part = f" | fps: {record.get('fps'):g}" if kind == "video" else ""
    lines = [
        f"title: {record.get('title') or 'unknown'}",
        f"channel: {record.get('channel') or 'unknown'}",
        f"duration: {dur} | kind: {kind}{fps_part} | cached: {str(bool(record.get('cached'))).lower()}",
        f"manifest: {record['manifest_path']}",
    ]
    for c in record["chunks"]:
        mb = c["size_bytes"] / (1024 * 1024)
        ms = f"{c['duration_ms']} ms" if c.get("duration_ms") is not None else "unknown ms"
        lines.append(
            f"chunk {c['index']}/{c['total']} [{c['label']}, {ms}, {mb:.1f} MiB]: {c['path']}"
        )
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("urls", nargs="+")
    ap.add_argument("--mode", choices=["transcript", "video"], default="transcript",
                    help="transcript: captions/ASR markdown (default); video: compressed .mp4/.m4a chunks")
    ap.add_argument("--out", type=Path, default=None,
                    help="output cache directory (default: platform XDG cache dir)")
    ap.add_argument("--lang", default="en",
                    help="caption language and fallback spoken language (default: en)")
    ap.add_argument("--audio", choices=["auto", "never", "always"], default="auto",
                    help="transcript mode: transcribe audio (auto: only when captions are missing)")
    ap.add_argument("--engine", choices=["auto", "parakeet", "whisper"], default="auto",
                    help="transcript mode ASR engine (default: auto)")
    ap.add_argument("--max-height", type=int, default=DEFAULT_MAX_HEIGHT,
                    help="video mode: max vertical resolution in px (default: 480)")
    ap.add_argument("--fps", type=float, default=DEFAULT_FPS,
                    help="video mode: frames per second (default: 0.5)")
    ap.add_argument("--max-chunk-minutes", type=float, default=DEFAULT_MAX_CHUNK_MINUTES,
                    help="video mode: max minutes per chunk (default: 20)")
    ap.add_argument("--max-chunk-mb", type=float, default=DEFAULT_MAX_CHUNK_MB,
                    help="video mode: max MiB per chunk (default: 16)")
    ap.add_argument("--force", action="store_true", help="bypass cached outputs")
    ap.add_argument("--json", action="store_true", dest="as_json", help="print JSON output")
    args = ap.parse_args()

    out_root = (args.out if args.out is not None else default_cache_dir()).resolve()
    results: list[dict] = []
    try:
        for url in args.urls:
            if args.mode == "video":
                res = ingest_video(
                    url,
                    out_root,
                    max_height=args.max_height,
                    fps=args.fps,
                    max_chunk_minutes=args.max_chunk_minutes,
                    max_chunk_mb=args.max_chunk_mb,
                    force=args.force,
                )
            else:
                res = ingest_transcript(
                    url,
                    out_root,
                    audio=args.audio,
                    engine_choice=args.engine,
                    lang=args.lang,
                    force=args.force,
                )
            results.append(res)
    except IngestError as e:
        sys.exit(str(e))

    if args.as_json:
        print(json.dumps(results[0] if len(results) == 1 else results, ensure_ascii=False, indent=2))
    else:
        for res in results:
            if res["mode"] == "video":
                print(format_video_output(res))
            else:
                print(res["transcript_path"])


if __name__ == "__main__":
    main()
