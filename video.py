from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
AUDIO = DATA / "audio.mp3"
BACKGROUND = DATA / "input.png"
WORDS_JSON = DATA / "words.json"
ASS_FILE = DATA / "captions.ass"
OUTPUT = DATA / "wod_video.mp4"
INTRO_AUDIO = DATA / "1.m4a"
WORD_CARD = DATA / "word_card.png"
WOD_SOURCE_DIR = Path("/workspace/wod")


def ass_time(seconds: float) -> str:
    cs = max(0, round(seconds * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02}:{s:02}.{cs:02}"


def ass_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", " ")


def whisper_transcribe(audio_path: Path, model_name: str = "medium") -> dict:
    """Transcribe with OpenAI Whisper and its native word-level timestamps."""
    import torch
    import whisper

    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"[Whisper] device={device}, model={model_name}, word_timestamps=True")
    model = whisper.load_model(model_name, device=device)
    page_meta = json.loads((DATA / "metadata.json").read_text(encoding="utf-8")) if (DATA / "metadata.json").exists() else {}
    headword = str(page_meta.get("word", "")).strip()
    result = model.transcribe(
        str(audio_path),
        language="en",
        word_timestamps=True,
        fp16=(device == "cuda"),
        verbose=False,
        temperature=0,
        initial_prompt=f"The word is {headword}." if headword else None,
    )

    words = []
    for segment in result.get("segments", []):
        for item in segment.get("words", []):
            token = str(item.get("word", "")).strip()
            if not token or item.get("start") is None or item.get("end") is None:
                continue
            start, end = float(item["start"]), float(item["end"])
            words.append({
                "start": round(start, 3),
                "end": round(max(end, start + 0.08), 3),
                "word": token,
                "probability": round(float(item.get("probability", 0.0)), 4),
            })

    payload = {"text": result.get("text", "").strip(), "words": words}
    WORDS_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[Whisper] Transcribed {len(words)} words")
    return payload


def ends_segment(token: str) -> bool:
    """Treat punctuation at the end of a token as a segment boundary."""
    token = token.rstrip('"\'”’»)]}')
    # Commas indicate a pause, not a new subtitle line.
    if token.endswith((",", "，", "、")):
        return False
    return bool(token) and unicodedata.category(token[-1]).startswith("P")


def split_segments(words: list[dict], max_words: int = 8, max_chars: int = 48) -> list[tuple[int, int]]:
    """Split on punctuation first, then wrap long segments into readable chunks."""
    punctuation_segments: list[tuple[int, int]] = []
    start = 0
    for i, item in enumerate(words):
        if ends_segment(str(item.get("word", ""))) or i == len(words) - 1:
            punctuation_segments.append((start, i + 1))
            start = i + 1

    chunks: list[tuple[int, int]] = []
    for first, stop in punctuation_segments:
        chunk_start = first
        for i in range(first, stop):
            candidate = [str(words[j].get("word", "")).strip() for j in range(chunk_start, i + 1)]
            if i > chunk_start and (len(candidate) > max_words or len(" ".join(candidate)) > max_chars):
                chunks.append((chunk_start, i))
                chunk_start = i
        if chunk_start < stop:
            chunks.append((chunk_start, stop))
    return chunks


def write_ass(words: list[dict], path: Path = ASS_FILE, masked_indices: set[int] | None = None, underline_indices: set[int] | None = None, meanings: dict[int, str] | None = None, progress_phase: str | None = None, progress_total_duration: float | None = None, progress_offset: float = 0.0, progress_boundary: float | None = None) -> None:
    """Render lyric-scroll captions while omitting selected vocabulary words."""
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 896
PlayResY: 1200
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Side,Liberation Sans,38,&H70FFFFFF,&H000000FF,&H90202A30,&H50000000,1,0,0,0,100,100,0,0,1,1.2,0,5,24,24,0,1
Style: Normal,Liberation Sans,40,&H00FFFFFF,&H000000FF,&H80202A30,&H50000000,1,0,0,0,100,100,0,0,1,1.5,0,5,20,20,0,1
Style: Active,Liberation Sans,40,&H001A6E00,&H000000FF,&H80202A30,&H50000000,1,0,0,0,100,100,0,0,1,1.5,0,5,20,20,0,1
Style: Mask,Liberation Sans,40,&HFFFFFFFF,&HFFFFFFFF,&H00FFFFFF,&H00FFFFFF,1,0,0,0,100,100,0,0,3,2,0,5,20,20,0,1
Style: MaskSide,Liberation Sans,38,&HFFFFFFFF,&HFFFFFFFF,&H00FFFFFF,&H00FFFFFF,1,0,0,0,100,100,0,0,3,2,0,5,24,24,0,1
Style: Meaning,Noto Sans CJK SC,42,&H00FFFFFF,&H000000FF,&H80202A30,&H50000000,1,0,0,0,100,100,0,0,1,1.2,0,5,20,20,0,1
Style: ProgressBg,Liberation Sans,30,&H66000000,&H000000FF,&H00000000,&H66000000,1,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1
Style: ProgressActive,Noto Sans CJK SC,30,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1
Style: ProgressInactive,Noto Sans CJK SC,30,&H99FFFFFF,&H000000FF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1
Style: ProgressPlayed,Liberation Sans,18,&H003A3A3A,&H000000FF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1
Style: ProgressDivider,Liberation Sans,18,&H0000E5FF,&H000000FF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,0,0,5,0,0,0,1
Style: ProgressTime,Liberation Sans,18,&H00FFFFFF,&H000000FF,&H80000000,&H00000000,1,0,0,0,100,100,0,0,1,0.8,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    from PIL import ImageFont
    font_path = "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"
    font_normal = ImageFont.truetype(font_path, 40)
    font_side = ImageFont.truetype(font_path, 38)
    words = [dict(item) for item in words]
    masked_indices = masked_indices or set()
    underline_indices = underline_indices or set()
    meanings = meanings or {}
    chunks = split_segments(words)
    for previous, current in zip(chunks, chunks[1:]):
        previous_end = float(words[previous[1] - 1]["end"])
        current_start = float(words[current[0]]["start"])
        if abs(previous_end - current_start) > 0.01:
            words[current[0]]["start"] = round(previous_end - 0.01, 3)

    def token_text(index: int) -> str:
        raw = str(words[index].get("word", "")).strip()
        if index in masked_indices and raw:
            # Keep the first character and replace every remaining character
            # with a hyphen. This preserves character count without overlays.
            raw = raw[0] + "-" * max(0, len(raw) - 1)
        rendered = ass_escape(raw)
        if index in underline_indices:
            rendered = r"{\u1\c&H00B469FF&}" + rendered + r"{\u0\c&H00FFFFFF&}"
        return rendered

    def chunk_text(bounds: tuple[int, int], fallback_style: str, active_index: int | None = None) -> str:
        first, stop = bounds
        rendered = []
        for j in range(first, stop):
            token = token_text(j)
            if j == active_index and fallback_style == "Normal":
                token = r"{\rActive}" + token + r"{\rNormal}"
            rendered.append(token)
        return " ".join(rendered)


    def word_centers(bounds: tuple[int, int], font, scale: float = 1.0) -> dict[int, int]:
        first, stop = bounds
        texts = [str(words[j].get("word", "")).strip() for j in range(first, stop)]
        widths = [font.getlength(t) * scale for t in texts]
        space = font.getlength(" ") * scale
        total = sum(widths) + space * max(0, len(widths) - 1)
        cursor = 448.0 - total / 2
        result = {}
        for j, width in zip(range(first, stop), widths):
            result[j] = round(cursor + width / 2)
            cursor += width + space
        return result

    rows: list[str] = []
    scroll_ms = 360
    row_step = 50
    for chunk_index, (first, stop) in enumerate(chunks):
        chunk_bounds = (first, stop)
        chunk_start = float(words[first]["start"])
        chunk_end = float(words[stop - 1]["end"])
        next_start = float(words[chunks[chunk_index + 1][0]]["start"]) if chunk_index + 1 < len(chunks) else chunk_end
        display_end = max(chunk_start + 0.10, next_start)
        duration_ms = max(100, round((display_end - chunk_start) * 1000))
        transition_start = max(chunk_start, display_end - scroll_ms / 1000)
        transition_span = max(0.001, display_end - transition_start)
        move_start = max(0, round((transition_start - chunk_start) * 1000))
        move_end = duration_ms
        center_y = 340
        clip = r"\clip(0,190,896,490)"

        # Side rows: each mask is its own one-word ASS event. BorderStyle=3
        # only reliably creates an opaque box for a complete dialogue event;
        # inline style resets inside a multi-word line are ignored by libass.
        for offset in (-3, -2, -1, 1, 2, 3):
            neighbor_index = chunk_index + offset
            if not (0 <= neighbor_index < len(chunks)):
                continue
            neighbor_bounds = chunks[neighbor_index]
            y = center_y + offset * row_step
            side_end = display_end + (0.06 if chunk_index + 1 < len(chunks) else 0.0)
            tag = rf"{{\an5\move(448,{y},448,{y-row_step},{move_start},{move_end})\blur0.25\fscx98\fscy98{clip}}}"
            rows.append(f"Dialogue: 0,{ass_time(chunk_start)},{ass_time(side_end)},Side,,0,0,0,,{tag}{chunk_text(neighbor_bounds, 'Side')}")

        centers = word_centers(chunk_bounds, font_normal)
        for active_index in range(first, stop):
            word_start = float(words[active_index]["start"])
            word_end = float(words[active_index + 1]["start"]) if active_index + 1 < stop else next_start
            word_end = max(word_start + 0.08, word_end)
            if word_end <= transition_start:
                center_tag = rf"{{\an5\pos(448,{center_y}){clip}}}"
            else:
                segment_start = max(word_start, transition_start)
                progress_start = (segment_start - transition_start) / transition_span
                progress_end = min(1.0, (word_end - transition_start) / transition_span)
                y_start = round(center_y - row_step * progress_start)
                y_end = round(center_y - row_step * progress_end)
                t_start = max(0, round((segment_start - word_start) * 1000))
                t_end = max(t_start + 1, round((word_end - word_start) * 1000))
                center_tag = rf"{{\an5\move(448,{y_start},448,{y_end},{t_start},{t_end}){clip}}}"
            rows.append(f"Dialogue: 1,{ass_time(word_start)},{ass_time(word_end)},Normal,,0,0,0,,{center_tag}{chunk_text(chunk_bounds, 'Normal', active_index)}")

    # Meaning cards use two fixed slots. Each card starts 0.2s before its
    # word and remains 0.2s after it. Always fill slot 1 first when available;
    # use slot 2 only while slot 1 is occupied. If both are occupied, the
    # oldest active card is replaced (FIFO).
    meaning_items = []
    for word_index, value in sorted(meanings.items(), key=lambda item: float(words[item[0]]["start"])):
        if not (0 <= word_index < len(words)):
            continue
        start = max(0.0, float(words[word_index]["start"]) - 0.2)
        end = float(words[word_index]["end"]) + 0.2
        meaning_items.append({"start": start, "end": end, "meaning": ass_escape(value)})

    active_slots = [None, None]
    for sequence, item in enumerate(meaning_items):
        start = item["start"]
        # Release cards whose display interval has already ended.
        for slot, active in enumerate(active_slots):
            if active is not None and active["end"] <= start:
                active_slots[slot] = None

        # Prefer the first (upper) position whenever it is vacant.
        if active_slots[0] is None:
            slot = 0
        elif active_slots[1] is None:
            slot = 1
        else:
            # Both positions are occupied: replace the oldest active card.
            slot = min(range(2), key=lambda n: active_slots[n]["sequence"])
            active_slots[slot]["end"] = start

        item["slot"] = slot
        item["sequence"] = sequence
        active_slots[slot] = item

    for item in meaning_items:
        start, end = item["start"], item["end"]
        if end <= start:
            continue
        y = 555 if item["slot"] == 0 else 625
        meaning_tag = rf"{{\an5\pos(448,{y})}}"
        rows.append(f"Dialogue: 2,{ass_time(start)},{ass_time(end)},Meaning,,0,0,0,,{meaning_tag}{item['meaning']}")

    # Bottom stage guide. Stage 1's poster is a separate opening segment,
    # so this overlay begins with its first spoken word, never on the cover.
    if progress_phase in {"mask", "meaning"} and words:
        guide_start = max(0.0, min(float(w["start"]) for w in words))
        guide_end = max(float(w["end"]) for w in words)
        if guide_end > guide_start:
            # Compact 40px-high guide (half the previous height).
            rows.append(f"Dialogue: 3,{ass_time(guide_start)},{ass_time(guide_end)},ProgressBg,,0,0,0,," + r"{\an7\pos(0,1160)\p1\bord0}m 0 0 l 896 0 896 40 0 40{\p0}")
            rows.append(f"Dialogue: 4,{ass_time(guide_start)},{ass_time(guide_end)},ProgressBg,,0,0,0,," + r"{\an5\pos(448,1180)\p1\bord0}m 447 8 l 449 8 449 32 447 32{\p0}")
            left_style = "ProgressActive" if progress_phase == "mask" else "ProgressInactive"
            right_style = "ProgressActive" if progress_phase == "meaning" else "ProgressInactive"
            rows.append(f"Dialogue: 9,{ass_time(guide_start)},{ass_time(guide_end)},{left_style},,0,0,0,," + r"{\an5\pos(224,1180)}难词挖空")
            rows.append(f"Dialogue: 9,{ass_time(guide_start)},{ass_time(guide_end)},{right_style},,0,0,0,," + r"{\an5\pos(672,1180)}结尾处有难词总结")

            # Shared overall progress across the two learning passes.
            track_y = 1158
            total = max(float(progress_total_duration or (progress_offset + guide_end)), 0.001)
            boundary = float(progress_boundary if progress_boundary is not None else progress_offset)
            divider_x = max(1, min(895, round(896 * boundary / total)))
            # Pale full-length track, a time-labelled divider, and a grey
            # played section that continues seamlessly into the replay.
            rows.append(f"Dialogue: 6,{ass_time(guide_start)},{ass_time(guide_end)},ProgressInactive,,0,0,0,," + rf"{{\an7\pos(0,{track_y})\p1\bord0}}m 0 0 l 896 0 896 42 0 42{{\p0}}")
            rows.append(f"Dialogue: 8,{ass_time(guide_start)},{ass_time(guide_end)},ProgressDivider,,0,0,0,," + rf"{{\an7\pos({divider_x - 3},1156)\p1\bord0}}m 0 0 l 6 0 6 46 0 46{{\p0}}")
            boundary_rounded = int(round(boundary))
            boundary_minutes = boundary_rounded // 60
            boundary_seconds = boundary_rounded % 60
            rows.append(f"Dialogue: 8,{ass_time(guide_start)},{ass_time(guide_end)},ProgressTime,,0,0,0,," + rf"{{\an5\pos({divider_x},1150)}}{boundary_minutes:02d}:{boundary_seconds:02d}")
            duration = guide_end - guide_start
            elapsed = 0.0
            while elapsed < duration:
                next_elapsed = min(duration, elapsed + 1.0)
                global_elapsed = min(total, max(0.0, progress_offset + guide_start + elapsed))
                width = max(1, round(896 * global_elapsed / total))
                rows.append(f"Dialogue: 7,{ass_time(guide_start + elapsed)},{ass_time(guide_start + next_elapsed)},ProgressPlayed,,0,0,0,," + rf"{{\an7\pos(0,{track_y})\p1\bord0}}m 0 0 l {width} 0 {width} 42 0 42{{\p0}}")
                elapsed = next_elapsed

    path.write_text(header + "\n".join(rows) + "\n", encoding="utf-8")

def generate_word_poster(output_path: Path = WORD_CARD) -> Path:
    """Generate the opening poster with /workspace/wod's word-card logic."""
    generator_path = WOD_SOURCE_DIR / "word-day.py"
    background_path = WOD_SOURCE_DIR / "input.png"
    metadata_path = DATA / "metadata.json"

    if not generator_path.exists():
        raise FileNotFoundError(f"WOD poster generator not found: {generator_path}")
    if not background_path.exists():
        raise FileNotFoundError(f"WOD poster background not found: {background_path}")
    if not metadata_path.exists():
        raise FileNotFoundError(f"Word metadata not found: {metadata_path}")

    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    target_word = str(metadata.get("word", "")).strip()

    # Match the reference pipeline: parse the original lowercase headword from
    # the cached Merriam-Webster page before looking up its dictionary meaning.
    html_path = DATA / "word_of_the_day.html"
    if html_path.exists():
        source_dir_for_parser = str(WOD_SOURCE_DIR)
        if source_dir_for_parser not in sys.path:
            sys.path.insert(0, source_dir_for_parser)
        from get_content import parse_html_content
        parsed = parse_html_content(html_path.read_text(encoding="utf-8"))
        target_word = str(parsed.get("word", "")).strip() or target_word

    if not target_word:
        raise RuntimeError("Cannot generate WOD poster: metadata has no word.")

    source_dir = str(WOD_SOURCE_DIR)
    if source_dir not in sys.path:
        sys.path.insert(0, source_dir)

    spec = importlib.util.spec_from_file_location("wod_word_day_module", generator_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load WOD poster generator: {generator_path}")
    module = importlib.util.module_from_spec(spec)

    previous_cwd = Path.cwd()
    try:
        # The reference generator resolves fonts from ./fonts.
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



def generate_vocabulary_end_card(entries: list[dict], background_path: Path, output_path: Path) -> Path:
    """Render a 10-word bilingual recap over data/bg.png, sized for 896x1200."""
    from PIL import Image, ImageDraw, ImageFont

    if not background_path.exists():
        raise FileNotFoundError(f"Vocabulary recap background not found: {background_path}")
    if len(entries) != 10:
        raise RuntimeError(f"Vocabulary recap requires exactly 10 words, got {len(entries)}")

    base = Image.open(background_path).convert("RGBA").resize((896, 1200))
    # A restrained dark wash keeps the supplied background visible while
    # ensuring both English and Chinese text remain legible.
    wash = Image.new("RGBA", base.size, (8, 15, 24, 105))
    base = Image.alpha_composite(base, wash)
    draw = ImageDraw.Draw(base, "RGBA")
    en_font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    zh_font_path = "/workspace/wod-video/data/Hiragino Sans GB.otf"
    if not Path(zh_font_path).exists():
        raise FileNotFoundError(f"Cover Chinese font not found: {zh_font_path}")
    title_font = ImageFont.truetype(en_font_path, 38)
    word_font = ImageFont.truetype(en_font_path, 27)
    meaning_font = ImageFont.truetype(zh_font_path, 26)
    small_font = ImageFont.truetype(en_font_path, 18)

    title = "TODAY'S VOCABULARY"
    draw.text((448, 52), title, font=title_font, fill=(255, 255, 255, 255), anchor="mt",
              stroke_width=1, stroke_fill=(0, 0, 0, 120))
    draw.rounded_rectangle((390, 111, 506, 116), radius=3, fill=(255, 190, 215, 245))

    def wrap_pixels(text: str, font, max_width: int) -> list[str]:
        lines: list[str] = []
        for paragraph in str(text or "").splitlines() or [""]:
            current = ""
            # Keep Chinese continuous text wrap-safe at character boundaries;
            # English words are kept intact where possible.
            chunks = paragraph.split(" ") if " " in paragraph else list(paragraph)
            for chunk in chunks:
                candidate = chunk if not current else (current + (" " if " " in paragraph else "") + chunk)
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
    for i, item in enumerate(entries):
        col, row = i % 2, i // 2
        x = margin_x + col * (col_w + gap_x)
        y = top + row * (card_h + gap_y)
        draw.rounded_rectangle((x, y, x + col_w, y + card_h), radius=18,
                               fill=(10, 18, 29, 178), outline=(255, 255, 255, 92), width=2)
        number = f"{i + 1:02d}"
        draw.text((x + 16, y + 13), number, font=small_font, fill=(255, 190, 215, 255))
        word = str(item.get("text", "")).strip()
        meaning = str(item.get("zh_meaning", "")).strip()
        word_lines = wrap_pixels(word, word_font, col_w - 36)
        yy = y + 43
        for line in word_lines[:2]:
            draw.text((x + 18, yy), line, font=word_font, fill=(255, 255, 255, 255),
                      stroke_width=1, stroke_fill=(0, 0, 0, 100))
            yy += 35
        yy += 5
        meaning_lines = wrap_pixels(meaning, meaning_font, col_w - 36)
        for line in meaning_lines[:3]:
            draw.text((x + 18, yy), line, font=meaning_font, fill=(255, 224, 235, 255))
            yy += 31

    # Keep a safe footer clear of the final card and within the frame.
    draw.text((448, 1182), "REVIEW • REMEMBER • REPEAT", font=small_font,
              fill=(255, 255, 255, 220), anchor="mm")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    base.convert("RGB").save(output_path, quality=95)
    print(f"[Vocabulary recap] Generated {output_path}")
    return output_path

def make_video(
    words: list[dict],
    background: Path,
    audio: Path,
    output: Path,
    intro_audio: Path | None = INTRO_AUDIO,
    poster_path: Path | None = None,
    vocabulary_refresh: bool = False,
    progress_phase: str | None = None,
    progress_total_duration: float | None = None,
    progress_offset: float = 0.0,
    progress_boundary: float | None = None,
) -> None:
    if not background.exists():
        raise FileNotFoundError(
            f"Background image missing: {background}. Put the uploaded image at data/input.png."
        )
    if not words:
        raise RuntimeError("Whisper returned no word timestamps.")
    if not audio.exists():
        raise FileNotFoundError(f"WOD audio missing: {audio}")
    if intro_audio is not None and not intro_audio.exists():
        raise FileNotFoundError(f"Intro audio missing: {intro_audio}")

    # The first subtitle (center and upcoming side row) starts at the first
    # word timestamp. Show the generated word card until that exact moment.
    valid_starts = [float(item["start"]) for item in words if item.get("start") is not None]
    if not valid_starts:
        raise RuntimeError("No valid word start timestamps; cannot determine poster duration.")
    poster_duration = max(0.0, min(valid_starts))
    if poster_path is None and poster_duration > 0:
        poster_path = generate_word_poster()
    if poster_path is not None and not poster_path.exists():
        raise FileNotFoundError(f"WOD poster missing: {poster_path}")
    show_poster = poster_path is not None and poster_duration > 0

    duration_result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(audio)],
        check=True, capture_output=True, text=True,
    )
    audio_duration = float(duration_result.stdout.strip())

    # Select vocabulary from the plain transcript, then mask those exact tokens
    # in every subtitle row where they appear. The JSON cache avoids repeat calls.
    from vocabulary import select_vocabulary, vocabulary_word_indices
    metadata = json.loads((DATA / "metadata.json").read_text(encoding="utf-8")) if (DATA / "metadata.json").exists() else {}
    vocab = select_vocabulary(words, str(metadata.get("word", "")), refresh=vocabulary_refresh)
    masked_indices = vocabulary_word_indices(words, vocab)
    if len(masked_indices) < 10:
        raise RuntimeError(f"Only {len(masked_indices)} selected word occurrences could be mapped to subtitle timestamps.")
    print("[Vocabulary] Omitting selected words from captions:")
    for item in vocab:
        print(f"  {item['lemma']} | {item['text']} | {item['zh_meaning']}")
    write_ass(words, masked_indices=masked_indices, progress_phase=progress_phase, progress_total_duration=progress_total_duration, progress_offset=progress_offset, progress_boundary=progress_boundary)

    # Keep the poster input finite. Once it reaches EOF, overlay passes through
    # the regular background; this avoids an endlessly looping overlay input.
    cmd = ["ffmpeg", "-y"]
    if show_poster:
        cmd.extend([
            "-loop", "1", "-framerate", "30", "-t", f"{poster_duration:.3f}",
            "-i", str(poster_path),
        ])
    cmd.extend(["-loop", "1", "-framerate", "30", "-i", str(background)])

    background_index = 1 if show_poster else 0
    wod_audio_index = background_index + 1
    cmd.extend(["-i", str(audio)])
    intro_index = wod_audio_index + 1
    if intro_audio is not None:
        cmd.extend(["-i", str(intro_audio)])

    filter_parts: list[str] = []
    # WOD narration stays at 20% from 0–4s; cue audio starts at 1s.
    if intro_audio is not None:
        filter_parts.extend([
            f"[{wod_audio_index}:a]volume=0.2:enable='between(t,0,4)'[wod]",
            f"[{intro_index}:a]adelay=1000|1000[cue]",
            "[wod][cue]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.95:level=false[aout]",
        ])
    else:
        filter_parts.append(f"[{wod_audio_index}:a]anull[aout]")

    if show_poster:
        filter_parts.append(
            f"[{background_index}:v][0:v]overlay=0:0:eof_action=pass:repeatlast=0[with_poster]"
            f";[with_poster]ass={ASS_FILE}[vout]"
        )
    else:
        filter_parts.append(f"[{background_index}:v]ass={ASS_FILE}[vout]")

    cmd.extend([
        "-filter_complex", ";".join(filter_parts),
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-tune", "stillimage", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart",
        "-t", f"{audio_duration:.3f}", str(output),
    ])
    print(f"[Poster] visible for {poster_duration:.3f}s before the first subtitle")
    print(f"[Output] capped at WOD audio duration {audio_duration:.3f}s")
    print("[FFmpeg] " + " ".join(cmd))
    subprocess.run(cmd, check=True)
    print(f"[Done] {output} ({output.stat().st_size:,} bytes)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="medium", help="OpenAI Whisper model: tiny/base/small/medium/large")
    parser.add_argument("--background", type=Path, default=BACKGROUND)
    parser.add_argument("--audio", type=Path, default=AUDIO)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--refresh-vocab", action="store_true", help="Force Groq to select a fresh set of 10 words")
    args = parser.parse_args()
    result = whisper_transcribe(args.audio, args.model)
    print("[Transcript]", result["text"])
    for word in result["words"]:
        print(f'{word["start"]:7.3f} --> {word["end"]:7.3f}  {word["word"]}')
    make_video(result["words"], args.background, args.audio, args.output, vocabulary_refresh=args.refresh_vocab)


if __name__ == "__main__":
    main()
