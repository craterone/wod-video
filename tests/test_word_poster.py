"""word-day.py、Groq 主词条释义、cards.generate_word_poster 与 Bilibili 4:3 封面裁切单元测试。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageChops, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import cards  # noqa: E402
import upload_bilibili  # noqa: E402
import vocabulary  # noqa: E402


class GroqExplainTests(unittest.TestCase):
    """验证 vocabulary.explain_headword 通过 Groq 获取并规范化主词条中文释义。"""

    def test_explain_headword_calls_groq_and_normalizes_semicolons(self) -> None:
        fake_response = mock.Mock()
        fake_response.status_code = 200
        fake_response.ok = True
        fake_response.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {"meaning": "adj. 付出极大代价的; 皮洛士式的"},
                            ensure_ascii=False,
                        )
                    }
                }
            ]
        }

        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "test-groq-key"}, clear=False):
            with mock.patch("requests.post", return_value=fake_response) as mock_post:
                meaning = vocabulary.explain_headword(
                    "Pyrrhic",
                    context="achieved at excessive cost",
                    timeout=15.0,
                )

        self.assertEqual(meaning, "adj. 付出极大代价的；皮洛士式的")
        mock_post.assert_called_once()
        args, kwargs = mock_post.call_args
        self.assertEqual(args[0], vocabulary.API_URL)
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-groq-key")
        self.assertEqual(kwargs["json"]["model"], vocabulary.MODEL)
        self.assertEqual(kwargs["json"]["response_format"], {"type": "json_object"})
        user_msg = kwargs["json"]["messages"][1]["content"]
        self.assertIn("Pyrrhic", user_msg)
        self.assertIn("achieved at excessive cost", user_msg)

    def test_explain_headword_requires_groq_api_key(self) -> None:
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": ""}, clear=False):
            with self.assertRaises(RuntimeError):
                vocabulary.explain_headword("stoic")

    def test_select_vocabulary_with_headword_uses_single_request_and_caches(self) -> None:
        sample_words = [
            "Pyrrhic",
            "victory",
            "ambiguous",
            "resilient",
            "pragmatic",
            "eloquent",
            "candid",
            "meticulous",
            "tenacious",
            "nuanced",
            "coherent",
            "versatile",
        ]
        transcript_words = [
            {"word": token, "start": float(i), "end": float(i + 0.5)}
            for i, token in enumerate(sample_words)
        ]
        selected_payload = {
            "headword_meaning": "adj. 付出极大代价的; 皮洛士式的",
            "words": [
                {"lemma": w.lower(), "text": w, "zh_meaning": f"adj. {w}释义"}
                for w in sample_words[2:12]
            ],
        }
        fake_response = mock.Mock()
        fake_response.status_code = 200
        fake_response.ok = True
        fake_response.json.return_value = {
            "choices": [
                {"message": {"content": json.dumps(selected_payload, ensure_ascii=False)}}
            ]
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            cache_file = tmp / "vocabulary_cache.json"
            poster_path = tmp / "word_card.png"

            with mock.patch.dict(os.environ, {"GROQ_API_KEY": "test-groq-key"}, clear=False):
                with mock.patch("requests.post", return_value=fake_response) as mock_post:
                    entries, headword_meaning = vocabulary.select_vocabulary_with_headword(
                        transcript_words,
                        "Pyrrhic",
                        refresh=True,
                        cache_file=cache_file,
                    )
                    # 复用单次请求得到的主词条释义生成封面
                    cards.generate_word_poster(
                        poster_path,
                        word="Pyrrhic",
                        meaning=headword_meaning,
                    )
                    # 再次读取命中缓存，不再请求 Groq
                    entries_cached, meaning_cached = vocabulary.select_vocabulary_with_headword(
                        transcript_words,
                        "Pyrrhic",
                        refresh=False,
                        cache_file=cache_file,
                    )
                    # 向后兼容接口 select_vocabulary() 也命中缓存
                    compat_entries = vocabulary.select_vocabulary(
                        transcript_words,
                        "Pyrrhic",
                        refresh=False,
                        cache_file=cache_file,
                    )

            self.assertEqual(mock_post.call_count, 1)
            self.assertEqual(len(entries), 10)
            self.assertEqual(headword_meaning, "adj. 付出极大代价的；皮洛士式的")
            self.assertEqual(entries_cached, entries)
            self.assertEqual(meaning_cached, headword_meaning)
            self.assertEqual(compat_entries, entries)
            self.assertEqual(
                vocabulary.get_cached_headword_meaning("pyrrhic", cache_file=cache_file),
                "adj. 付出极大代价的；皮洛士式的",
            )
            self.assertEqual(
                vocabulary.get_cached_headword_meaning("other", cache_file=cache_file),
                "",
            )
            self.assertTrue(poster_path.is_file())


class WordDayModuleTests(unittest.TestCase):
    """验证仓库内 src/word-day.py 可独立加载、使用 Groq 释义并正确完成排版渲染。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.word_day = cards.load_word_day_module()

    def test_load_word_day_module_without_youdao_or_external_dependencies(self) -> None:
        self.assertTrue(callable(self.word_day.generate_word_card))
        self.assertTrue(callable(self.word_day.explain))
        self.assertFalse(hasattr(self.word_day, "YOUDAO_API_URL"))
        self.assertFalse(hasattr(self.word_day, "parse_youdao_result"))
        self.assertEqual(self.word_day.DEFAULT_BG_IMAGE, ROOT / "data" / "input.png")

    def test_truncate_by_semicolon(self) -> None:
        fn = self.word_day.truncate_by_semicolon
        text = "adj. 二短音步的，抑抑格的；出征舞的；皮洛士式的，付出极大代价而获得的"
        self.assertEqual(fn(text, 20), "adj. 二短音步的，抑抑格的；出征舞的")
        # 首段即超长时不得返回空字符串
        long_single = "这是一个没有分号而且长度明显超过限制的中文释义文本"
        self.assertEqual(fn(long_single, 10), long_single[:10])
        self.assertEqual(fn("", 10), "")
        self.assertEqual(fn(text, 0), "")

    def test_explain_delegates_to_groq(self) -> None:
        with mock.patch.object(
            self.word_day,
            "explain_headword",
            return_value="adj. 付出极大代价的；皮洛士式的",
        ) as mock_groq:
            result = self.word_day.explain("Pyrrhic", definition="costly victory", timeout=12.0)

        mock_groq.assert_called_once_with("Pyrrhic", context="costly victory", timeout=12.0)
        self.assertEqual(result["query"], "Pyrrhic")
        self.assertEqual(result["meaning"], "adj. 付出极大代价的；皮洛士式的")
        self.assertEqual(result["explains"][0]["meaning"], "adj. 付出极大代价的；皮洛士式的")

    def test_wrap_text_mixed_chinese_english_and_long_token(self) -> None:
        image = Image.new("RGBA", (400, 200), (0, 0, 0, 255))
        draw = ImageDraw.Draw(image)
        font = self.word_day.get_best_font([ROOT / "data" / "Hiragino Sans GB.otf"], 24)
        lines = self.word_day.wrap_text(
            draw,
            "adj. 坚忍克己的；supercalifragilisticexpialidocious 测试换行",
            font,
            max_width=220,
        )
        self.assertGreater(len(lines), 1)
        for line in lines:
            self.assertLessEqual(self.word_day.get_text_width(draw, line, font), 220)

    def test_generate_word_card_with_custom_meaning_and_repo_bg(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "nested" / "word_card.png"
            result = self.word_day.generate_word_card(
                target_word="stoic",
                output_path=out_path,
                bg_image_path=ROOT / "data" / "input.png",
                meaning="n. 坚忍克己之人；adj. 坚忍的，淡泊的",
            )
            self.assertTrue(out_path.is_file())
            self.assertEqual(result["word"], "stoic")
            self.assertEqual(result["meaning"], "n. 坚忍克己之人；adj. 坚忍的，淡泊的")
            self.assertEqual(Path(result["output_path"]), out_path)

            with Image.open(out_path) as generated, Image.open(ROOT / "data" / "input.png") as bg:
                self.assertEqual(generated.size, bg.size)
                diff = ImageChops.difference(generated.convert("RGB"), bg.convert("RGB"))
                self.assertIsNotNone(diff.getbbox(), "生成的海报应包含绘制后的文字差异")

    def test_generate_word_card_falls_back_when_groq_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "fallback.png"
            with mock.patch.object(
                self.word_day, "explain", side_effect=RuntimeError("groq unavailable")
            ):
                result = self.word_day.generate_word_card(
                    target_word="circumscribe",
                    output_path=out_path,
                    bg_image_path=ROOT / "data" / "input.png",
                )
            self.assertTrue(out_path.is_file())
            self.assertEqual(result["meaning"], "暂无详细释义")

    def test_generate_word_card_falls_back_to_gradient_when_bg_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "gradient.png"
            result = self.word_day.generate_word_card(
                target_word="ephemeral",
                output_path=out_path,
                bg_image_path=Path(tmpdir) / "nonexistent.png",
                meaning="adj. 短暂的；转瞬即逝的",
            )
            self.assertTrue(out_path.is_file())
            self.assertEqual(result["word"], "ephemeral")
            with Image.open(out_path) as img:
                self.assertEqual(img.size, (896, 1200))

    def test_generate_word_card_shrinks_font_for_very_long_word(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "long_word.png"
            result = self.word_day.generate_word_card(
                target_word="floccinaucinihilipilification",
                output_path=out_path,
                bg_image_path=ROOT / "data" / "input.png",
                meaning="n. 轻视，认为毫无价值的习惯",
            )
            self.assertTrue(out_path.is_file())
            self.assertEqual(result["word"], "floccinaucinihilipilification")


class CardsAndCoverIntegrationTests(unittest.TestCase):
    """验证 cards.generate_word_poster 与 Bilibili 封面裁切完整链路。"""

    def test_generate_word_poster_with_explicit_word_and_preserves_cwd(self) -> None:
        before_cwd = Path.cwd()
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "poster.png"
            returned = cards.generate_word_poster(
                out_path,
                word="stoic",
                meaning="adj. 坚忍的；淡泊的",
            )
            self.assertEqual(returned, out_path)
            self.assertTrue(out_path.is_file())
            self.assertEqual(Path.cwd(), before_cwd)
            with Image.open(out_path) as img:
                self.assertEqual(img.size, (896, 1200))

    def test_generate_word_poster_passes_metadata_definition_to_groq(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            meta_path = tmp / "metadata.json"
            meta_path.write_text(
                json.dumps(
                    {
                        "word": "Pyrrhic",
                        "date": "2026-12-30",
                        "definition": "achieved at excessive cost",
                    }
                ),
                encoding="utf-8",
            )
            out_path = tmp / "from_meta.png"
            with mock.patch.object(vocabulary, "CACHE_FILE", tmp / "no_cache.json"):
                with mock.patch.object(
                    vocabulary,
                    "explain_headword",
                    return_value="adj. 付出极大代价的；皮洛士式的",
                ) as mock_groq:
                    cards.generate_word_poster(out_path, metadata_path=meta_path)

            mock_groq.assert_called_once_with(
                "Pyrrhic",
                context="achieved at excessive cost",
                timeout=45.0,
            )
            self.assertTrue(out_path.is_file())
            self.assertGreater(out_path.stat().st_size, 0)

    def test_generate_word_poster_reuses_cached_headword_meaning_without_extra_groq_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            cache_file = tmp / "vocabulary_cache.json"
            cache_file.write_text(
                json.dumps(
                    {
                        "model": vocabulary.MODEL,
                        "headword_excluded": "Pyrrhic",
                        "headword_meaning": "adj. 付出极大代价的；皮洛士式的",
                        "words": [],
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            out_path = tmp / "cached_poster.png"
            with mock.patch.object(
                cards,
                "get_cached_headword_meaning",
                side_effect=lambda w: vocabulary.get_cached_headword_meaning(w, cache_file=cache_file),
            ):
                with mock.patch.object(vocabulary, "explain_headword") as mock_groq:
                    cards.generate_word_poster(out_path, word="Pyrrhic")

            mock_groq.assert_not_called()
            self.assertTrue(out_path.is_file())

    def test_generate_word_poster_raises_when_headword_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            with self.assertRaises(RuntimeError):
                cards.generate_word_poster(
                    tmp / "missing.png",
                    word="",
                    metadata_path=tmp / "no_meta.json",
                )

    def test_generate_word_poster_raises_when_background_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            with self.assertRaises(FileNotFoundError):
                cards.generate_word_poster(
                    tmp / "missing_bg.png",
                    word="stoic",
                    background_path=tmp / "not_found.png",
                )

    def test_make_cover_crops_4_to_3_jpeg_from_generated_poster(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            poster_path = tmp / "word_card.png"
            cover_path = tmp / "stoic_2026_12_30_cover.jpg"

            cards.generate_word_poster(
                poster_path,
                word="stoic",
                meaning="n. 坚忍克己之人；adj. 坚忍的，淡泊的",
            )

            with mock.patch.object(upload_bilibili, "DATA", tmp):
                result_cover = upload_bilibili.make_cover(cover_path)

            self.assertEqual(result_cover, cover_path)
            self.assertTrue(cover_path.is_file())
            with Image.open(cover_path) as cover:
                self.assertEqual(cover.format, "JPEG")
                self.assertEqual(cover.mode, "RGB")
                self.assertEqual(cover.size, (896, 672))

    def test_word_day_cli_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "cli_card.png"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "src" / "word-day.py"),
                    "Pyrrhic",
                    "-o",
                    str(out_path),
                    "--meaning",
                    "adj. 皮洛士式的，付出极大代价而获得的",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr or proc.stdout)
            self.assertTrue(out_path.is_file())


if __name__ == "__main__":
    unittest.main()
