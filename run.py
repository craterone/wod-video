from __future__ import annotations

import argparse
from pathlib import Path

from main import download_audio, download_html, extract_word_and_audio
from video import whisper_transcribe, make_video

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"


def run(model: str = "medium") -> Path:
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

    output = DATA / "wod_video.mp4"
    make_video(result["words"], DATA / "input.png", audio_path, output)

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
    args = parser.parse_args()
    run(args.model)


if __name__ == "__main__":
    main()
