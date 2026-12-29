"""开场单词海报与结尾 10 词双语总结卡片生成模块。"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
WORD_CARD = DATA / "word_card.png"
WOD_SOURCE_DIR = Path("/workspace/wod")

DEFAULT_EN_FONT_CANDIDATES = (
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
    Path("/System/Library/Fonts/Helvetica.ttc"),
)
DEFAULT_ZH_FONT_PATH = DATA / "Hiragino Sans GB.otf"


def _resolve_english_font() -> Path:
    """优先使用生产环境 DejaVuSans-Bold，开发机缺失时回退常见系统粗体字库。"""
    for candidate in DEFAULT_EN_FONT_CANDIDATES:
        if candidate.is_file():
            return candidate
    if DEFAULT_ZH_FONT_PATH.is_file():
        return DEFAULT_ZH_FONT_PATH
    raise FileNotFoundError(
        f"English font not found; checked: {[str(p) for p in DEFAULT_EN_FONT_CANDIDATES]}"
    )


def generate_word_poster(
    output_path: Path = WORD_CARD,
    *,
    word: str | None = None,
    metadata_path: Path | None = None,
    html_path: Path | None = None,
) -> Path:
    """调用外部兄弟目录 /workspace/wod/word-day.py 绘制开场单词海报。"""
    generator_path = WOD_SOURCE_DIR / "word-day.py"
    background_path = WOD_SOURCE_DIR / "input.png"
    resolved_metadata_path = metadata_path or (DATA / "metadata.json")
    resolved_html_path = html_path or (DATA / "word_of_the_day.html")

    if not generator_path.exists():
        raise FileNotFoundError(f"WOD poster generator not found: {generator_path}")
    if not background_path.exists():
        raise FileNotFoundError(f"WOD poster background not found: {background_path}")

    target_word = (word or "").strip()
    if not target_word and resolved_metadata_path.is_file():
        metadata = json.loads(resolved_metadata_path.read_text(encoding="utf-8"))
        target_word = str(metadata.get("word", "")).strip()

    # 若本地仍存在缓存页面，沿用原逻辑从 HTML 解析原始大小写词头以提高词典匹配率；
    # 解耦掉网页抓取后无 HTML 文件时，直接使用传入的 word / metadata.json 即可。
    if resolved_html_path.is_file():
        source_dir_for_parser = str(WOD_SOURCE_DIR)
        if source_dir_for_parser not in sys.path:
            sys.path.insert(0, source_dir_for_parser)
        from get_content import parse_html_content

        parsed = parse_html_content(resolved_html_path.read_text(encoding="utf-8"))
        target_word = str(parsed.get("word", "")).strip() or target_word

    if not target_word:
        raise RuntimeError("Cannot generate WOD poster: headword is missing.")

    source_dir = str(WOD_SOURCE_DIR)
    if source_dir not in sys.path:
        sys.path.insert(0, source_dir)

    spec = importlib.util.spec_from_file_location("wod_word_day_module", generator_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load WOD poster generator: {generator_path}")
    module = importlib.util.module_from_spec(spec)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    previous_cwd = Path.cwd()
    try:
        # /workspace/wod/word-day.py 内部相对路径读取 ./fonts
        os.chdir(WOD_SOURCE_DIR)
        spec.loader.exec_module(module)
        result = module.generate_word_card(
            target_word=target_word,
            output_path=str(output_path),
            bg_image_path=str(background_path),
        )
    finally:
        os.chdir(previous_cwd)

    if not output_path.exists() or output_path.stat().st_size == 0:
        raise RuntimeError(f"WOD poster generation failed: {output_path}")

    print(
        f"[Poster] word={result.get('word', target_word)}, "
        f"meaning={result.get('meaning', '')}, output={output_path}"
    )
    return output_path


def generate_vocabulary_end_card(
    entries: list[dict],
    background_path: Path,
    output_path: Path,
) -> Path:
    """在背景图上渲染 896x1200 的 10 词双语复盘卡片。"""
    from PIL import Image, ImageDraw, ImageFont

    if not background_path.exists():
        raise FileNotFoundError(f"Vocabulary recap background not found: {background_path}")
    if len(entries) != 10:
        raise RuntimeError(f"Vocabulary recap requires exactly 10 words, got {len(entries)}")

    base = Image.open(background_path).convert("RGBA").resize((896, 1200))
    # 叠加克制的深色半透明蒙层，兼顾背景质感与中英文文字可读性
    wash = Image.new("RGBA", base.size, (8, 15, 24, 105))
    base = Image.alpha_composite(base, wash)
    draw = ImageDraw.Draw(base, "RGBA")

    en_font_path = _resolve_english_font()
    zh_font_path = DEFAULT_ZH_FONT_PATH
    if not zh_font_path.is_file():
        raise FileNotFoundError(f"Cover Chinese font not found: {zh_font_path}")

    title_font = ImageFont.truetype(str(en_font_path), 38)
    word_font = ImageFont.truetype(str(en_font_path), 27)
    meaning_font = ImageFont.truetype(str(zh_font_path), 26)
    small_font = ImageFont.truetype(str(en_font_path), 18)

    draw.text(
        (448, 52),
        "TODAY'S VOCABULARY",
        font=title_font,
        fill=(255, 255, 255, 255),
        anchor="mt",
        stroke_width=1,
        stroke_fill=(0, 0, 0, 120),
    )
    draw.rounded_rectangle((390, 111, 506, 116), radius=3, fill=(255, 190, 215, 245))

    def wrap_pixels(text: str, font, max_width: int) -> list[str]:
        lines: list[str] = []
        for paragraph in str(text or "").splitlines() or [""]:
            current = ""
            # 中文无空格按字符换行，英文按词换行
            has_spaces = " " in paragraph
            chunks = paragraph.split(" ") if has_spaces else list(paragraph)
            separator = " " if has_spaces else ""
            for chunk in chunks:
                candidate = chunk if not current else f"{current}{separator}{chunk}"
                if current and draw.textbbox((0, 0), candidate, font=font)[2] > max_width:
                    lines.append(current)
                    current = chunk
                else:
                    current = candidate
            if current:
                lines.append(current)
        return lines or [""]

    margin_x, gap_x = 38, 18
    col_w = (896 - margin_x * 2 - gap_x) // 2
    top, gap_y, card_h = 150, 14, 193
    for index, item in enumerate(entries):
        col, row = index % 2, index // 2
        x = margin_x + col * (col_w + gap_x)
        y = top + row * (card_h + gap_y)
        draw.rounded_rectangle(
            (x, y, x + col_w, y + card_h),
            radius=18,
            fill=(10, 18, 29, 178),
            outline=(255, 255, 255, 92),
            width=2,
        )
        draw.text((x + 16, y + 13), f"{index + 1:02d}", font=small_font, fill=(255, 190, 215, 255))

        word_text = str(item.get("text", "")).strip()
        meaning_text = str(item.get("zh_meaning", "")).strip()

        yy = y + 43
        for line in wrap_pixels(word_text, word_font, col_w - 36)[:2]:
            draw.text(
                (x + 18, yy),
                line,
                font=word_font,
                fill=(255, 255, 255, 255),
                stroke_width=1,
                stroke_fill=(0, 0, 0, 100),
            )
            yy += 35

        yy += 5
        for line in wrap_pixels(meaning_text, meaning_font, col_w - 36)[:3]:
            draw.text((x + 18, yy), line, font=meaning_font, fill=(255, 224, 235, 255))
            yy += 31

    draw.text(
        (448, 1182),
        "REVIEW • REMEMBER • REPEAT",
        font=small_font,
        fill=(255, 255, 255, 220),
        anchor="mm",
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    base.convert("RGB").save(output_path, quality=95)
    print(f"[Vocabulary recap] Generated {output_path}")
    return output_path
