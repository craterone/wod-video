"""Merriam-Webster 每日一词开场单词海报（封面）生成脚本。"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

SRC = Path(__file__).resolve().parent
ROOT = SRC.parent
DATA = ROOT / "data"
DEFAULT_BG_IMAGE = DATA / "input.png"
DEFAULT_OUTPUT_IMAGE = DATA / "word_card.png"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from env_loader import load_dotenv  # noqa: E402
from vocabulary import explain_headword  # noqa: E402

load_dotenv()


def explain(
    word: str,
    *,
    definition: str = "",
    timeout: float = 45.0,
) -> dict[str, Any]:
    """调用 Groq 模型查询主词条的简洁中文释义。"""
    cleaned = str(word or "").strip()
    if not cleaned:
        return {"query": "", "meaning": "", "explains": []}

    meaning = explain_headword(cleaned, context=definition, timeout=timeout)
    return {
        "query": cleaned,
        "meaning": meaning,
        "explains": [{"type": "", "meaning": meaning}] if meaning else [],
    }


def draw_text_with_word_spacing(
    draw,
    position,
    text,
    font,
    fill=(0, 0, 0),
    word_spacing=0,
):
    """绘制文字，只调整空格的宽度。"""
    x, y = position

    for char in text:
        if char == " ":
            x += draw.textlength(" ", font=font) + word_spacing
            continue

        draw.text(
            (x, y),
            char,
            font=font,
            fill=fill,
        )

        x += draw.textlength(char, font=font)


def get_text_width(draw, text, font, word_spacing=0):
    """计算包含自定义空格间距时的文本宽度。"""
    return draw.textlength(text, font=font) + text.count(" ") * word_spacing


def draw_centered_text(draw, image, text, font, y, fill=(0, 0, 0), word_spacing=0):
    """在图片水平方向上居中绘制文字。"""
    text_width = get_text_width(draw, text, font, word_spacing=word_spacing)
    x = (image.width - text_width) // 2

    draw_text_with_word_spacing(
        draw,
        (x, y),
        text,
        font=font,
        fill=fill,
        word_spacing=word_spacing,
    )


def wrap_text(draw, text, font, max_width, word_spacing=0):
    """根据 max_width 将文本按中英文规则切分为多行。"""
    lines = []
    for paragraph in text.split("\n"):
        if not paragraph:
            lines.append("")
            continue

        units = []
        i = 0
        n = len(paragraph)
        while i < n:
            ch = paragraph[i]
            if ord(ch) < 128 and (ch.isalnum() or ch in "'-"):
                start = i
                while i < n and ord(paragraph[i]) < 128 and (
                    paragraph[i].isalnum() or paragraph[i] in "'-"
                ):
                    i += 1
                units.append(paragraph[start:i])
            else:
                units.append(ch)
                i += 1

        current_line = ""
        for unit in units:
            if get_text_width(draw, unit, font, word_spacing) > max_width:
                for char in unit:
                    if (
                        current_line
                        and get_text_width(draw, current_line + char, font, word_spacing)
                        > max_width
                    ):
                        lines.append(current_line)
                        current_line = char
                    else:
                        current_line += char
                continue

            test_line = current_line + unit
            if (
                current_line
                and get_text_width(draw, test_line, font, word_spacing) > max_width
            ):
                lines.append(current_line)
                current_line = unit.lstrip(" ")
            else:
                current_line = test_line

        if current_line:
            lines.append(current_line)

    return lines


def draw_centered_wrapped_text(
    draw,
    image,
    text,
    font,
    y,
    max_width=None,
    line_spacing=10,
    fill=(0, 0, 0),
    word_spacing=0,
):
    """在图片水平方向上居中绘制自动换行的文字，返回下一行建议 Y 坐标。"""
    if max_width is None:
        max_width = int(image.width * 0.8)

    lines = wrap_text(draw, text, font, max_width, word_spacing=word_spacing)

    bbox = draw.textbbox((0, 0), "Ay", font=font)
    line_height = bbox[3] - bbox[1]

    current_y = y
    for line in lines:
        if line.strip():
            draw_centered_text(
                draw,
                image,
                line,
                font=font,
                y=current_y,
                fill=fill,
                word_spacing=word_spacing,
            )
        current_y += line_height + line_spacing

    return current_y


def truncate_by_semicolon(text: str, n: int) -> str:
    """保留不超过 n 个字符的完整分号片段；若首段即超长则截断至 n 字符。"""
    cleaned = str(text or "").strip()
    if not cleaned or n <= 0:
        return ""

    result: list[str] = []
    for part in cleaned.split("；"):
        part = part.strip()
        if not part:
            continue
        candidate = "；".join(result + [part])
        if len(candidate) > n:
            break
        result.append(part)

    if result:
        return "；".join(result)
    return cleaned[:n].rstrip("；;，,、 ")


def get_best_font(font_paths, size):
    """按候选顺序加载首个可用字体；若均不可用则回退 Pillow 默认字体。"""
    for path in font_paths:
        font_path = os.fspath(path)
        if os.path.exists(font_path):
            try:
                return ImageFont.truetype(font_path, size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _fit_title_font(
    draw,
    text: str,
    font_candidates,
    initial_size: int,
    max_width: int,
    word_spacing: int,
):
    """当单词在初始字号下超出画布安全宽度时，逐步缩小字号避免溢出。"""
    size = initial_size
    font = get_best_font(font_candidates, size)
    while (
        size > 48
        and get_text_width(draw, text, font, word_spacing=word_spacing) > max_width
    ):
        size = max(48, size - 8)
        font = get_best_font(font_candidates, size)
    return font, size


def create_gradient_background(width=896, height=1200):
    """缺少默认底图时，生成一张 896x1200 深蓝暗调渐变底图。"""
    img = Image.new("RGBA", (width, height), (20, 24, 33, 255))
    draw = ImageDraw.Draw(img)

    for y_idx in range(height):
        r = int(20 + (40 - 20) * (y_idx / height))
        g = int(24 + (30 - 24) * (y_idx / height))
        b = int(45 + (60 - 45) * (y_idx / height))
        draw.line([(0, y_idx), (width, y_idx)], fill=(r, g, b, 255))

    margin = 40
    draw.rectangle(
        [margin, margin, width - margin, height - margin],
        outline=(255, 255, 255, 60),
        width=2,
    )
    return img


def _resolve_background_path(bg_image_path: str | Path | None) -> Path:
    """解析背景底图路径，优先尊重显式路径并兼容历史默认文件名 input.png。"""
    if bg_image_path is None:
        return DEFAULT_BG_IMAGE
    candidate = Path(bg_image_path)
    if candidate.is_file():
        return candidate
    if str(bg_image_path) == "input.png" and DEFAULT_BG_IMAGE.is_file():
        return DEFAULT_BG_IMAGE
    return candidate


def _resolve_fallback_word(metadata_path: Path | None = None) -> tuple[str, dict[str, Any]]:
    """当未显式传入 target_word 时，尝试从 data/metadata.json 读取词头与释义上下文。"""
    meta_file = metadata_path or (DATA / "metadata.json")
    if meta_file.is_file():
        try:
            payload = json.loads(meta_file.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                word = str(payload.get("word", "")).strip()
                if word:
                    return word, payload
        except Exception as exc:
            print(f"[Warning] 读取元数据失败: {exc}")
    return "", {}


def generate_word_card(
    target_word: str | None = None,
    html_content: str | None = None,
    output_path: str | Path = DEFAULT_OUTPUT_IMAGE,
    bg_image_path: str | Path | None = None,
    *,
    meaning: str | None = None,
    definition: str | None = None,
) -> dict[str, Any]:
    """渲染每日一词开场海报并保存为图片，返回词条与释义信息。"""
    del html_content  # 保留参数兼容历史调用签名
    content_data: dict[str, Any] = {}
    resolved_word = str(target_word or "").strip()

    if not resolved_word:
        resolved_word, content_data = _resolve_fallback_word()

    if not resolved_word:
        resolved_word = "circumscribe"

    resolved_definition = str(
        definition
        if definition is not None
        else content_data.get("definition") or content_data.get("description") or ""
    ).strip()

    resolved_bg = _resolve_background_path(bg_image_path)
    if resolved_bg.is_file():
        try:
            image = Image.open(resolved_bg).convert("RGBA")
        except Exception:
            image = create_gradient_background()
    else:
        image = create_gradient_background()

    draw = ImageDraw.Draw(image)

    # 标题英文字体候选路径（优先项目内与兄弟目录 Didot，其次 macOS/Linux 系统衬线字体）
    font1_candidates = [
        DATA / "Didot.otf",
        ROOT / "fonts" / "Didot.otf",
        ROOT.parent / "wod" / "fonts" / "Didot.otf",
        Path("/workspace/wod/fonts/Didot.otf"),
        Path("/System/Library/Fonts/Supplemental/Didot.ttc"),
        Path("/System/Library/Fonts/Supplemental/Georgia.ttf"),
        Path("/System/Library/Fonts/Supplemental/Times New Roman.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
    ]

    # 中文释义字体候选路径（优先使用仓库 data/ 下的内置中文字体）
    font2_candidates = [
        DATA / "Hiragino Sans GB.otf",
        DATA / "NotoSansCJK-Regular.ttc",
        Path("/workspace/wod-video/data/Hiragino Sans GB.otf"),
        Path("/workspace/wod-video/data/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc"),
        Path("/System/Library/Fonts/Supplemental/Songti.ttc"),
        Path("/System/Library/Fonts/PingFang.ttc"),
        Path("/System/Library/Fonts/STHeiti Light.ttc"),
    ]

    initial_font_size = 120 if len(resolved_word) > 10 else 150
    title_word_spacing = 15
    font1, font_size = _fit_title_font(
        draw,
        resolved_word,
        font1_candidates,
        initial_font_size,
        max_width=int(image.width * 0.9),
        word_spacing=title_word_spacing,
    )
    font2 = get_best_font(font2_candidates, 35)

    # 绘制单词与释义整体上移两个中文释义字体行高，便于 4:3 封面裁切完整保留文字。
    meaning_bbox = draw.textbbox((0, 0), "Ay", font=font2)
    meaning_line_height = meaning_bbox[3] - meaning_bbox[1]
    y = int(image.height * 0.25) - 2 * meaning_line_height
    draw_centered_text(
        draw,
        image,
        resolved_word,
        font=font1,
        y=y,
        fill=(255, 255, 255),
        word_spacing=title_word_spacing,
    )

    resolved_meaning = str(meaning).strip() if meaning is not None else ""
    if meaning is None:
        try:
            res = explain(resolved_word, definition=resolved_definition)
            raw_meaning = str(res.get("meaning", "")).strip()
            if not raw_meaning:
                explains = res.get("explains") or []
                if explains:
                    raw_meaning = str(explains[0].get("meaning", "")).strip()
            if raw_meaning:
                resolved_meaning = truncate_by_semicolon(raw_meaning, 60)
        except Exception as exc:
            print(f"[Warning] Groq 获取释义失败: {exc}")
            resolved_meaning = "暂无详细释义"
    else:
        resolved_meaning = truncate_by_semicolon(resolved_meaning, 60)

    if not resolved_meaning:
        resolved_meaning = "暂无详细释义"

    y2 = y + font_size + 90
    draw_centered_wrapped_text(
        draw,
        image,
        resolved_meaning,
        font=font2,
        y=y2,
        max_width=int(image.width * 0.85),
        line_spacing=12,
        fill=(250, 250, 251),
        word_spacing=0,
    )

    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(out_path)

    print("图片保存到 ", out_path)
    return {
        "word": resolved_word,
        "meaning": resolved_meaning,
        "definition": resolved_definition,
        "examples": content_data.get("examples", ""),
        "did_you_know": content_data.get("did_you_know", ""),
        "output_path": str(out_path),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="生成每日一词开场单词海报（封面）。")
    parser.add_argument(
        "word",
        nargs="?",
        default=None,
        help="目标英文单词（默认读取 metadata.json 或使用 Pyrrhic）",
    )
    parser.add_argument("-o", "--output", default=str(DEFAULT_OUTPUT_IMAGE), help="输出图片路径")
    parser.add_argument("--bg", default=str(DEFAULT_BG_IMAGE), help="背景图片路径")
    parser.add_argument("--meaning", default=None, help="可选：自定义中文释义（跳过 Groq 查询）")
    parser.add_argument("--definition", default=None, help="可选：提供英文释义上下文供 Groq 参考")
    args = parser.parse_args()

    target_word = args.word
    definition = args.definition
    if not target_word:
        fallback_word, meta = _resolve_fallback_word()
        target_word = fallback_word or "Pyrrhic"
        if definition is None and meta:
            definition = str(meta.get("definition") or meta.get("description") or "").strip()

    result = generate_word_card(
        target_word=target_word,
        output_path=args.output,
        bg_image_path=args.bg,
        meaning=args.meaning,
        definition=definition,
    )
    print("生成完成:", result)


if __name__ == "__main__":
    main()
