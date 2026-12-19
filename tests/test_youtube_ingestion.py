"""Unit tests for the youtube-ingestion plugin scripts (no network or model downloads)."""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT / "plugins/youtube-ingestion/skills/youtube-ingestion/scripts"
INGEST_SCRIPT = SCRIPTS_DIR / "yt_ingest.py"
ASR_SCRIPT = SCRIPTS_DIR / "yt_asr.py"


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


yt_ingest = _load_module("yt_ingest_under_test", INGEST_SCRIPT)
yt_asr = _load_module("yt_asr_under_test", ASR_SCRIPT)


def _parse_pep723_dependencies(script_path: Path) -> list[str]:
    header = script_path.read_text(encoding="utf-8").split("# /// script\n", 1)[1].split("# ///", 1)[0]
    metadata = "\n".join(line.removeprefix("# ") for line in header.splitlines())
    assignments = ast.parse("dependencies =" + metadata.split("dependencies =", 1)[1]).body
    return next(
        ast.literal_eval(item.value)
        for item in assignments
        if isinstance(item, ast.Assign)
        and isinstance(item.targets[0], ast.Name)
        and item.targets[0].id == "dependencies"
    )


class DependencySelectionTest(unittest.TestCase):
    def test_ingest_script_depends_only_on_yt_dlp(self):
        deps = _parse_pep723_dependencies(INGEST_SCRIPT)
        self.assertEqual(deps, ["yt-dlp[default]"])

    def test_asr_script_selects_speech_backends_for_every_supported_platform(self):
        dependencies = _parse_pep723_dependencies(ASR_SCRIPT)
        for system, machine, expected in (
            ("darwin", "arm64", {"mlx-whisper", "parakeet-mlx"}),
            ("darwin", "x86_64", {"faster-whisper"}),
            ("linux", "x86_64", {"faster-whisper", "onnx-asr"}),
            ("linux", "aarch64", {"faster-whisper", "onnx-asr"}),
            ("win32", "AMD64", {"faster-whisper", "onnx-asr"}),
        ):
            with self.subTest(system=system, machine=machine):
                selected = set()
                for requirement in dependencies:
                    package, separator, marker = requirement.partition(";")
                    if not separator or eval(
                        marker.strip(),
                        {"__builtins__": {}},
                        {"sys_platform": system, "platform_machine": machine},
                    ):
                        selected.add(package.strip().split("<", 1)[0])
                self.assertEqual(selected & {"mlx-whisper", "faster-whisper", "parakeet-mlx", "onnx-asr"}, expected)
                if "faster-whisper" in expected:
                    self.assertIn("av", selected)
                if "onnx-asr" in expected:
                    self.assertLessEqual({"onnxruntime", "huggingface_hub"}, selected)


class AsrSelectionTest(unittest.TestCase):
    def test_pick_engine_routes_languages_and_respects_overrides_without_empty_env_bug(self):
        def fake_installed(mod: str) -> bool:
            return mod in {"onnx_asr", "faster_whisper"}

        with mock.patch.object(yt_asr, "installed", side_effect=fake_installed):
            with mock.patch.dict(os.environ, {"YT_PARAKEET_MODEL": "", "YT_WHISPER_MODEL": ""}, clear=False):
                self.assertEqual(yt_asr.pick_engine("auto", "en-US"), ("onnx_asr", "nemo-parakeet-tdt-0.6b-v2"))
                self.assertEqual(yt_asr.pick_engine("auto", "de"), ("onnx_asr", "nemo-parakeet-tdt-0.6b-v3"))
                self.assertEqual(yt_asr.pick_engine("auto", "ja"), ("faster_whisper", "large-v3-turbo"))
                self.assertEqual(yt_asr.pick_engine("whisper", "en"), ("faster_whisper", "large-v3-turbo"))
            with mock.patch.dict(os.environ, {"YT_PARAKEET_MODEL": "custom-pk", "YT_WHISPER_MODEL": "custom-wh"}, clear=False):
                self.assertEqual(yt_asr.pick_engine("auto", "en"), ("onnx_asr", "custom-pk"))
                self.assertEqual(yt_asr.pick_engine("whisper", "en"), ("faster_whisper", "custom-wh"))

    def test_pick_engine_whisper_choice_skips_parakeet_probe_and_intel_mac_rejects_parakeet(self):
        checked: list[str] = []

        def fake_installed(mod: str) -> bool:
            checked.append(mod)
            return mod == "faster_whisper"

        with mock.patch.object(yt_asr, "installed", side_effect=fake_installed):
            self.assertEqual(yt_asr.pick_engine("whisper", "en")[0], "faster_whisper")
            self.assertNotIn("parakeet_mlx", checked)
            self.assertNotIn("onnx_asr", checked)
            with self.assertRaises(SystemExit) as ctx:
                yt_asr.pick_engine("parakeet", "en")
            self.assertIn("Intel Macs", str(ctx.exception))


class CachePathTest(unittest.TestCase):
    def test_posix_cache_defaults_and_xdg_validation(self):
        home = Path("/home/tester")
        self.assertEqual(
            yt_ingest.default_cache_dir(env={}, platform="linux", home=home),
            Path("/home/tester/.cache/rickdiculousli-tools/youtube-ingestion"),
        )
        self.assertEqual(
            yt_ingest.default_cache_dir(env={"XDG_CACHE_HOME": "/var/cache/user"}, platform="linux", home=home),
            Path("/var/cache/user/rickdiculousli-tools/youtube-ingestion"),
        )
        for bad in ("", "   ", "relative/cache", "./cache"):
            self.assertEqual(
                yt_ingest.default_cache_dir(env={"XDG_CACHE_HOME": bad}, platform="linux", home=home),
                Path("/home/tester/.cache/rickdiculousli-tools/youtube-ingestion"),
                bad,
            )

    def test_windows_cache_defaults_and_overrides(self):
        home = Path("/Users/tester")
        self.assertEqual(
            yt_ingest.default_cache_dir(env={"LOCALAPPDATA": "C:\\Users\\tester\\AppData\\Local"}, platform="win32", home=home),
            Path("C:\\Users\\tester\\AppData\\Local") / "rickdiculousli-tools" / "youtube-ingestion" / "cache",
        )
        self.assertEqual(
            yt_ingest.default_cache_dir(env={"XDG_CACHE_HOME": "D:\\cache"}, platform="win32", home=home),
            Path("D:\\cache") / "rickdiculousli-tools" / "youtube-ingestion",
        )
        self.assertEqual(
            yt_ingest.default_cache_dir(env={"LOCALAPPDATA": "relative\\dir"}, platform="win32", home=home),
            home / "AppData" / "Local" / "rickdiculousli-tools" / "youtube-ingestion" / "cache",
        )


class UrlAndCaptionTest(unittest.TestCase):
    def test_canonicalizes_single_youtube_urls_and_strips_playlist_params(self):
        vid = "abc123XYZ00"
        expected = f"https://www.youtube.com/watch?v={vid}"
        for url in (
            f"https://www.youtube.com/watch?v={vid}",
            f"https://www.youtube.com/watch?v={vid}&list=PL12345&index=2",
            f"https://m.youtube.com/watch?list=PL12345&v={vid}&t=30s",
            f"https://music.youtube.com/watch?v={vid}",
            f"https://youtu.be/{vid}?si=xyz&list=PL12345",
            f"https://www.youtu.be/{vid}",
            f"https://www.youtube.com/shorts/{vid}",
            f"https://www.youtube.com/live/{vid}",
            f"https://www.youtube.com/embed/{vid}",
        ):
            self.assertEqual(yt_ingest.canonicalize_url(url), expected, url)

    def test_refuses_playlists_channels_and_profiles(self):
        for bad in (
            "https://www.youtube.com/playlist?list=PL12345",
            "https://www.youtube.com/@channelname",
            "https://www.youtube.com/channel/UCabcdefghijklmno",
            "https://vimeo.com/channels/staffpicks",
            "https://x.com/someone",
            "https://soundcloud.com/artist/sets/album",
            "https://podcasts.apple.com/us/podcast/show/id123456",
            "ftp://example.com/video.mp4",
            "not a url",
        ):
            with self.assertRaises(yt_ingest.IngestError, msg=bad):
                yt_ingest.canonicalize_url(bad)

    def test_accepts_other_single_media_urls(self):
        for good in (
            "https://vimeo.com/123456789",
            "https://x.com/user/status/1234567890123",
            "https://x.com/i/web/status/1234567890123",
            "https://soundcloud.com/artist/track-name",
            "https://podcasts.apple.com/us/podcast/show/id123456?i=999",
            "https://example.com/media/talk.mp4",
        ):
            self.assertTrue(yt_ingest.canonicalize_url(good).startswith("https://"), good)
        self.assertEqual(yt_ingest.canonicalize_url("https://player.vimeo.com/video/123456"), "https://vimeo.com/123456")

    def test_cache_key_prevents_path_traversal_and_pins_youtube_id(self):
        self.assertEqual(
            yt_ingest.cache_key_for({"id": "../../etc/passwd"}, "https://www.youtube.com/watch?v=abc123XYZ00"),
            "abc123XYZ00",
        )
        key = yt_ingest.cache_key_for({"extractor": "/", "id": ".."}, "https://example.com/v")
        self.assertTrue(key.startswith("media-"))
        self.assertNotIn("..", key)
        self.assertEqual(
            yt_ingest.cache_key_for({"extractor_key": "Vimeo", "id": "12345"}, "https://vimeo.com/12345"),
            "vimeo-12345",
        )

    def test_caption_language_matching_prefers_exact_then_orig_then_regional(self):
        self.assertEqual(yt_ingest.match_caption_lang({"en": [], "en-orig": [], "en-US": []}, "en"), "en")
        self.assertEqual(yt_ingest.match_caption_lang({"en-US": [], "en-orig": []}, "en"), "en-orig")
        self.assertEqual(yt_ingest.match_caption_lang({"en-GB": [], "en-US": []}, "en"), "en-GB")
        self.assertEqual(yt_ingest.match_caption_lang({"zh-Hans": [], "ja": []}, "zh"), "zh-Hans")
        self.assertIsNone(yt_ingest.match_caption_lang({"es": [], "fr": []}, "en"))

    def test_fetch_metadata_rejects_playlists_and_active_live_streams(self):
        for payload, needle in (
            ({"_type": "playlist", "entries": []}, "playlists and channels"),
            ({"id": "abc123XYZ00", "is_live": True}, "active live streams"),
            ({"id": "abc123XYZ00", "live_status": "is_live"}, "active live streams"),
        ):
            runner = lambda cmd, _p=payload: subprocess.CompletedProcess(cmd, 0, json.dumps(_p) + "\n", "")
            with self.assertRaises(yt_ingest.IngestError) as ctx:
                yt_ingest.fetch_metadata("https://www.youtube.com/watch?v=abc123XYZ00", runner=runner)
            self.assertIn(needle, str(ctx.exception))


class ProbeChunkAndFfmpegTest(unittest.TestCase):
    def test_parse_probe_ignores_attached_pic_streams(self):
        raw = json.dumps({
            "format": {"duration": "125.5"},
            "streams": [
                {"codec_type": "video", "disposition": {"attached_pic": 1}, "width": 500, "height": 500},
                {"codec_type": "audio"},
            ],
        })
        info = yt_ingest.parse_probe(raw)
        self.assertFalse(info.has_video)
        self.assertTrue(info.has_audio)
        self.assertAlmostEqual(info.duration_s or 0.0, 125.5)

    def test_plan_chunks_splits_over_20_min_with_overlap(self):
        self.assertEqual(yt_ingest.plan_chunks(900.0, max_chunk_s=1200.0), [(0.0, 900.0)])
        windows = yt_ingest.plan_chunks(2700.0, max_chunk_s=1200.0, overlap_s=30.0)
        self.assertEqual(windows, [(0.0, 1200.0), (1170.0, 2370.0), (2340.0, 2700.0)])

    def test_build_ffmpeg_cmd_excludes_attached_pic_and_supports_audio_only(self):
        vcmd = yt_ingest.build_ffmpeg_cmd(
            Path("in.webm"), Path("out.mp4"), has_video=True, has_audio=True,
            max_height=480, fps=0.5, start_s=120.0, duration_s=600.0, ffmpeg_bin="/usr/bin/ffmpeg",
        )
        self.assertIn("0:V:0", vcmd)
        self.assertNotIn("0:v:0", vcmd)
        self.assertIn("-ss", vcmd)
        self.assertIn("-t", vcmd)
        self.assertIn("fps=0.5,scale=-2:'min(480,ih)',pad=ceil(iw/2)*2:ceil(ih/2)*2", vcmd)
        self.assertIn("24k", vcmd)

        acmd = yt_ingest.build_ffmpeg_cmd(
            Path("in.opus"), Path("out.m4a"), has_video=False, has_audio=True, ffmpeg_bin="/usr/bin/ffmpeg",
        )
        self.assertIn("-vn", acmd)
        self.assertIn("32k", acmd)


class IngestPipelineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="yt-ingest-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_transcript_mode_uses_orig_captions_normalizes_lang_cleans_json3_and_caches(self):
        vid = "abc123XYZ00"
        url = f"https://www.youtube.com/watch?v={vid}&list=PLignored"
        meta = {
            "id": vid,
            "title": "Architecture Review",
            "channel": "Eng Channel",
            "upload_date": "20261201",
            "duration": 180,
            "webpage_url": f"https://www.youtube.com/watch?v={vid}",
            "subtitles": {},
            "automatic_captions": {"en-orig": [{"ext": "json3"}]},
        }
        calls: list[list[str]] = []

        def fake_runner(cmd, **_kw):
            calls.append(cmd)
            if "--dump-single-json" in cmd:
                return subprocess.CompletedProcess(cmd, 0, json.dumps(meta) + "\n", "")
            if "--write-auto-sub" in cmd:
                self.assertIn("--no-playlist", cmd)
                self.assertEqual(cmd[cmd.index("--sub-lang") + 1], "en-orig")
                out_tmpl = Path(cmd[cmd.index("-o") + 1])
                json3 = out_tmpl.parent / "vid.en-orig.json3"
                json3.write_text(json.dumps({
                    "events": [
                        {"tStartMs": 0, "segs": [{"utf8": "Welcome to the review."}]},
                        {"tStartMs": 20000, "segs": [{"utf8": "Revenue grew 18 percent."}]},
                    ]
                }), encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            raise AssertionError(f"unexpected command: {cmd}")

        res1 = yt_ingest.ingest_transcript(url, self.tmp, lang="EN", runner=fake_runner, sleep=lambda _: None)
        self.assertFalse(res1["cached"])
        self.assertEqual(res1["lang"], "en")
        self.assertTrue(res1["from_captions"])
        transcript_path = Path(res1["transcript_path"])
        self.assertIn("[00:00] Welcome to the review.", transcript_path.read_text(encoding="utf-8"))
        self.assertEqual(list((self.tmp / vid).glob("*.json3")), [])
        self.assertEqual(len(calls), 2)

        # Second call with normalized lang reuses cache and preserves schema including "lang".
        res2 = yt_ingest.ingest_transcript(url, self.tmp, lang="en", runner=fake_runner, sleep=lambda _: None)
        self.assertTrue(res2["cached"])
        self.assertEqual(res2["lang"], "en")
        self.assertEqual(len(calls), 2)

    def test_caption_429_retries_once_and_vtt_fallback_parses(self):
        vid = "vttRetry123"
        url = f"https://www.youtube.com/watch?v={vid}"
        meta = {
            "id": vid,
            "title": "VTT Talk",
            "channel": "Demo",
            "upload_date": "20261202",
            "duration": 60,
            "subtitles": {"en": [{"ext": "vtt"}]},
            "automatic_captions": {},
        }
        sleeps: list[int] = []
        sub_attempts = 0

        def fake_runner(cmd, **_kw):
            nonlocal sub_attempts
            if "--dump-single-json" in cmd:
                return subprocess.CompletedProcess(cmd, 0, json.dumps(meta) + "\n", "")
            if "--write-sub" in cmd:
                sub_attempts += 1
                if sub_attempts == 1:
                    return subprocess.CompletedProcess(cmd, 1, "", "ERROR: HTTP Error 429: Too Many Requests")
                out_tmpl = Path(cmd[cmd.index("-o") + 1])
                (out_tmpl.parent / "vid.en.vtt").write_text(
                    "WEBVTT\n\n00:00:01.000 --> 00:00:05.000\n<c>Hello</c> world\n\n"
                    "00:00:22.000 --> 00:00:25.000\nSecond block\n",
                    encoding="utf-8",
                )
                return subprocess.CompletedProcess(cmd, 0, "", "")
            raise AssertionError(f"unexpected command: {cmd}")

        res = yt_ingest.ingest_transcript(url, self.tmp, runner=fake_runner, sleep=sleeps.append)
        self.assertEqual(sleeps, [20])
        self.assertEqual(res["engine"], "human captions")
        text = Path(res["transcript_path"]).read_text(encoding="utf-8")
        self.assertIn("[00:01] Hello world", text)
        self.assertIn("[00:22] Second block", text)

    def test_corrupt_json3_falls_through_and_audio_never_refuses_cached_asr(self):
        vid = "noCaps12345"
        url = f"https://www.youtube.com/watch?v={vid}"
        meta = {
            "id": vid,
            "title": "No Captions Talk",
            "uploader": "Speaker",
            "upload_date": "20261205",
            "duration": 90,
            "language": "de",
            "webpage_url": url,
            "subtitles": {"de": [{"ext": "json3"}]},
            "automatic_captions": {},
        }
        fake_asr = self.tmp / "yt_asr.py"
        fake_asr.write_text("# stub\n", encoding="utf-8")

        def fake_runner(cmd, **_kw):
            if "--dump-single-json" in cmd:
                return subprocess.CompletedProcess(cmd, 0, json.dumps(meta) + "\n", "")
            if "--write-sub" in cmd:
                out_tmpl = Path(cmd[cmd.index("-o") + 1])
                (out_tmpl.parent / "vid.de.json3").write_text("{corrupt", encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if "-f" in cmd and "bestaudio/b" in cmd:
                out_tmpl = Path(cmd[cmd.index("-o") + 1])
                (out_tmpl.parent / "audio.m4a").write_bytes(b"fake-audio")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if str(fake_asr) in cmd:
                self.assertEqual(cmd[cmd.index("--lang") + 1], "de")
                out_json = Path(cmd[cmd.index("--out-json") + 1])
                out_json.write_text(json.dumps({
                    "engine": "onnx_asr nemo-parakeet-tdt-0.6b-v3, audio only",
                    "segments": [[0.0, "Hallo Welt"], [21.0, "Zweiter Abschnitt"]],
                }), encoding="utf-8")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            raise AssertionError(f"unexpected command: {cmd}")

        res = yt_ingest.ingest_transcript(url, self.tmp, lang="de", runner=fake_runner, asr_script=fake_asr)
        self.assertFalse(res["from_captions"])
        self.assertEqual(res["engine"], "onnx_asr nemo-parakeet-tdt-0.6b-v3, audio only")

        # --audio never must NOT return the cached ASR transcript.
        with self.assertRaises(yt_ingest.IngestError) as ctx:
            yt_ingest.ingest_transcript(url, self.tmp, lang="de", audio="never", runner=fake_runner, asr_script=fake_asr)
        self.assertIn("--audio never", str(ctx.exception))

    def test_video_mode_splits_oversized_chunk_caches_and_recovers_unknown_duration(self):
        vid = "vidChunk123"
        url = f"https://youtu.be/{vid}"
        meta = {
            "id": vid,
            "title": "Quarterly Slides",
            "channel": "Demo",
            "upload_date": "20261210",
            "duration": None,
            "webpage_url": f"https://www.youtube.com/watch?v={vid}",
        }
        calls: list[list[str]] = []

        def fake_runner(cmd, **_kw):
            calls.append(cmd)
            if "--dump-single-json" in cmd:
                return subprocess.CompletedProcess(cmd, 0, json.dumps(meta) + "\n", "")
            if "-f" in cmd and any("height<=" in a for a in cmd):
                out_tmpl = Path(cmd[cmd.index("-o") + 1])
                (out_tmpl.parent / "source.mp4").write_bytes(b"0" * 512)
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if cmd[0] == "/fake/ffprobe":
                target = Path(cmd[-1]).name
                # Source has unknown duration; transcoded part recovers 600s.
                dur = None if target == "source.mp4" else "600.0"
                return subprocess.CompletedProcess(
                    cmd, 0,
                    json.dumps({
                        "format": {"duration": dur},
                        "streams": [
                            {"codec_type": "video", "width": 1280, "height": 720},
                            {"codec_type": "audio"},
                        ],
                    }),
                    "",
                )
            if cmd[0] == "/fake/ffmpeg":
                dst = Path(cmd[-1])
                size = 240 if "-t" not in cmd else 60
                dst.write_bytes(b"x" * size)
                return subprocess.CompletedProcess(cmd, 0, "", "")
            raise AssertionError(f"unexpected command: {cmd}")

        res1 = yt_ingest.ingest_video(
            url,
            self.tmp,
            max_chunk_mb=100 / (1024 * 1024),
            runner=fake_runner,
            ffmpeg_bin="/fake/ffmpeg",
            ffprobe_bin="/fake/ffprobe",
        )
        self.assertFalse(res1["cached"])
        self.assertEqual(res1["media_kind"], "video")
        self.assertAlmostEqual(res1["duration_s"], 600.0)
        self.assertGreaterEqual(len(res1["chunks"]), 2)
        formatted = yt_ingest.format_video_output(res1)
        self.assertIn("duration: 10:00", formatted)
        self.assertIn("fps: 0.5", formatted)

        before = len(calls)
        res2 = yt_ingest.ingest_video(
            url,
            self.tmp,
            max_chunk_mb=100 / (1024 * 1024),
            runner=fake_runner,
            ffmpeg_bin="/fake/ffmpeg",
            ffprobe_bin="/fake/ffprobe",
        )
        self.assertTrue(res2["cached"])
        self.assertEqual(len(calls), before)

        # Changing max_height invalidates the cache without needing --force.
        res3 = yt_ingest.ingest_video(
            url,
            self.tmp,
            max_height=720,
            max_chunk_mb=100 / (1024 * 1024),
            runner=fake_runner,
            ffmpeg_bin="/fake/ffmpeg",
            ffprobe_bin="/fake/ffprobe",
        )
        self.assertFalse(res3["cached"])
        self.assertGreater(len(calls), before)

        # Corrupt manifest falls back cleanly instead of raising AttributeError.
        (self.tmp / vid / "manifest.json").write_text(json.dumps({
            "max_height": 720, "fps": 0.5, "max_chunk_minutes": 20.0,
            "max_chunk_bytes": 100, "chunks": ["not-a-dict"],
        }), encoding="utf-8")
        res4 = yt_ingest.ingest_video(
            url,
            self.tmp,
            max_height=720,
            max_chunk_mb=100 / (1024 * 1024),
            runner=fake_runner,
            ffmpeg_bin="/fake/ffmpeg",
            ffprobe_bin="/fake/ffprobe",
        )
        self.assertFalse(res4["cached"])

    def test_video_mode_audio_only_outputs_m4a_and_omits_fps(self):
        url = "https://example.com/podcast/episode.mp3"
        meta = {"id": "ep42", "extractor": "generic", "title": "Macro Pod", "uploader": "Host", "duration": 120}

        def fake_runner(cmd, **_kw):
            if "--dump-single-json" in cmd:
                return subprocess.CompletedProcess(cmd, 0, json.dumps(meta) + "\n", "")
            if "-f" in cmd:
                out_tmpl = Path(cmd[cmd.index("-o") + 1])
                (out_tmpl.parent / "source.mp3").write_bytes(b"mp3data")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if cmd[0] == "/fake/ffprobe":
                return subprocess.CompletedProcess(
                    cmd, 0,
                    json.dumps({"format": {"duration": "120.0"}, "streams": [{"codec_type": "audio"}]}),
                    "",
                )
            if cmd[0] == "/fake/ffmpeg":
                Path(cmd[-1]).write_bytes(b"m4adata")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            raise AssertionError(f"unexpected command: {cmd}")

        res = yt_ingest.ingest_video(url, self.tmp, runner=fake_runner, ffmpeg_bin="/fake/ffmpeg", ffprobe_bin="/fake/ffprobe")
        self.assertEqual(res["media_kind"], "audio")
        self.assertTrue(res["chunks"][0]["path"].endswith(".m4a"))
        formatted = yt_ingest.format_video_output(res)
        self.assertNotIn("fps:", formatted)


if __name__ == "__main__":
    unittest.main()
