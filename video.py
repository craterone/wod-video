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
INTRO_AUDIO = DATA / "1.mp3"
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


def write_ass(words: list[dict], path: Path = ASS_FILE) -> None:
    # Three-row karaoke layout: previous segment above, active segment centered,
    # and next segment below. Side rows slide toward the center and fade subtly.
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 896
PlayResY: 1200
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Side,URW Gothic,38,&H70FFFFFF,&H000000FF,&H90202A30,&H50000000,0,0,0,0,100,100,0,0,1,1.5,0,5,28,28,0,1
Style: Normal,URW Gothic,40,&H00FFFFFF,&H000000FF,&H80202A30,&H50000000,0,0,0,0,100,100,0,0,1,2,0,5,24,24,0,1
Style: Active,URW Gothic,40,&H001A6E00,&H000000FF,&H80202A30,&H50000000,0,0,0,0,100,100,0,0,1,2,0,5,24,24,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    # Copy timestamps before applying sentence-boundary alignment. If adjacent
    # sentences have a gap or overlap larger than 10 ms, pull the next sentence
    # forward so its first word starts 10 ms before the previous sentence ends.
    words = [dict(item) for item in words]
    chunks = split_segments(words)
    for previous, current in zip(chunks, chunks[1:]):
        previous_end = float(words[previous[1] - 1]["end"])
        current_start = float(words[current[0]]["start"])
        if abs(previous_end - current_start) > 0.01:
            words[current[0]]["start"] = round(previous_end - 0.01, 3)

    rows: list[str] = []

    def chunk_text(first: int, stop: int) -> str:
        return " ".join(ass_escape(str(words[j].get("word", "")).strip()) for j in range(first, stop))

    for chunk_index, (first, stop) in enumerate(chunks):
        chunk_start = float(words[first]["start"])
        chunk_end = float(words[stop - 1]["end"])
        start_ts, end_ts = ass_time(chunk_start), ass_time(max(chunk_start + 0.1, chunk_end))

        if chunk_index > 0:
            upper = chunk_text(*chunks[chunk_index - 1])
            text = r"{\an5\move(448,175,448,190,0,220)\fad(140,100)\blur0.5\fscx96\fscy96}" + upper
            rows.append(f"Dialogue: 0,{start_ts},{end_ts},Side,,0,0,0,,{text}")
        if chunk_index + 1 < len(chunks):
            next_first, next_stop = chunks[chunk_index + 1]
            lower = chunk_text(next_first, next_stop)
            text = r"{\an5\move(448,405,448,390,0,220)\fad(140,100)\blur0.5\fscx96\fscy96}" + lower
            rows.append(f"Dialogue: 0,{start_ts},{end_ts},Side,,0,0,0,,{text}")

            # During the silent gap, keep both neighboring sentences visible:
            # the sentence that just finished above and the upcoming sentence below.
            pause_start = chunk_end
            pause_end = float(words[next_first]["start"])
            if pause_end - pause_start >= 0.06:
                current = chunk_text(first, stop)
                upper_pause = r"{\an5\pos(448,190)\fad(0,120)\blur0.5\fscx96\fscy96}" + current
                lower_pause = r"{\an5\pos(448,390)\fad(0,120)\blur0.5\fscx96\fscy96}" + lower
                rows.append(
                    f"Dialogue: 0,{ass_time(pause_start)},{ass_time(pause_end)},Side,,0,0,0,,{upper_pause}"
                )
                rows.append(
                    f"Dialogue: 0,{ass_time(pause_start)},{ass_time(pause_end)},Side,,0,0,0,,{lower_pause}"
                )

        for active_index in range(first, stop):
            word_start = float(words[active_index]["start"])
            next_start = float(words[active_index + 1]["start"]) if active_index + 1 < stop else chunk_end
            word_end = max(word_start + 0.08, next_start)
            rendered = []
            for index in range(first, stop):
                token = ass_escape(str(words[index].get("word", "")).strip())
                rendered.append((r"{\rActive}" + token + r"{\rNormal}") if index == active_index else token)
            # Keep the center row on a higher layer and start it on the exact
            # word timestamp, synchronized with both side rows.
            text = r"{\an5\pos(448,290)}" + " ".join(rendered)
            rows.append(f"Dialogue: 1,{ass_time(word_start)},{ass_time(word_end)},Normal,,0,0,0,,{text}")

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


def make_video(
    words: list[dict],
    background: Path,
    audio: Path,
    output: Path,
    intro_audio: Path | None = INTRO_AUDIO,
    poster_path: Path | None = None,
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

    write_ass(words)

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
    args = parser.parse_args()
    result = whisper_transcribe(args.audio, args.model)
    print("[Transcript]", result["text"])
    for word in result["words"]:
        print(f'{word["start"]:7.3f} --> {word["end"]:7.3f}  {word["word"]}')
    make_video(result["words"], args.background, args.audio, args.output)


if __name__ == "__main__":
    main()
