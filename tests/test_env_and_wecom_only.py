"""验证 .env 加载器与 generate_and_send 的仅发送企业微信（--wecom-only / WECOM_ONLY）逻辑。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import env_loader  # noqa: E402
import generate_and_send  # noqa: E402


class EnvLoaderTests(unittest.TestCase):
    """测试 .env 解析、环境变量加载优先级与布尔标记解析。"""

    def test_parse_env_text_handles_quotes_exports_comments_and_hashes(self) -> None:
        raw = """
        # full line comment
        TWIG_API_KEY=plain-key # inline comment
        export GROQ_API_KEY="quoted\\nvalue\\"ok\\""
        WECOM_WEBHOOK_KEY='single#quoted'
        TWIG_API_URL=https://example.com/path#frag
        EMPTY_VAL=
        INVALID KEY=ignored
        """
        parsed = env_loader.parse_env_text(raw)
        self.assertEqual(parsed["TWIG_API_KEY"], "plain-key")
        self.assertEqual(parsed["GROQ_API_KEY"], 'quoted\nvalue"ok"')
        self.assertEqual(parsed["WECOM_WEBHOOK_KEY"], "single#quoted")
        self.assertEqual(parsed["TWIG_API_URL"], "https://example.com/path#frag")
        self.assertEqual(parsed["EMPTY_VAL"], "")
        self.assertNotIn("INVALID KEY", parsed)

    def test_load_dotenv_respects_existing_env_unless_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "\ufeffTEST_ENV_A=from_dotenv\nTEST_ENV_B=from_dotenv\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"TEST_ENV_A": "from_shell"}, clear=False):
                os.environ.pop("TEST_ENV_B", None)
                loaded = env_loader.load_dotenv(env_file)
                self.assertEqual(loaded, {"TEST_ENV_B": "from_dotenv"})
                self.assertEqual(os.environ["TEST_ENV_A"], "from_shell")
                self.assertEqual(os.environ["TEST_ENV_B"], "from_dotenv")

                loaded_override = env_loader.load_dotenv(env_file, override=True)
                self.assertEqual(
                    loaded_override,
                    {"TEST_ENV_A": "from_dotenv", "TEST_ENV_B": "from_dotenv"},
                )
                self.assertEqual(os.environ["TEST_ENV_A"], "from_dotenv")

    def test_load_dotenv_missing_file_returns_empty_dict(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "does_not_exist.env"
            self.assertEqual(env_loader.load_dotenv(missing), {})

    def test_env_flag_parses_truthy_and_falsy(self) -> None:
        with mock.patch.dict(os.environ, {"WECOM_ONLY": "true"}, clear=False):
            self.assertTrue(env_loader.env_flag("WECOM_ONLY"))
        with mock.patch.dict(os.environ, {"WECOM_ONLY": "1"}, clear=False):
            self.assertTrue(env_loader.env_flag("WECOM_ONLY"))
        with mock.patch.dict(os.environ, {"WECOM_ONLY": "false"}, clear=False):
            self.assertFalse(env_loader.env_flag("WECOM_ONLY", default=True))
        with mock.patch.dict(os.environ, {"WECOM_ONLY": ""}, clear=False):
            self.assertFalse(env_loader.env_flag("WECOM_ONLY", default=False))


class GenerateAndSendWecomOnlyTests(unittest.TestCase):
    """测试 generate_and_send 默认发布与仅发送微信模式。"""

    def test_default_publishes_to_both_wecom_and_bilibili(self) -> None:
        fake_video = Path("/tmp/stoic_2026_12_30.mp4")
        with (
            mock.patch.object(generate_and_send, "run", return_value=fake_video) as mock_run,
            mock.patch.object(generate_and_send, "send_video") as mock_wecom,
            mock.patch.object(generate_and_send, "upload_bilibili") as mock_bili,
        ):
            result = generate_and_send.generate_and_send(refresh_vocab=True)

        self.assertEqual(result, fake_video)
        mock_run.assert_called_once()
        mock_wecom.assert_called_once_with(fake_video)
        mock_bili.assert_called_once_with(fake_video)

    def test_wecom_only_skips_bilibili(self) -> None:
        fake_video = Path("/tmp/stoic_2026_12_30.mp4")
        with (
            mock.patch.object(generate_and_send, "run", return_value=fake_video) as mock_run,
            mock.patch.object(generate_and_send, "send_video") as mock_wecom,
            mock.patch.object(generate_and_send, "upload_bilibili") as mock_bili,
        ):
            result = generate_and_send.generate_and_send(wecom_only=True)

        self.assertEqual(result, fake_video)
        mock_run.assert_called_once()
        mock_wecom.assert_called_once_with(fake_video)
        mock_bili.assert_not_called()

    def test_cli_wecom_only_flag_and_env_var(self) -> None:
        with mock.patch.object(generate_and_send, "generate_and_send") as mock_exec:
            with mock.patch.dict(os.environ, {"WECOM_ONLY": ""}, clear=False):
                with mock.patch.object(sys, "argv", ["generate_and_send.py", "--wecom-only"]):
                    generate_and_send.main()
            self.assertTrue(mock_exec.call_args.kwargs["wecom_only"])

        with mock.patch.object(generate_and_send, "generate_and_send") as mock_exec:
            with mock.patch.dict(os.environ, {"WECOM_ONLY": "1"}, clear=False):
                with mock.patch.object(sys, "argv", ["generate_and_send.py"]):
                    generate_and_send.main()
            self.assertTrue(mock_exec.call_args.kwargs["wecom_only"])

        with mock.patch.object(generate_and_send, "generate_and_send") as mock_exec:
            with mock.patch.dict(os.environ, {"WECOM_ONLY": "false"}, clear=False):
                with mock.patch.object(sys, "argv", ["generate_and_send.py"]):
                    generate_and_send.main()
            self.assertFalse(mock_exec.call_args.kwargs["wecom_only"])


if __name__ == "__main__":
    unittest.main()
