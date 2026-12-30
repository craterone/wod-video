"""验证小红书标题/正文生成、打卡天数持久自增与 WeCom 发送完整流程。"""
from __future__ import annotations

import json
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

import generate_and_send  # noqa: E402
import publish_state  # noqa: E402
import send_video  # noqa: E402
import wod_source  # noqa: E402
import xhs_copy  # noqa: E402


class XhsCopyTests(unittest.TestCase):
    """测试小红书文案模板、长度降级与 RSS 描述拆段逻辑。"""

    def test_generate_xhs_text_matches_wod_format(self) -> None:
        title, content = xhs_copy.generate_xhs_text(
            word="Pyrrhic",
            meaning="adj. 付出极大代价的；皮洛士式的",
            definition="Achieved at an excessive cost.\n// It was a Pyrrhic victory.",
            examples='"This would be a Pyrrhic victory..." — NYT',
            did_you_know="Named after King Pyrrhus of Epirus.",
            day_count=21,
        )

        self.assertEqual(title, "📝单词打卡21 Word of the day")
        self.assertIn("📝 单词打卡 Day 21 | Pyrrhic", content)
        self.assertIn("💡 释义：adj. 付出极大代价的；皮洛士式的", content)
        self.assertIn("\n📖 英文释义：\nAchieved at an excessive cost.", content)
        self.assertIn('\n💬 语境例句：\n"This would be a Pyrrhic victory..." — NYT', content)
        self.assertIn("\n💡 背景知识：\nNamed after King Pyrrhus of Epirus.", content)
        self.assertTrue(content.endswith(xhs_copy.XHS_HASHTAGS))
        self.assertLessEqual(len(content), 1000)

    def test_generate_xhs_text_drops_sections_progressively_over_1000_chars(self) -> None:
        short_def = "A" * 200
        short_ex = "B" * 200
        long_dyk = "C" * 700
        _, content_no_dyk = xhs_copy.generate_xhs_text(
            word="stoic",
            meaning="adj. 坚忍的",
            definition=short_def,
            examples=short_ex,
            did_you_know=long_dyk,
            day_count=1,
        )
        self.assertIn("📖 英文释义：", content_no_dyk)
        self.assertIn("💬 语境例句：", content_no_dyk)
        self.assertNotIn("💡 背景知识：", content_no_dyk)
        self.assertLessEqual(len(content_no_dyk), 1000)

        long_ex = "B" * 750
        _, content_no_ex = xhs_copy.generate_xhs_text(
            word="stoic",
            meaning="adj. 坚忍的",
            definition=short_def,
            examples=long_ex,
            did_you_know=long_dyk,
            day_count=2,
        )
        self.assertIn("📖 英文释义：", content_no_ex)
        self.assertNotIn("💬 语境例句：", content_no_ex)
        self.assertNotIn("💡 背景知识：", content_no_ex)
        self.assertLessEqual(len(content_no_ex), 1000)

        long_def = "A" * 950
        _, content_minimal = xhs_copy.generate_xhs_text(
            word="stoic",
            meaning="adj. 坚忍的",
            definition=long_def,
            examples=long_ex,
            did_you_know=long_dyk,
            day_count=3,
        )
        self.assertNotIn("📖 英文释义：", content_minimal)
        self.assertIn("💡 释义：adj. 坚忍的", content_minimal)
        self.assertIn(xhs_copy.XHS_HASHTAGS, content_minimal)
        self.assertLessEqual(len(content_minimal), 1000)

    def test_generate_xhs_text_respects_wecom_utf8_byte_limit(self) -> None:
        # 800 个汉字在字符数上 <= 1000，但 UTF-8 字节数达 2400 > 2000，应触发降级
        cjk_dyk = "背" * 700
        _, content = xhs_copy.generate_xhs_text(
            word="stoic",
            meaning="adj. 坚忍的",
            definition="Calm under hardship.",
            examples="She remained stoic.",
            did_you_know=cjk_dyk,
            day_count=5,
        )
        self.assertNotIn("💡 背景知识：", content)
        self.assertLessEqual(len(content.encode("utf-8")), xhs_copy.WECOM_TEXT_MAX_BYTES)

    def test_split_rss_description_handles_headings_and_inline_labels(self) -> None:
        rss_text = (
            "stoic • \\STOH-ik\\ • adjective\n"
            "What It Means\n"
            "Not affected by or showing passion or feeling.\n"
            "// She remained stoic throughout the ordeal.\n"
            "Examples: The team stayed stoic despite the heavy defeat in the championship final.\n"
            "Did You Know?\n"
            "Stoic traces back to the Greek Stoa Poikile."
        )
        parsed = xhs_copy.split_rss_description(rss_text)
        self.assertIn("Not affected by or showing passion or feeling.", parsed["definition"])
        self.assertIn("// She remained stoic throughout the ordeal.", parsed["definition"])
        self.assertNotIn("What It Means", parsed["definition"])
        self.assertEqual(
            parsed["examples"],
            "The team stayed stoic despite the heavy defeat in the championship final.",
        )
        self.assertEqual(
            parsed["did_you_know"],
            "Stoic traces back to the Greek Stoa Poikile.",
        )

    def test_clean_html_description_separates_heading_tags(self) -> None:
        html = (
            "<h2>What It Means</h2><p>Calm endurance.</p>"
            "<h3>Did You Know?</h3><p>Ancient Greek origin.</p>"
        )
        cleaned = wod_source._clean_html_description(html)
        parsed = xhs_copy.split_rss_description(cleaned)
        self.assertEqual(parsed["definition"], "Calm endurance.")
        self.assertEqual(parsed["did_you_know"], "Ancient Greek origin.")

    def test_build_xhs_copy_for_video_uses_metadata_and_vocab_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            meta_file = tmp / "metadata.json"
            cache_file = tmp / "vocabulary_cache.json"
            meta_file.write_text(
                json.dumps(
                    {
                        "word": "stoic",
                        "date": "2026-12-30",
                        "definition": (
                            "What It Means\nCalm in hardship.\n"
                            "In Context\nA stoic response.\n"
                            "Did You Know?\nGreek origin."
                        ),
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            cache_file.write_text(
                json.dumps(
                    {
                        "headword_excluded": "stoic",
                        "headword_meaning": "adj. 坚忍克己的；淡泊的",
                        "words": [],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            copy = xhs_copy.build_xhs_copy_for_video(
                tmp / "stoic_2026_12_30.mp4",
                day_count=7,
                metadata_path=meta_file,
                vocab_cache_path=cache_file,
                allow_groq_fallback=False,
            )
            self.assertEqual(copy.title, "📝单词打卡7 Word of the day")
            self.assertEqual(copy.word, "stoic")
            self.assertEqual(copy.meaning, "adj. 坚忍克己的；淡泊的")
            self.assertIn("Calm in hardship.", copy.content)
            self.assertIn("A stoic response.", copy.content)
            self.assertIn("Greek origin.", copy.content)

            # 补发其他历史单词视频时，不应误读当日 metadata.json 中的简介
            other_copy = xhs_copy.build_xhs_copy_for_video(
                tmp / "ephemeral_2026_12_01.mp4",
                day_count=8,
                metadata_path=meta_file,
                vocab_cache_path=cache_file,
                allow_groq_fallback=False,
            )
            self.assertEqual(other_copy.word, "ephemeral")
            self.assertEqual(other_copy.meaning, "")
            self.assertNotIn("Calm in hardship.", other_copy.content)
            self.assertEqual(other_copy.title, "📝单词打卡8 Word of the day")


class WecomSendWithXhsTests(unittest.TestCase):
    """测试 send_video 的视频 + 小红书标题/正文发送、幂等去重与天数自增。"""

    def _make_fake_response(self, payload: dict) -> mock.Mock:
        resp = mock.Mock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = payload
        return resp

    def test_send_video_sends_file_then_title_then_content_and_increments_day(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            video1 = tmp / "stoic_2026_12_30.mp4"
            video2 = tmp / "pyrrhic_2026_12_31.mp4"
            video1.write_bytes(b"0123456789video1")
            video2.write_bytes(b"0123456789video2")

            meta_file = tmp / "metadata.json"
            cache_file = tmp / "vocabulary_cache.json"
            meta_file.write_text(
                json.dumps(
                    {
                        "word": "stoic",
                        "date": "2026-12-30",
                        "definition": "What It Means\nCalm in hardship.",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            cache_file.write_text(
                json.dumps(
                    {
                        "headword_excluded": "stoic",
                        "headword_meaning": "adj. 坚忍的",
                        "words": [],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            state_path = tmp / ".publish_state.json"
            lock_path = tmp / ".publish_state.lock"

            posted_calls: list[tuple[str, dict | None]] = []

            def fake_post(url, **kwargs):
                posted_calls.append((url, kwargs.get("json")))
                if url == send_video.UPLOAD_URL:
                    return self._make_fake_response({"errcode": 0, "media_id": "mid-123"})
                return self._make_fake_response({"errcode": 0, "errmsg": "ok"})

            with (
                mock.patch.object(publish_state, "STATE_PATH", state_path),
                mock.patch.object(publish_state, "LOCK_PATH", lock_path),
                mock.patch.dict(
                    os.environ,
                    {"WECOM_WEBHOOK_KEY": "test-key", "XHS_DAY_START": ""},
                    clear=False,
                ),
                mock.patch("requests.post", side_effect=fake_post),
            ):
                res1 = send_video.send_video(
                    video1,
                    metadata_path=meta_file,
                    vocab_cache_path=cache_file,
                )
                # 重复发送同一视频应直接跳过，不发消息也不自增天数
                res1_dup = send_video.send_video(
                    video1,
                    metadata_path=meta_file,
                    vocab_cache_path=cache_file,
                )

                # 准备第二期视频，天数应自动变为 Day 2
                meta_file.write_text(
                    json.dumps(
                        {
                            "word": "Pyrrhic",
                            "date": "2026-12-31",
                            "definition": "Achieved at excessive cost.",
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
                cache_file.write_text(
                    json.dumps(
                        {
                            "headword_excluded": "Pyrrhic",
                            "headword_meaning": "adj. 付出极大代价的",
                            "words": [],
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
                res2 = send_video.send_video(
                    video2,
                    metadata_path=meta_file,
                    vocab_cache_path=cache_file,
                )

            self.assertEqual(res1["xhs_day_count"], 1)
            self.assertEqual(res1["xhs_title"], "📝单词打卡1 Word of the day")
            self.assertTrue(res1_dup.get("skipped"))
            self.assertEqual(res2["xhs_day_count"], 2)
            self.assertEqual(res2["xhs_title"], "📝单词打卡2 Word of the day")

            # 共 2 次有效发送 × 4 次 HTTP POST（上传 + file + title + content）= 8 次
            self.assertEqual(len(posted_calls), 8)
            self.assertEqual(posted_calls[0][0], send_video.UPLOAD_URL)
            self.assertEqual(posted_calls[1][1], {"msgtype": "file", "file": {"media_id": "mid-123"}})
            self.assertEqual(
                posted_calls[2][1],
                {"msgtype": "text", "text": {"content": "📝单词打卡1 Word of the day"}},
            )
            self.assertEqual(posted_calls[3][1]["msgtype"], "text")
            self.assertIn("📝 单词打卡 Day 1 | stoic", posted_calls[3][1]["text"]["content"])
            self.assertIn("💡 释义：adj. 坚忍的", posted_calls[3][1]["text"]["content"])

            self.assertEqual(
                posted_calls[6][1],
                {"msgtype": "text", "text": {"content": "📝单词打卡2 Word of the day"}},
            )
            self.assertIn("📝 单词打卡 Day 2 | Pyrrhic", posted_calls[7][1]["text"]["content"])

            saved_state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(saved_state["xhs_day_count"], 3)

    def test_xhs_day_start_env_and_explicit_override_and_no_xhs(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            v1 = tmp / "alpha_2026_12_30.mp4"
            v2 = tmp / "beta_2026_12_31.mp4"
            v3 = tmp / "gamma_2027_01_01.mp4"
            v1.write_bytes(b"video-content-1")
            v2.write_bytes(b"video-content-2")
            v3.write_bytes(b"video-content-3")

            state_path = tmp / ".publish_state.json"
            lock_path = tmp / ".publish_state.lock"
            empty_meta = tmp / "missing_meta.json"
            empty_cache = tmp / "missing_cache.json"

            calls: list[dict | None] = []

            def fake_post(url, **kwargs):
                calls.append(kwargs.get("json"))
                if url == send_video.UPLOAD_URL:
                    return self._make_fake_response({"errcode": 0, "media_id": "mid-x"})
                return self._make_fake_response({"errcode": 0, "errmsg": "ok"})

            with (
                mock.patch.object(publish_state, "STATE_PATH", state_path),
                mock.patch.object(publish_state, "LOCK_PATH", lock_path),
                mock.patch.dict(
                    os.environ,
                    {"WECOM_WEBHOOK_KEY": "test-key", "XHS_DAY_START": "22", "GROQ_API_KEY": ""},
                    clear=False,
                ),
                mock.patch("requests.post", side_effect=fake_post),
            ):
                # 首次使用 XHS_DAY_START=22
                r1 = send_video.send_video(v1, metadata_path=empty_meta, vocab_cache_path=empty_cache)
                self.assertEqual(r1["xhs_day_count"], 22)
                self.assertEqual(publish_state.get_next_xhs_day_count(), 23)

                # 使用 --no-xhs（include_xhs=False）不发文本也不自增天数
                r2 = send_video.send_video(
                    v2,
                    include_xhs=False,
                    metadata_path=empty_meta,
                    vocab_cache_path=empty_cache,
                )
                self.assertNotIn("xhs_day_count", r2)
                self.assertEqual(publish_state.get_next_xhs_day_count(), 23)

                # 使用显式 day_count=5 覆盖，发送后状态更新为 6
                r3 = send_video.send_video(
                    v3,
                    day_count=5,
                    metadata_path=empty_meta,
                    vocab_cache_path=empty_cache,
                )
                self.assertEqual(r3["xhs_day_count"], 5)

            saved_state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(saved_state["xhs_day_count"], 6)
            # v1(4) + v2(2) + v3(4) = 10 calls
            self.assertEqual(len(calls), 10)

    def test_failed_upload_does_not_increment_day_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            video = tmp / "stoic_2026_12_30.mp4"
            video.write_bytes(b"video-bytes-fail")
            state_path = tmp / ".publish_state.json"
            lock_path = tmp / ".publish_state.lock"

            with (
                mock.patch.object(publish_state, "STATE_PATH", state_path),
                mock.patch.object(publish_state, "LOCK_PATH", lock_path),
                mock.patch.dict(
                    os.environ,
                    {"WECOM_WEBHOOK_KEY": "test-key", "XHS_DAY_START": "10", "GROQ_API_KEY": ""},
                    clear=False,
                ),
                mock.patch(
                    "requests.post",
                    return_value=self._make_fake_response({"errcode": 40001, "errmsg": "bad key"}),
                ),
            ):
                with self.assertRaises(RuntimeError):
                    send_video.send_video(
                        video,
                        metadata_path=tmp / "none.json",
                        vocab_cache_path=tmp / "none_cache.json",
                    )
                self.assertEqual(publish_state.get_next_xhs_day_count(), 10)

    def test_generate_and_send_cli_forwards_day_count(self) -> None:
        fake_video = Path("/tmp/stoic_2026_12_30.mp4")
        with (
            mock.patch.object(generate_and_send, "run", return_value=fake_video),
            mock.patch.object(generate_and_send, "send_video") as mock_wecom,
            mock.patch.object(generate_and_send, "upload_bilibili"),
        ):
            generate_and_send.generate_and_send(wecom_only=True, day_count=18)
        mock_wecom.assert_called_once_with(fake_video, day_count=18)

    def test_send_video_dry_run_previews_without_network_or_state_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            video = tmp / "stoic_2026_12_30.mp4"
            video.write_bytes(b"0123456789dryrun")
            meta_file = tmp / "metadata.json"
            cache_file = tmp / "vocabulary_cache.json"
            meta_file.write_text(
                json.dumps(
                    {
                        "word": "stoic",
                        "date": "2026-12-30",
                        "definition": "What It Means\nCalm in hardship.",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            cache_file.write_text(
                json.dumps(
                    {
                        "headword_excluded": "stoic",
                        "headword_meaning": "adj. 坚忍的",
                        "words": [],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            state_path = tmp / ".publish_state.json"
            lock_path = tmp / ".publish_state.lock"

            with (
                mock.patch.object(publish_state, "STATE_PATH", state_path),
                mock.patch.object(publish_state, "LOCK_PATH", lock_path),
                mock.patch.dict(
                    os.environ,
                    {"WECOM_WEBHOOK_KEY": "", "XHS_DAY_START": "5"},
                    clear=False,
                ),
                mock.patch("requests.post") as mock_post,
            ):
                res = send_video.send_video(
                    video,
                    metadata_path=meta_file,
                    vocab_cache_path=cache_file,
                    dry_run=True,
                )

            mock_post.assert_not_called()
            self.assertFalse(state_path.exists())
            self.assertTrue(res["dry_run"])
            self.assertFalse(res["already_published"])
            self.assertEqual(res["xhs_day_count"], 5)
            self.assertEqual(res["xhs_title"], "📝单词打卡5 Word of the day")
            self.assertIn("📝 单词打卡 Day 5 | stoic", res["xhs_content"])

    def test_send_video_cli_dry_run_flag(self) -> None:
        with mock.patch.object(send_video, "send_video") as mock_send:
            with mock.patch.object(
                sys,
                "argv",
                ["send_video.py", "data/stoic_2026_12_30.mp4", "--dry-run", "--day-count", "9"],
            ):
                send_video.main()
        mock_send.assert_called_once_with(
            "data/stoic_2026_12_30.mp4",
            day_count=9,
            include_xhs=True,
            dry_run=True,
        )


if __name__ == "__main__":
    unittest.main()
