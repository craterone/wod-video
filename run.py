from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from main import download_audio, download_html, extract_word_and_audio
from video import whisper_transcribe, make_video

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"


def run(model: str = "medium", refresh_vocab: bool = False) -> Path:
    print("\n========== WOD VIDEO PIPELINE ==========")
    print("[1/4] Crawl Merriam-Webster Word of the Day")
    html_path = Path(download_html())

    print("\n[2/4] Extract today's word and resolve audio URL")
    metadata = extract_word_and_audio(html_path)
    if not metadata.get("word"):
        raise RuntimeError("Could not extract today's Word of the Day headword.")

    print("\n[3/4] Download pronunciation audio")
    audio_path = download_audio(metadata["audio_url"])
    if not audio_path.exists() or audio_path.stat().st_size == 0:
        raise RuntimeError(f"Audio download failed or produced an empty file: {audio_path}")

    print("\n[4/4] Transcribe with OpenAI Whisper and render video")
    result = whisper_transcribe(audio_path, model)
    if not result.get("words"):
        raise RuntimeError("Whisper returned no word-level timestamps; refusing to render an empty video.")

    # Render the full three-stage learning video (first pass, 2.m4a cover interlude, replay).
    if refresh_vocab:
        subprocess.run([sys.executable, str(ROOT / "build_three_stage.py"), "--refresh-vocab"], check=True)
    else:
        subprocess.run([sys.executable, str(ROOT / "build_three_stage.py")], check=True)
    output = DATA / "wod_video.mp4"

    print("\n========== PIPELINE COMPLETE ==========")
    print(f"Word:   {metadata['word']}")
    print(f"Audio:  {audio_path}")
    print(f"Video:  {output} ({output.stat().st_size:,} bytes)")
    print(f"Words:  {len(result['words'])}")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Crawl Merriam-Webster WOTD, download audio, transcribe with Whisper, and generate a video."
    )
    parser.add_argument("--model", default="medium", choices=["tiny", "base", "small", "medium", "large"])
    parser.add_argument("--refresh-vocab", action="store_true", help="Force Gemini to select a fresh set of 10 words")
    args = parser.parse_args()
    run(args.model, refresh_vocab=args.refresh_vocab)


if __name__ == "__main__":
    main()
