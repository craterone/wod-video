"""验证强制重新生成参数（-f / --force / --allow-duplicate）在各入口的行为。"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import generate_and_send  # noqa: E402
import main as fetch_main  # noqa: E402
import publish_state  # noqa: E402
import run as run_module  # noqa: E402
import wod_source  # noqa: E402
from transcript import Transcript  # noqa: E402


class _FakeWodSource:
    def __init__(self, episode: wod_source.WodEpisode) -> None:
        self._episode = episode

    def fetch(self) -> wod_source.WodEpisode:
        return self._episode


class _FakeTranscriptSource:
    def load(self, *, audio_path: Path | None = None, headword: str = "") -> Transcript:
        return Transcript(
            text="babel",
            words=[{"word": "babel", "start": 0.5, "end": 1.0}],
            source="fake",
        )


class ForceRegenerateTests(unittest.TestCase):
    """测试重复期次报错提示及 -f / --force / --allow-duplicate 强制生成行为。"""

    def _make_episode(self, tmp_dir: Path) -> wod_source.WodEpisode:
        audio = tmp_dir / "audio.mp3"
        audio.write_bytes(b"fake-mp3-data")
        return wod_source.WodEpisode(
            word="babel",
            date="2026-12-30",
            audio_path=audio,
            episode_id="9039",
        )

    def test_run_raises_duplicate_by_default_and_allows_with_force(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            state_path = tmp_dir / ".publish_state.json"
            lock_path = tmp_dir / ".publish_state.lock"
            episode = self._make_episode(tmp_dir)

            with (
                mock.patch.object(publish_state, "STATE_PATH", state_path),
                mock.patch.object(publish_state, "LOCK_PATH", lock_path),
                mock.patch.object(run_module, "DATA", tmp_dir),
                mock.patch.object(run_module, "notify_wecom_error") as mock_notify,
            ):
                publish_state.record_generated_episode(
                    episode.episode_key,
                    word=episode.word,
                    wod_date=episode.date,
                    video_name=episode.output_filename,
                    episode_id=episode.episode_id,
                )

                # 默认情况应抛出 DuplicateEpisodeError 且提示 --force
                with self.assertRaises(wod_source.DuplicateEpisodeError) as ctx:
                    run_module.run(
                        wod_source=_FakeWodSource(episode),
                        transcript_source=_FakeTranscriptSource(),
                        notify_on_error=True,
                    )
                self.assertIn("--force", str(ctx.exception))
                mock_notify.assert_called_once()

                # 传入 force=True 应跳过重复检测并完成生成
                def _fake_compress(_raw: Path, out: Path) -> Path:
                    out.write_bytes(b"compressed-video")
                    return out

                raw_mp4 = tmp_dir / "wod_video.mp4"
                raw_mp4.write_bytes(b"raw-video")

                with (
                    mock.patch.object(
                        run_module,
                        "build_three_stage_video",
                        return_value=raw_mp4,
                    ) as mock_build,
                    mock.patch.object(
                        run_module,
                        "compress_final_video",
                        side_effect=_fake_compress,
                    ) as mock_compress,
                ):
                    result = run_module.run(
                        force=True,
                        wod_source=_FakeWodSource(episode),
                        transcript_source=_FakeTranscriptSource(),
                        notify_on_error=True,
                    )

                self.assertEqual(result, tmp_dir / "babel_2026_12_30.mp4")
                self.assertTrue(result.is_file())
                mock_build.assert_called_once()
                mock_compress.assert_called_once()
                # notify_wecom_error 不应再次被调用
                self.assertEqual(mock_notify.call_count, 1)

    def test_twig_api_source_duplicate_message_mentions_force(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            state_path = tmp_dir / ".publish_state.json"
            lock_path = tmp_dir / ".publish_state.lock"
            payload = {
                "episode": {
                    "id": "9039",
                    "title": "babel",
                    "publishedAt": "2026-12-30T05:00:01Z",
                },
                "audio": {"url": "https://example.com/audio.mp3"},
                "subtitle": {"url": "https://example.com/sub.json"},
                "xml": "",
            }
            fake_response = mock.Mock()
            fake_response.raise_for_status.return_value = None
            fake_response.json.return_value = payload

            with (
                mock.patch.object(publish_state, "STATE_PATH", state_path),
                mock.patch.object(publish_state, "LOCK_PATH", lock_path),
                mock.patch.object(wod_source.requests, "get", return_value=fake_response),
            ):
                publish_state.record_generated_episode(
                    "episode:9039",
                    word="babel",
                    wod_date="2026-12-30",
                    video_name="babel_2026_12_30.mp4",
                    episode_id="9039",
                )
                source = wod_source.TwigApiSource(
                    api_url="https://example.com/latest",
                    api_key="test-token",
                    data_dir=tmp_dir,
                    check_duplicate=True,
                )
                with self.assertRaises(wod_source.DuplicateEpisodeError) as ctx:
                    source.fetch()
                self.assertIn("--force", str(ctx.exception))

    def test_run_cli_accepts_short_force_long_force_and_allow_duplicate(self) -> None:
        for flag in ("-f", "--force", "--allow-duplicate"):
            with self.subTest(flag=flag):
                with mock.patch.object(run_module, "run") as mock_run:
                    with mock.patch.object(sys, "argv", ["run.py", flag]):
                        run_module.main()
                self.assertTrue(mock_run.call_args.kwargs["allow_duplicate"])

    def test_generate_and_send_force_kwarg_and_cli_flags(self) -> None:
        fake_video = Path("/tmp/babel_2026_12_30.mp4")
        with (
            mock.patch.object(generate_and_send, "run", return_value=fake_video) as mock_run,
            mock.patch.object(generate_and_send, "send_video"),
            mock.patch.object(generate_and_send, "upload_bilibili"),
        ):
            generate_and_send.generate_and_send(force=True, wecom_only=True)
        self.assertTrue(mock_run.call_args.kwargs["allow_duplicate"])

        for flag in ("-f", "--force", "--allow-duplicate"):
            with self.subTest(flag=flag):
                with mock.patch.object(generate_and_send, "generate_and_send") as mock_exec:
                    with mock.patch.object(sys, "argv", ["generate_and_send.py", flag]):
                        generate_and_send.main()
                self.assertTrue(mock_exec.call_args.kwargs["allow_duplicate"])

    def test_fetch_main_cli_accepts_force_flags(self) -> None:
        fake_episode = wod_source.WodEpisode(
            word="babel",
            date="2026-12-30",
            audio_path=Path("/tmp/audio.mp3"),
            subtitle_url="https://example.com/sub.json",
            episode_id="9039",
        )
        for flag in ("-f", "--force", "--allow-duplicate"):
            with self.subTest(flag=flag):
                fake_source_instance = mock.Mock()
                fake_source_instance.fetch.return_value = fake_episode
                fake_transcript_instance = mock.Mock()
                fake_transcript_instance.load.return_value = Transcript(
                    text="babel",
                    words=[{"word": "babel", "start": 0.1, "end": 0.5}],
                    source="fake",
                )
                with (
                    mock.patch.object(
                        fetch_main,
                        "TwigApiSource",
                        return_value=fake_source_instance,
                    ) as mock_source_cls,
                    mock.patch.object(
                        fetch_main,
                        "SubtitleJsonTranscriptSource",
                        return_value=fake_transcript_instance,
                    ),
                    mock.patch.object(sys, "argv", ["main.py", flag]),
                ):
                    fetch_main.main()
                self.assertFalse(mock_source_cls.call_args.kwargs["check_duplicate"])

    def test_cron_daily_sh_syntax_and_force_flags(self) -> None:
        script = ROOT / "cron_daily.sh"
        syntax_check = subprocess.run(
            ["bash", "-n", str(script)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(syntax_check.returncode, 0, syntax_check.stderr)
        content = script.read_text(encoding="utf-8")
        self.assertIn("-f|--force|--allow-duplicate)", content)
        self.assertIn("EXTRA_ARGS+=(--force)", content)


if __name__ == "__main__":
    unittest.main()
