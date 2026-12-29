from __future__ import annotations

import argparse
import re
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse, urlunparse, parse_qsl, urlencode
from zoneinfo import ZoneInfo

from main import download_audio, download_html, extract_word_and_audio
from video import whisper_transcribe

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
DEFAULT_WOD_URL = "https://www.merriam-webster.com/word-of-the-day"


def date_from_url(url: str) -> str:
    """Return YYYY-MM-DD from a dated WOD URL, else today's date."""
    match = re.search(r"-(\d{4})-(\d{2})-(\d{2})$", urlparse(url).path.rstrip("/"), re.I)
    if not match:
        return datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    year, month, day = map(int, match.groups())
    return date(year, month, day).isoformat()


def validate_wod_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in {"www.merriam-webster.com", "merriam-webster.com"}:
        raise ValueError("--wod-url must be an HTTPS Merriam-Webster Word of the Day URL")
    if "/word-of-the-day" not in parsed.path:
        raise ValueError("--wod-url must point to a Merriam-Webster Word of the Day page")
    return url


def run(model: str = "small", refresh_vocab: bool = False, wod_url: str = DEFAULT_WOD_URL) -> Path:
    wod_url = validate_wod_url(wod_url)
    wod_date = date_from_url(wod_url)

    print("\n========== WOD VIDEO PIPELINE ==========")
    print(f"WOD URL: {wod_url}")
    print("Output filename will use the extracted headword and WOD date.")
    print("\n[1/5] Download Merriam-Webster Word of the Day page")
    # The undated landing page can be served stale by an intermediary cache.
    # Add a Shanghai-date cache key so each daily run fetches a fresh representation.
    if not re.search(r"-\d{4}-\d{2}-\d{2}$", urlparse(wod_url).path.rstrip("/"), re.I):
        parts = urlparse(wod_url)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        query["_wod_refresh"] = datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y%m%d")
        wod_url = urlunparse(parts._replace(query=urlencode(query)))
    html_path = Path(download_html(wod_url))

    print("\n[2/5] Extract headword and pronunciation audio URL")
    metadata = extract_word_and_audio(html_path, page_url=wod_url)
    # Verify the visible publication date before downloading/transcribing anything.
    html = html_path.read_text(encoding="utf-8")
    page_date = re.search(
        r'aria-label="Word of the Day"[^>]*>.*?<h1[^>]*>Word of the Day:</h1>\s*<span[^>]*>([A-Z][a-z]+ \d{1,2}, \d{4})</span>',
        html, re.S,
    )
    if not page_date:
        raise RuntimeError("Could not verify the publication date displayed on the Merriam-Webster WOD page.")
    actual_date = datetime.strptime(page_date.group(1), "%B %d, %Y").date().isoformat()
    if actual_date != wod_date:
        raise RuntimeError(f"Stale Merriam-Webster page: expected {wod_date}, received {actual_date} ({metadata['word']}). Refusing to generate/publish.")
    if not metadata.get("word"):
        raise RuntimeError("Could not extract the Word of the Day headword.")
    # Use a filesystem-safe form of the actual headword in the output filename.
    word_slug = re.sub(r"[^a-z0-9]+", "_", metadata["word"].lower()).strip("_")
    if not word_slug:
        raise RuntimeError(f"Could not create a safe filename from headword: {metadata['word']!r}")
    output = DATA / f"{word_slug}_{wod_date.replace('-', '_')}.mp4"
    print(f"Output:  {output}")

    print("\n[3/5] Download pronunciation audio")
    audio_path = download_audio(metadata["audio_url"])
    if not audio_path.exists() or audio_path.stat().st_size == 0:
        raise RuntimeError(f"Audio download failed or produced an empty file: {audio_path}")

    print("\n[4/5] Transcribe audio; AI vocabulary selection and AI Chinese meanings will run before poster generation")
    result = whisper_transcribe(audio_path, model)
    if not result.get("words"):
        raise RuntimeError("Whisper returned no word-level timestamps; refusing to render an empty video.")

    print("\n[5/5] Render the three-stage learning video")
    command = [sys.executable, str(ROOT / "build_three_stage.py")]
    if refresh_vocab:
        command.append("--refresh-vocab")
    subprocess.run(command, check=True, cwd=ROOT)

    # Preserve 896x1200 resolution; reduce file size through encoding only.
    subprocess.run([
        "ffmpeg", "-y", "-i", str(DATA / "wod_video.mp4"),
        "-map", "0:v:0", "-map", "0:a:0",
        "-c:v", "libx264", "-preset", "slow", "-crf", "25",
        "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.1",
        "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
        str(output),
    ], check=True)

    print("\n========== PIPELINE COMPLETE ==========")
    print(f"Word:   {metadata['word']}")
    print(f"Date:   {wod_date}")
    print(f"Audio:  {audio_path}")
    print(f"Video:  {output} ({output.stat().st_size:,} bytes)")
    print(f"Words:  {len(result['words'])}")
    return output


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate a three-stage Merriam-Webster Word of the Day learning video."
    )
    parser.add_argument("--wod-url", default=DEFAULT_WOD_URL,
                        help="Merriam-Webster WOTD page URL; output is named <word>_YYYY_MM_DD.mp4")
    parser.add_argument("--model", default="small", choices=["tiny", "base", "small", "medium", "large"])
    parser.add_argument("--refresh-vocab", action="store_true", help="Force Groq to select a fresh set of 10 words")
    args = parser.parse_args()
    run(args.model, refresh_vocab=args.refresh_vocab, wod_url=args.wod_url)


if __name__ == "__main__":
    main()
