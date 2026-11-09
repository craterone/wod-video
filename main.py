from __future__ import annotations

import json
import sys
from pathlib import Path

from bs4 import BeautifulSoup
from curl_cffi import requests

DEFAULT_URL = "https://www.merriam-webster.com/word-of-the-day"
ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
HTML_FILE = DATA / "word_of_the_day.html"
AUDIO_FILE = DATA / "audio.mp3"
WORDS_FILE = DATA / "words.json"
SRT_FILE = DATA / "captions.srt"
VTT_FILE = DATA / "captions.vtt"

HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
}

def download_html(url: str = DEFAULT_URL, output_path: Path = HTML_FILE) -> str:
    """Use curl_cffi Chrome impersonation and HTTP/1.1 to save the WOD page."""
    DATA.mkdir(parents=True, exist_ok=True)
    print(f"[1/4] Downloading page: {url}")
    with requests.Session(impersonate="chrome146", default_headers=False) as session:
        response = session.get(url, headers=HEADERS, http_version="v1", timeout=45)
        print(f"HTTP {response.status_code}; HTTP version={response.http_version}")
        response.raise_for_status()
        output_path.write_text(response.text, encoding="utf-8")
    print(f"Saved HTML: {output_path}")
    return str(output_path)

def extract_word_and_audio(html_path: Path = HTML_FILE) -> dict:
    """Extract today's headword and pronunciation audio URL from the downloaded HTML."""
    soup = BeautifulSoup(html_path.read_text(encoding="utf-8"), "lxml")
    title = soup.select_one("meta[property=\"og:title\"]")
    word = title.get("content", "").split(":", 1)[-1].split("|", 1)[0].strip() if title else ""
    if not word:
        heading = soup.select_one("h2")
        word = heading.get_text(" ", strip=True) if heading else ""

    # Resolve the actual podcast media URL through the Art19 episode API.
    player = soup.select_one("[data-episode-id]")
    episode_id = player.get("data-episode-id", "").strip() if player else ""
    api_base_url = player.get("data-api-url", "").strip().rstrip("/") if player else ""
    if not episode_id:
        raise RuntimeError("Could not locate data-episode-id in the downloaded HTML.")
    if not api_base_url.startswith(("https://", "http://")):
        raise RuntimeError("Could not locate a valid data-api-url in the downloaded HTML.")

    api_url = f"{api_base_url}/episodes/{episode_id}?content_only=true"
    print(f"Resolving Art19 episode: {episode_id}")
    with requests.Session(impersonate="chrome", default_headers=False) as session:
        response = session.get(
            api_url,
            headers={
                "Accept": "application/json",
                "Referer": DEFAULT_URL,
                "Origin": "https://www.merriam-webster.com",
            },
            timeout=45,
        )
        response.raise_for_status()
        try:
            episode = response.json()
        except ValueError as exc:
            raise RuntimeError(f"Art19 returned invalid JSON for episode {episode_id}.") from exc

    audio_url = (
        episode.get("content", {})
        .get("media", {})
        .get("mp3", {})
        .get("url")
    )
    if not isinstance(audio_url, str) or not audio_url.startswith(("https://", "http://")):
        raise RuntimeError(
            f"Art19 response does not contain content.media.mp3.url for episode {episode_id}."
        )

    # Fallback headword extraction from common MW page selectors.
    if not word:
        node = soup.select_one(".word-header-txt, .word-and-pronunciation h1, .word-header h1")
        word = node.get_text(" ", strip=True) if node else ""

    result = {
        "word": word,
        "audio_url": audio_url,
        "episode_id": episode_id,
        "episode_api_url": api_url,
        "page_url": DEFAULT_URL,
    }
    (DATA / "metadata.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Headword: {word or '(not found)'}")
    print(f"Audio URL: {audio_url}")
    return result

def download_audio(url: str, output_path: Path = AUDIO_FILE) -> Path:
    print(f"[2/4] Downloading audio: {url}")
    with requests.Session(impersonate="chrome") as session:
        response = session.get(url, timeout=60)
        response.raise_for_status()
        output_path.write_bytes(response.content)
    print(f"Saved audio: {output_path} ({output_path.stat().st_size:,} bytes)")
    return output_path

def transcribe_word_level(audio_path: Path, model_name: str = "base", headword: str = "") -> dict:
    """Run OpenAI Whisper and use its word-level timestamps."""
    import whisper

    print(f"[3/4] Loading Whisper model: {model_name}")
    model = whisper.load_model(model_name, device="cpu")
    print("[4/4] Transcribing audio with word timestamps...")
    result = model.transcribe(
        str(audio_path),
        language="en",
        word_timestamps=True,
        fp16=False,
        verbose=False,
        temperature=0,
        initial_prompt=f"The word is {headword}." if headword else None,
    )
    words = []
    for segment in result.get("segments", []):
        for item in segment.get("words", []):
            words.append({
                "start": round(float(item["start"]), 3),
                "end": round(max(float(item["end"]), float(item["start"]) + 0.08), 3),
                "word": item["word"].strip(),
                "probability": round(float(item.get("probability", 0.0)), 4),
            })
    payload = {"text": result.get("text", "").strip(), "words": words}
    WORDS_FILE.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    write_subtitles(words)
    return payload

def timestamp(seconds: float, vtt: bool = False) -> str:
    ms = round(seconds * 1000)
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    sep = "." if vtt else ","
    return f"{h:02}:{m:02}:{s:02}{sep}{ms:03}"

def write_subtitles(words: list[dict]) -> None:
    srt, vtt = [], ["WEBVTT", ""]
    for i, item in enumerate(words, 1):
        start, end, word = item["start"], item["end"], item["word"]
        srt.append(f"{i}\n{timestamp(start)} --> {timestamp(end)}\n{word}\n")
        vtt.append(f"{timestamp(start, True)} --> {timestamp(end, True)}\n{word}\n")
    SRT_FILE.write_text("\n".join(srt), encoding="utf-8")
    VTT_FILE.write_text("\n".join(vtt), encoding="utf-8")
    print(f"Saved {len(words)} word captions: {SRT_FILE}, {VTT_FILE}")

def main():
    model = sys.argv[1] if len(sys.argv) > 1 else "base"
    download_html()
    metadata = extract_word_and_audio()
    audio = download_audio(metadata["audio_url"])
    result = transcribe_word_level(audio, model, metadata.get("word", ""))
    print("\n=== TRANSCRIPT ===")
    print(result["text"])
    print("\n=== WORD-LEVEL CAPTIONS ===")
    for w in result["words"]:
        print(f'{w["start"]:7.3f} --> {w["end"]:7.3f}  {w["word"]}')
    print(f"\nOutputs: {DATA}")

if __name__ == "__main__":
    main()
