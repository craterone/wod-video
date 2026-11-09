from __future__ import annotations

import argparse
import json
import subprocess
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


def write_ass(words: list[dict], path: Path = ASS_FILE) -> None:
    # Each word gets a cue with previous/current/next context. The current word
    # occupies the middle row and uses a contrasting highlight color.
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 896
PlayResY: 1200
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Normal,DejaVu Sans,42,&H00FFFFFF,&H000000FF,&H80202A30,&H50000000,0,0,0,0,100,100,0,0,1,2,0,5,35,35,0,1
Style: Active,DejaVu Sans,54,&H0000F5FF,&H000000FF,&H80202A30,&H50000000,1,0,0,0,100,100,0,0,1,2,0,5,35,35,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    rows = []
    for i, item in enumerate(words):
        start = float(item["start"])
        next_start = float(words[i + 1]["start"]) if i + 1 < len(words) else float(item["end"])
        end = max(start + 0.08, next_start)
        previous = ass_escape(words[i - 1]["word"]) if i > 0 else ""
        current = ass_escape(item["word"])
        following = ass_escape(words[i + 1]["word"]) if i + 1 < len(words) else ""
        # Three fixed rows: previous above, active in the middle, next below.
        text = (f"{{\\an5\\pos(448,270)}}{previous}"
                f"\\N{{\\rActive\\an5\\pos(448,365)}}{current}"
                f"\\N{{\\rNormal\\an5\\pos(448,460)}}{following}")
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
    # Use the still image as a full-frame background; ASS handles timed three-row
    # word-by-word scrolling/highlighting. Audio determines final video duration.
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
