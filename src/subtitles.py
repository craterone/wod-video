"""ASS 滚动字幕、双槽中文释义与底部连续进度条生成模块。"""
from __future__ import annotations

import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
ASS_FILE = DATA / "captions.ass"

ASS_HEADER = """[Script Info]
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


def ass_time(seconds: float) -> str:
    """将秒数格式化为 ASS 时间戳（H:MM:SS.CC）。"""
    cs = max(0, round(seconds * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02}:{s:02}.{cs:02}"


def ass_escape(value: str) -> str:
    """转义 ASS 文本中的控制字符。"""
    return (
        value.replace("\\", "\\\\")
        .replace("{", "\\{")
        .replace("}", "\\}")
        .replace("\n", " ")
    )


def shift_words(words: list[dict], offset_seconds: float) -> list[dict]:
    """将全部词级时间戳平移指定偏移量（用于 Stage 3 裁剪后的复听对齐）。"""
    shifted: list[dict] = []
    for item in words:
        updated = dict(item)
        updated["start"] = round(float(item["start"]) - offset_seconds, 3)
        updated["end"] = round(float(item["end"]) - offset_seconds, 3)
        shifted.append(updated)
    return shifted


def ends_segment(token: str) -> bool:
    """判断单词末尾标点是否为字幕断句边界（逗号仅作停顿不断行）。"""
    token = token.rstrip('"\'”’»)]}')
    if token.endswith((",", "，", "、")):
        return False
    return bool(token) and unicodedata.category(token[-1]).startswith("P")


def split_segments(
    words: list[dict],
    max_words: int = 8,
    max_chars: int = 48,
) -> list[tuple[int, int]]:
    """先按句末标点分段，再按词数与字符宽度拆分为易读字幕行。"""
    punctuation_segments: list[tuple[int, int]] = []
    start = 0
    for index, item in enumerate(words):
        if ends_segment(str(item.get("word", ""))) or index == len(words) - 1:
            punctuation_segments.append((start, index + 1))
            start = index + 1

    chunks: list[tuple[int, int]] = []
    for first, stop in punctuation_segments:
        chunk_start = first
        for index in range(first, stop):
            candidate = [
                str(words[j].get("word", "")).strip()
                for j in range(chunk_start, index + 1)
            ]
            if index > chunk_start and (
                len(candidate) > max_words or len(" ".join(candidate)) > max_chars
            ):
                chunks.append((chunk_start, index))
                chunk_start = index
        if chunk_start < stop:
            chunks.append((chunk_start, stop))
    return chunks


def _build_lyric_rows(
    words: list[dict],
    chunks: list[tuple[int, int]],
    *,
    masked_indices: set[int],
    underline_indices: set[int],
) -> list[str]:
    """生成滚动歌词主行与上下三行上下文的 ASS 事件。"""

    def format_token(index: int) -> str:
        raw = str(words[index].get("word", "")).strip()
        if index in masked_indices and raw:
            # 保留首字母并用连字符替换其余字符，保持原有宽度不产生视觉跳动
            raw = raw[0] + "-" * max(0, len(raw) - 1)
        rendered = ass_escape(raw)
        if index in underline_indices:
            rendered = r"{\u1\c&H00B469FF&}" + rendered + r"{\u0\c&H00FFFFFF&}"
        return rendered

    def format_chunk(
        bounds: tuple[int, int],
        fallback_style: str,
        active_index: int | None = None,
    ) -> str:
        first, stop = bounds
        rendered: list[str] = []
        for idx in range(first, stop):
            token = format_token(idx)
            if idx == active_index and fallback_style == "Normal":
                token = r"{\rActive}" + token + r"{\rNormal}"
            rendered.append(token)
        return " ".join(rendered)

    rows: list[str] = []
    scroll_ms = 360
    row_step = 50
    center_y = 340
    clip = r"\clip(0,190,896,490)"

    for chunk_index, (first, stop) in enumerate(chunks):
        chunk_bounds = (first, stop)
        chunk_start = float(words[first]["start"])
        chunk_end = float(words[stop - 1]["end"])
        next_start = (
            float(words[chunks[chunk_index + 1][0]]["start"])
            if chunk_index + 1 < len(chunks)
            else chunk_end
        )
        display_end = max(chunk_start + 0.10, next_start)
        duration_ms = max(100, round((display_end - chunk_start) * 1000))
        transition_start = max(chunk_start, display_end - scroll_ms / 1000)
        transition_span = max(0.001, display_end - transition_start)
        move_start = max(0, round((transition_start - chunk_start) * 1000))
        move_end = duration_ms

        # 渲染当前活跃行上下的上下文歌词行
        for offset in (-3, -2, -1, 1, 2, 3):
            neighbor_index = chunk_index + offset
            if not (0 <= neighbor_index < len(chunks)):
                continue
            neighbor_bounds = chunks[neighbor_index]
            y = center_y + offset * row_step
            side_end = display_end + (0.06 if chunk_index + 1 < len(chunks) else 0.0)
            tag = (
                rf"{{\an5\move(448,{y},448,{y - row_step},{move_start},{move_end})"
                rf"\blur0.25\fscx98\fscy98{clip}}}"
            )
            rows.append(
                f"Dialogue: 0,{ass_time(chunk_start)},{ass_time(side_end)},Side,,0,0,0,,"
                f"{tag}{format_chunk(neighbor_bounds, 'Side')}"
            )

        # 渲染当前逐词高亮的居中主行
        for active_index in range(first, stop):
            word_start = float(words[active_index]["start"])
            word_end = (
                float(words[active_index + 1]["start"])
                if active_index + 1 < stop
                else next_start
            )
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
                center_tag = (
                    rf"{{\an5\move(448,{y_start},448,{y_end},{t_start},{t_end}){clip}}}"
                )
            rows.append(
                f"Dialogue: 1,{ass_time(word_start)},{ass_time(word_end)},Normal,,0,0,0,,"
                f"{center_tag}{format_chunk(chunk_bounds, 'Normal', active_index)}"
            )

    return rows


def _build_meaning_rows(words: list[dict], meanings: dict[int, str]) -> list[str]:
    """生成双槽位中文释义卡片事件（提前 0.2s 出现、延后 0.2s 消失，满槽按 FIFO 替换）。"""
    meaning_items: list[dict] = []
    for word_index, value in sorted(
        meanings.items(),
        key=lambda item: float(words[item[0]]["start"]),
    ):
        if not (0 <= word_index < len(words)):
            continue
        start = max(0.0, float(words[word_index]["start"]) - 0.2)
        end = float(words[word_index]["end"]) + 0.2
        meaning_items.append(
            {"start": start, "end": end, "meaning": ass_escape(value)}
        )

    active_slots: list[dict | None] = [None, None]
    for sequence, item in enumerate(meaning_items):
        start = item["start"]
        for slot, active in enumerate(active_slots):
            if active is not None and active["end"] <= start:
                active_slots[slot] = None

        if active_slots[0] is None:
            slot = 0
        elif active_slots[1] is None:
            slot = 1
        else:
            slot = min(range(2), key=lambda idx: active_slots[idx]["sequence"])
            active_slots[slot]["end"] = start

        item["slot"] = slot
        item["sequence"] = sequence
        active_slots[slot] = item

    rows: list[str] = []
    for item in meaning_items:
        start, end = item["start"], item["end"]
        if end <= start:
            continue
        y = 555 if item["slot"] == 0 else 625
        rows.append(
            f"Dialogue: 2,{ass_time(start)},{ass_time(end)},Meaning,,0,0,0,,"
            rf"{{\an5\pos(448,{y})}}{item['meaning']}"
        )
    return rows


def _build_progress_rows(
    words: list[dict],
    *,
    progress_phase: str | None,
    progress_total_duration: float | None,
    progress_offset: float,
    progress_boundary: float | None,
) -> list[str]:
    """生成底部两阶段衔接进度条与阶段引导标签事件。"""
    if progress_phase not in {"mask", "meaning"} or not words:
        return []

    guide_start = max(0.0, min(float(w["start"]) for w in words))
    guide_end = max(float(w["end"]) for w in words)
    if guide_end <= guide_start:
        return []

    rows: list[str] = []
    start_ts = ass_time(guide_start)
    end_ts = ass_time(guide_end)

    rows.append(
        f"Dialogue: 3,{start_ts},{end_ts},ProgressBg,,0,0,0,,"
        r"{\an7\pos(0,1160)\p1\bord0}m 0 0 l 896 0 896 40 0 40{\p0}"
    )
    rows.append(
        f"Dialogue: 4,{start_ts},{end_ts},ProgressBg,,0,0,0,,"
        r"{\an5\pos(448,1180)\p1\bord0}m 447 8 l 449 8 449 32 447 32{\p0}"
    )

    left_style = "ProgressActive" if progress_phase == "mask" else "ProgressInactive"
    right_style = "ProgressActive" if progress_phase == "meaning" else "ProgressInactive"
    rows.append(
        f"Dialogue: 9,{start_ts},{end_ts},{left_style},,0,0,0,,"
        r"{\an5\pos(224,1180)}难词挖空"
    )
    rows.append(
        f"Dialogue: 9,{start_ts},{end_ts},{right_style},,0,0,0,,"
        r"{\an5\pos(672,1180)}结尾处有难词总结"
    )

    track_y = 1158
    total = max(float(progress_total_duration or (progress_offset + guide_end)), 0.001)
    boundary = float(progress_boundary if progress_boundary is not None else progress_offset)
    divider_x = max(1, min(895, round(896 * boundary / total)))

    rows.append(
        f"Dialogue: 6,{start_ts},{end_ts},ProgressInactive,,0,0,0,,"
        rf"{{\an7\pos(0,{track_y})\p1\bord0}}m 0 0 l 896 0 896 42 0 42{{\p0}}"
    )
    rows.append(
        f"Dialogue: 8,{start_ts},{end_ts},ProgressDivider,,0,0,0,,"
        rf"{{\an7\pos({divider_x - 3},1156)\p1\bord0}}m 0 0 l 6 0 6 46 0 46{{\p0}}"
    )
    boundary_rounded = int(round(boundary))
    boundary_minutes, boundary_seconds = divmod(boundary_rounded, 60)
    rows.append(
        f"Dialogue: 8,{start_ts},{end_ts},ProgressTime,,0,0,0,,"
        rf"{{\an5\pos({divider_x},1150)}}{boundary_minutes:02d}:{boundary_seconds:02d}"
    )

    duration = guide_end - guide_start
    elapsed = 0.0
    while elapsed < duration:
        next_elapsed = min(duration, elapsed + 1.0)
        global_elapsed = min(total, max(0.0, progress_offset + guide_start + elapsed))
        width = max(1, round(896 * global_elapsed / total))
        rows.append(
            f"Dialogue: 7,{ass_time(guide_start + elapsed)},{ass_time(guide_start + next_elapsed)},"
            f"ProgressPlayed,,0,0,0,,"
            rf"{{\an7\pos(0,{track_y})\p1\bord0}}m 0 0 l {width} 0 {width} 42 0 42{{\p0}}"
        )
        elapsed = next_elapsed

    return rows


def write_ass(
    words: list[dict],
    path: Path = ASS_FILE,
    masked_indices: set[int] | None = None,
    underline_indices: set[int] | None = None,
    meanings: dict[int, str] | None = None,
    progress_phase: str | None = None,
    progress_total_duration: float | None = None,
    progress_offset: float = 0.0,
    progress_boundary: float | None = None,
) -> Path:
    """生成滚动字幕、难词遮罩/高亮、释义卡片与底部进度条的 ASS 文件。"""
    normalized_words = [dict(item) for item in words]
    chunks = split_segments(normalized_words)
    for previous, current in zip(chunks, chunks[1:]):
        previous_end = float(normalized_words[previous[1] - 1]["end"])
        current_start = float(normalized_words[current[0]]["start"])
        if abs(previous_end - current_start) > 0.01:
            normalized_words[current[0]]["start"] = round(previous_end - 0.01, 3)

    rows: list[str] = []
    rows.extend(
        _build_lyric_rows(
            normalized_words,
            chunks,
            masked_indices=masked_indices or set(),
            underline_indices=underline_indices or set(),
        )
    )
    rows.extend(_build_meaning_rows(normalized_words, meanings or {}))
    rows.extend(
        _build_progress_rows(
            normalized_words,
            progress_phase=progress_phase,
            progress_total_duration=progress_total_duration,
            progress_offset=progress_offset,
            progress_boundary=progress_boundary,
        )
    )

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(ASS_HEADER + "\n".join(rows) + "\n", encoding="utf-8")
    return path
