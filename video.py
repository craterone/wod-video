from __future__ import annotations

import argparse
import json
import subprocess
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
AUDIO = DATA / "audio.mp3"
BACKGROUND = DATA / "input.png"
WORDS_JSON = DATA / "words.json"
ASS_FILE = DATA / "captions.ass"
OUTPUT = DATA / "wod_video.mp4"


def ass_time(seconds: float) -> str:
    cs = max(0, round(seconds * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02}:{s:02}.{cs:02}"


def ass_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", " ")


def whisperx_transcribe(audio_path: Path, model_name: str = "base") -> dict:
    import torch
    import whisperx

    device = "cuda" if torch.cuda.is_available() else "cpu"
    compute_type = "float16" if device == "cuda" else "int8"
    print(f"[WhisperX] device={device}, compute_type={compute_type}, model={model_name}")
    audio = whisperx.load_audio(str(audio_path))
    model = whisperx.load_model(model_name, device, compute_type=compute_type, language="en")
    result = model.transcribe(audio, batch_size=8)
    # The page supplies the canonical headword. Very short isolated pronunciations
    # are often hallucinated by ASR (e.g. Wabi-sabi -> "Lobby Sobby"). Use the
    # page headword as alignment text, while retaining WhisperX forced word timing.
    page_meta = json.loads((DATA / "metadata.json").read_text(encoding="utf-8")) if (DATA / "metadata.json").exists() else {}
    headword = str(page_meta.get("word", "")).strip()
    segments = result["segments"]
    if headword and segments:
        segments = [{"start": segments[0]["start"], "end": segments[-1]["end"], "text": headword}]
    align_model, metadata = whisperx.load_align_model(language_code="en", device=device)
    aligned = whisperx.align(segments, align_model, metadata, audio, device,
                             return_char_alignments=False)

    words = []
    for segment in aligned.get("segments", []):
        for item in segment.get("words", []):
            token = item.get("word", "").strip()
            if not token or "start" not in item or "end" not in item:
                continue
            start, end = float(item["start"]), float(item["end"])
            if end <= start:
                end = start + 0.08
            words.append({"start": round(start, 3), "end": round(end, 3),
                          "word": token, "score": item.get("score")})
    payload = {"text": aligned.get("text", result.get("text", "")).strip(), "words": words}
    WORDS_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def ends_segment(token: str) -> bool:
    """Treat punctuation at the end of a token as a segment boundary."""
    token = token.rstrip('"\'”’»)]}')
    return bool(token) and unicodedata.category(token[-1]).startswith("P")


def write_ass(words: list[dict], path: Path = ASS_FILE) -> None:
    # Keep each punctuation-delimited segment on one line. Every word receives
    # its own timed cue; only that word is highlighted while the full segment
    # remains visible. Joining tokens explicitly inserts spaces between words.
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 896
PlayResY: 1200
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Normal,DejaVu Sans,36,&H00FFFFFF,&H000000FF,&H80202A30,&H50000000,0,0,0,0,100,100,0,0,1,2,0,5,24,24,0,1
Style: Active,DejaVu Sans,42,&H0000F5FF,&H000000FF,&H80202A30,&H50000000,1,0,0,0,100,100,0,0,1,2,0,5,24,24,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    rows = []
    segments: list[tuple[int, int]] = []
    segment_start = 0
    for i, item in enumerate(words):
        if ends_segment(str(item.get("word", ""))) or i == len(words) - 1:
            segments.append((segment_start, i + 1))
            segment_start = i + 1

    for first, stop in segments:
        tokens = [ass_escape(str(words[j]["word"]).strip()) for j in range(first, stop)]
        for active_index in range(first, stop):
            start = float(words[active_index]["start"])
            next_start = (float(words[active_index + 1]["start"])
                          if active_index + 1 < len(words)
                          else float(words[active_index]["end"]))
            end = max(start + 0.08, next_start)
            rendered = []
            for offset, token in enumerate(tokens):
                if first + offset == active_index:
                    rendered.append(r"{\rActive}" + token + r"{\rNormal}")
                else:
                    rendered.append(token)
            line = " ".join(rendered)
            text = r"{\an5\pos(448,600)}" + line
            rows.append(f"Dialogue: 0,{ass_time(start)},{ass_time(end)},Normal,,0,0,0,,{text}")
    path.write_text(header + "\n".join(rows) + "\n", encoding="utf-8")


def make_video(words: list[dict], background: Path, audio: Path, output: Path) -> None:
    if not background.exists():
        raise FileNotFoundError(
            f"Background image missing: {background}. Put the uploaded image at data/input.png."
        )
    if not words:
        raise RuntimeError("WhisperX returned no aligned word timestamps.")
    write_ass(words)
    # ASS keeps one complete punctuation-delimited segment on screen and
    # highlights the currently spoken word.
    cmd = [
        "ffmpeg", "-y", "-loop", "1", "-framerate", "30", "-i", str(background),
        "-i", str(audio), "-vf", f"ass={ASS_FILE}",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-tune", "stillimage", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart",
        str(output),
    ]
    print("[FFmpeg] " + " ".join(cmd))
    subprocess.run(cmd, check=True)
    print(f"[Done] {output} ({output.stat().st_size:,} bytes)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="base", help="WhisperX model: tiny/base/small/medium/large-v3")
    parser.add_argument("--background", type=Path, default=BACKGROUND)
    parser.add_argument("--audio", type=Path, default=AUDIO)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args()
    result = whisperx_transcribe(args.audio, args.model)
    print("[Transcript]", result["text"])
    for word in result["words"]:
        print(f'{word["start"]:7.3f} --> {word["end"]:7.3f}  {word["word"]}')
    make_video(result["words"], args.background, args.audio, args.output)


if __name__ == "__main__":
    main()
