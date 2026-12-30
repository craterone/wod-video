import os
from PIL import Image, ImageDraw, ImageFont
from get_content import fetch_word_of_the_day
from youdao import explain

def draw_text_with_word_spacing(
    draw,
    position,
    text,
    font,
    fill=(0, 0, 0),
    word_spacing=0,
):
    """
    绘制文字，只调整空格的宽度。

    word_spacing:
        0    = 使用字体默认空格宽度
        > 0  = 增加空格宽度
        < 0  = 减少空格宽度
    """
    x, y = position

    for char in text:
        if char == " ":
            # 字体默认空格宽度 + 自定义间距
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
                while i < n and ord(paragraph[i]) < 128 and (paragraph[i].isalnum() or paragraph[i] in "'-"):
                    i += 1
                units.append(paragraph[start:i])
            else:
                units.append(ch)
                i += 1

        current_line = ""
        for unit in units:
            # 如果单个 unit 超过 max_width，强行按字符拆分
            if get_text_width(draw, unit, font, word_spacing) > max_width:
                for char in unit:
                    if current_line and get_text_width(draw, current_line + char, font, word_spacing) > max_width:
                        lines.append(current_line)
                        current_line = char
                    else:
                        current_line += char
                continue

            test_line = current_line + unit
            if current_line and get_text_width(draw, test_line, font, word_spacing) > max_width:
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
    """
    在图片水平方向上居中绘制自动换行的文字。

    :param draw: ImageDraw 对象
    :param image: Image 对象
    :param text: 要绘制的文本
    :param font: ImageFont 对象
    :param y: 起始 Y 坐标
    :param max_width: 单行最大宽度（默认值为图片宽度的 80%）
    :param line_spacing: 行间距（像素）
    :param fill: 颜色
    :param word_spacing: 空格额外间距
    :return: 绘制完成后下一行的建议 Y 坐标
    """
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
    """保留不超过 n 个字符的完整分号片段。"""
    result = []

    for part in text.split("；"):
        candidate = "；".join(result + [part])

        if len(candidate) > n:
            break

        result.append(part)

    return "；".join(result)

def get_best_font(font_paths, size):
    for path in font_paths:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()

def create_gradient_background(width=1000, height=1200):
    """如果缺乏默认图片 1.jpeg，生成一张高品质精美暗调艺术渐变底图"""
    img = Image.new("RGBA", (width, height), (20, 24, 33, 255))
    draw = ImageDraw.Draw(img)
    
    # 绘制线性渐变效果
    for y_idx in range(height):
        r = int(20 + (40 - 20) * (y_idx / height))
        g = int(24 + (30 - 24) * (y_idx / height))
        b = int(45 + (60 - 45) * (y_idx / height))
        draw.line([(0, y_idx), (width, y_idx)], fill=(r, g, b, 255))
        
    # 添加精致外框线条装饰
    margin = 40
    draw.rectangle(
        [margin, margin, width - margin, height - margin],
        outline=(255, 255, 255, 60),
        width=2
    )
    return img

def generate_word_card(target_word: str = None, html_content: str = None, output_path: str = "output.png", bg_image_path: str = "input.png") -> dict:
    content_data = {}
    if not target_word:
        try:
            content_data = fetch_word_of_the_day(html_content=html_content, download=True if not html_content else False)
            target_word = content_data.get("word", "")
        except Exception as e:
            print(f"[Warning] 获取每日单词失败: {e}")
            target_word = "circumscribe"
    
    if not target_word:
        target_word = "circumscribe"
        
    # 打开或生成背景底图
    if os.path.exists(bg_image_path):
        try:
            image = Image.open(bg_image_path).convert("RGBA")
        except Exception:
            image = create_gradient_background()
    else:
        image = create_gradient_background()
        
    draw = ImageDraw.Draw(image)
    
    # 标题英文字体候选路径
    font1_candidates = [
        "./fonts/Didot.otf",
        "/System/Library/Fonts/Supplemental/Didot.ttc",
        "/System/Library/Fonts/Supplemental/Georgia.ttf",
        "/System/Library/Fonts/Supplemental/Times New Roman.ttf"
    ]
    
    # 中文释义字体候选路径
    font2_candidates = [
        "/workspace/wod-video/data/Hiragino Sans GB.otf",
        "./fonts/NotoSansCJK-Regular.ttc",
        "./fonts/Hiragino Sans GB.otf",
        "/System/Library/Fonts/Supplemental/Songti.ttc",
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc"
    ]
    
    font_size = 120 if len(target_word) > 10 else 150
    font1 = get_best_font(font1_candidates, font_size)
    font2 = get_best_font(font2_candidates, 35)
    
    # 绘制单词与释义整体上移两个中文释义字体行高。
    meaning_line_height = draw.textbbox((0, 0), "Ay", font=font2)[3] - draw.textbbox((0, 0), "Ay", font=font2)[1]
    y = int(image.height * 0.25) - 2 * meaning_line_height
    draw_centered_text(
        draw,
        image,
        target_word,
        font=font1,
        y=y,
        fill=(255, 255, 255),
        word_spacing=15,
    )
    
    # 查询有道词典
    meaning = ""
    try:
        res = explain(target_word)
        if res.get("explains") and len(res["explains"]) > 0:
            meaning = res["explains"][0]["meaning"]
            meaning = truncate_by_semicolon(meaning, 60)
    except Exception as e:
        print(f"[Warning] 获词释义失败: {e}")
        meaning = "暂无详细释义"
        
    y2 = y + font_size + 90
    draw_centered_wrapped_text(
        draw,
        image,
        meaning,
        font=font2,
        y=y2,
        max_width=int(image.width * 0.85),
        line_spacing=12,
        fill=(250, 250, 251),
        word_spacing=0,
    )
    
    # 确保输出目录存在
    out_dir = os.path.dirname(output_path)
    if out_dir and not os.path.exists(out_dir):
        os.makedirs(out_dir, exist_ok=True)
        
    image.save(output_path)
    
    print("图片保存到 ", output_path)
    return {
        "word": target_word,
        "meaning": meaning,
        "definition": content_data.get("definition", ""),
        "examples": content_data.get("examples", ""),
        "did_you_know": content_data.get("did_you_know", ""),
        "output_path": output_path
    }

if __name__ == "__main__":
    result = generate_word_card("Pyrrhic")
    print("生成完成:", result)