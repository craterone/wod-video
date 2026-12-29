"""Merriam-Webster WOD 素材获取与本地素材源解耦模块。

将 WOD 网页抓取、日期新鲜度校验、Art19 音频地址解析及下载封装在独立的
`WodSource` 接口之后；后续可将网页抓取拆出为外部服务，仅通过 `LocalWodSource`
或自定义 `WodSource` 注入元数据与音频。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Protocol
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
DEFAULT_WOD_URL = "https://www.merriam-webster.com/word-of-the-day"
HTML_FILE = DATA / "word_of_the_day.html"
AUDIO_FILE = DATA / "audio.mp3"
METADATA_FILE = DATA / "metadata.json"
SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")

HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"
    ),
}


@dataclass(slots=True)
class WodEpisode:
    """单期 Word of the Day 的标准化素材元数据。"""

    word: str
    date: str
    audio_path: Path
    audio_url: str = ""
    page_url: str = ""
    source_url: str = ""
    episode_id: str = ""
    episode_api_url: str = ""
    html_path: Path | None = None
    definition: str = ""

    @property
    def word_slug(self) -> str:
        """返回适合文件名的单词安全标识。"""
        return safe_word_slug(self.word)

    @property
    def output_filename(self) -> str:
        """返回约定格式的输出视频文件名：<word>_YYYY_MM_DD.mp4。"""
        return f"{self.word_slug}_{self.date.replace('-', '_')}.mp4"

    def to_metadata(self) -> dict:
        """序列化为兼容旧版字段的 metadata.json 字典。"""
        data = {
            "word": self.word,
            "date": self.date,
            "audio_url": self.audio_url,
            "episode_id": self.episode_id,
            "episode_api_url": self.episode_api_url,
            "page_url": self.page_url,
            "source_url": self.source_url or build_source_url(self.word, self.date),
        }
        if self.definition:
            data["definition"] = self.definition
        return data


class WodSource(Protocol):
    """WOD 素材来源抽象协议，用于解耦网页抓取与后续视频渲染流程。"""

    def fetch(self) -> WodEpisode:
        """准备并返回当期 WOD 的音频与元数据。"""
        ...


def safe_word_slug(word: str) -> str:
    """将单词规范化为可用于文件名的纯小写下划线标识。"""
    slug = re.sub(r"[^a-z0-9]+", "_", str(word).lower()).strip("_")
    if not slug:
        raise RuntimeError(f"Could not create a safe filename from headword: {word!r}")
    return slug


def build_source_url(word: str, wod_date: str) -> str:
    """构造 Merriam-Webster 对应日期词条的规范来源链接。"""
    slug = re.sub(r"\s+", "-", word.strip().lower())
    return f"https://www.merriam-webster.com/word-of-the-day/{slug}-{wod_date}"


def date_from_url(url: str) -> str:
    """从带日期的 WOD URL 解析 YYYY-MM-DD，否则取上海时区当天日期。"""
    match = re.search(r"-(\d{4})-(\d{2})-(\d{2})$", urlparse(url).path.rstrip("/"), re.I)
    if not match:
        return datetime.now(SHANGHAI_TZ).date().isoformat()
    year, month, day = map(int, match.groups())
    return date(year, month, day).isoformat()


def validate_wod_url(url: str) -> str:
    """校验传入的 WOD URL 为合法的 HTTPS Merriam-Webster 词条地址。"""
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in {
        "www.merriam-webster.com",
        "merriam-webster.com",
    }:
        raise ValueError("--wod-url must be an HTTPS Merriam-Webster Word of the Day URL")
    if "/word-of-the-day" not in parsed.path:
        raise ValueError("--wod-url must point to a Merriam-Webster Word of the Day page")
    return url


def add_cache_buster(url: str) -> str:
    """为不带日期的 WOD 首页追加上海日期查询参数 _wod_refresh，避免命中过期缓存。"""
    parsed = urlparse(url)
    if re.search(r"-\d{4}-\d{2}-\d{2}$", parsed.path.rstrip("/"), re.I):
        return url
    query = dict(parse_qsl(parsed.query, keep_blank_values=True))
    query["_wod_refresh"] = datetime.now(SHANGHAI_TZ).strftime("%Y%m%d")
    return urlunparse(parsed._replace(query=urlencode(query)))


def parse_page_date(html: str) -> str | None:
    """从页面展示的 Word of the Day 标题中解析 ISO 日期（YYYY-MM-DD）。"""
    match = re.search(
        r'aria-label="Word of the Day"[^>]*>.*?<h1[^>]*>Word of the Day:</h1>'
        r"\s*<span[^>]*>([A-Z][a-z]+ \d{1,2}, \d{4})</span>",
        html,
        re.S,
    )
    if not match:
        return None
    return datetime.strptime(match.group(1), "%B %d, %Y").date().isoformat()


def verify_page_date(html: str, expected_date: str, word: str = "") -> str:
    """强校验页面展示日期与目标日期一致，防止缓存过期导致误生成/误发布。"""
    actual_date = parse_page_date(html)
    if not actual_date:
        raise RuntimeError(
            "Could not verify the publication date displayed on the Merriam-Webster WOD page."
        )
    if actual_date != expected_date:
        raise RuntimeError(
            f"Stale Merriam-Webster page: expected {expected_date}, "
            f"received {actual_date} ({word}). Refusing to generate/publish."
        )
    return actual_date


def parse_article_slug_info(html: str) -> tuple[str | None, str | None]:
    """从页面 og:url 或 data-wotd-slug 中提取词条原单词与日期。"""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    og_url = soup.select_one('meta[property="og:url"]')
    slug_node = soup.select_one("[data-wotd-slug]")
    article_slug = (
        og_url.get("content", "").rstrip("/").rsplit("/", 1)[-1]
        if og_url and og_url.get("content")
        else (slug_node.get("data-wotd-slug", "") if slug_node else "")
    )
    match = re.match(r"(?P<slug>.+)-(?P<date>\d{4}-\d{2}-\d{2})$", article_slug)
    if not match:
        return None, None
    article_word = match.group("slug").replace("-", " ").strip() or None
    return article_word, match.group("date")


def save_episode_metadata(metadata: dict, path: Path = METADATA_FILE) -> Path:
    """将词条元数据写入 JSON 文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def load_episode_metadata(path: Path = METADATA_FILE) -> dict:
    """读取本地 metadata.json，若文件不存在返回空字典。"""
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def download_html(url: str = DEFAULT_WOD_URL, output_path: Path = HTML_FILE) -> str:
    """使用 curl_cffi 模拟 Chrome 浏览器并以 HTTP/1.1 下载 WOD 页面。"""
    from curl_cffi import requests

    output_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"[WOD] Downloading page: {url}")
    with requests.Session(impersonate="chrome146", default_headers=False) as session:
        response = session.get(url, headers=HEADERS, http_version="v1", timeout=45)
        print(f"[WOD] HTTP {response.status_code}; HTTP version={response.http_version}")
        response.raise_for_status()
        output_path.write_text(response.text, encoding="utf-8")
    print(f"[WOD] Saved HTML: {output_path}")
    return str(output_path)


def extract_word_and_audio(
    html_path: Path = HTML_FILE,
    page_url: str = DEFAULT_WOD_URL,
    metadata_path: Path = METADATA_FILE,
) -> dict:
    """从已下载的 WOD HTML 提取词头，并通过 Art19 接口解析播客 MP3 地址。"""
    from bs4 import BeautifulSoup
    from curl_cffi import requests

    html_text = html_path.read_text(encoding="utf-8")
    soup = BeautifulSoup(html_text, "lxml")

    title = soup.select_one('meta[property="og:title"]')
    word = title.get("content", "").split(":", 1)[-1].split("|", 1)[0].strip() if title else ""
    if not word:
        heading = soup.select_one("h2")
        word = heading.get_text(" ", strip=True) if heading else ""

    # 通过页面内嵌的 Art19 播放器属性解析真实音频地址
    player = soup.select_one("[data-episode-id]")
    episode_id = player.get("data-episode-id", "").strip() if player else ""
    api_base_url = player.get("data-api-url", "").strip().rstrip("/") if player else ""
    if not episode_id:
        raise RuntimeError("Could not locate data-episode-id in the downloaded HTML.")
    if not api_base_url.startswith(("https://", "http://")):
        raise RuntimeError("Could not locate a valid data-api-url in the downloaded HTML.")

    api_url = f"{api_base_url}/episodes/{episode_id}?content_only=true"
    print(f"[WOD] Resolving Art19 episode: {episode_id}")
    with requests.Session(impersonate="chrome", default_headers=False) as session:
        response = session.get(
            api_url,
            headers={
                "Accept": "application/json",
                "Referer": page_url,
                "Origin": "https://www.merriam-webster.com",
            },
            timeout=45,
        )
        response.raise_for_status()
        try:
            episode = response.json()
        except ValueError as exc:
            raise RuntimeError(f"Art19 returned invalid JSON for episode {episode_id}.") from exc

    audio_url = episode.get("content", {}).get("media", {}).get("mp3", {}).get("url")
    if not isinstance(audio_url, str) or not audio_url.startswith(("https://", "http://")):
        raise RuntimeError(
            f"Art19 response does not contain content.media.mp3.url for episode {episode_id}."
        )

    # 兜底尝试常见页面标题选择器
    if not word:
        node = soup.select_one(".word-header-txt, .word-and-pronunciation h1, .word-header h1")
        word = node.get_text(" ", strip=True) if node else ""

    article_word, article_date = parse_article_slug_info(html_text)
    page_date = parse_page_date(html_text) or article_date or date_from_url(page_url)
    canonical_word = article_word or word

    result = {
        "word": word,
        "date": page_date,
        "audio_url": audio_url,
        "episode_id": episode_id,
        "episode_api_url": api_url,
        "page_url": page_url,
        "source_url": build_source_url(canonical_word, article_date or page_date)
        if canonical_word
        else page_url,
    }
    save_episode_metadata(result, metadata_path)
    print(f"[WOD] Headword: {word or '(not found)'}")
    print(f"[WOD] Audio URL: {audio_url}")
    return result


def download_audio(url: str, output_path: Path = AUDIO_FILE) -> Path:
    """下载 WOD 播客 MP3 音频并校验文件非空。"""
    from curl_cffi import requests

    output_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"[WOD] Downloading audio: {url}")
    with requests.Session(impersonate="chrome") as session:
        response = session.get(url, timeout=60)
        response.raise_for_status()
        output_path.write_bytes(response.content)
    if not output_path.exists() or output_path.stat().st_size == 0:
        raise RuntimeError(f"Audio download failed or produced an empty file: {output_path}")
    print(f"[WOD] Saved audio: {output_path} ({output_path.stat().st_size:,} bytes)")
    return output_path


class MerriamWebsterSource:
    """默认 WOD 素材源：直接请求 Merriam-Webster 网页并下载 Art19 音频。"""

    def __init__(
        self,
        wod_url: str = DEFAULT_WOD_URL,
        data_dir: Path = DATA,
        *,
        verify_date: bool = True,
        bust_cache: bool = True,
    ) -> None:
        self.wod_url = validate_wod_url(wod_url)
        self.data_dir = Path(data_dir)
        self.verify_date = verify_date
        self.bust_cache = bust_cache

    def fetch(self) -> WodEpisode:
        expected_date = date_from_url(self.wod_url)
        request_url = add_cache_buster(self.wod_url) if self.bust_cache else self.wod_url
        html_path = self.data_dir / "word_of_the_day.html"
        metadata_path = self.data_dir / "metadata.json"
        audio_path = self.data_dir / "audio.mp3"

        download_html(request_url, output_path=html_path)
        metadata = extract_word_and_audio(
            html_path,
            page_url=request_url,
            metadata_path=metadata_path,
        )

        html_text = html_path.read_text(encoding="utf-8")
        if self.verify_date:
            actual_date = verify_page_date(html_text, expected_date, metadata.get("word", ""))
        else:
            actual_date = parse_page_date(html_text) or expected_date

        word = str(metadata.get("word", "")).strip()
        if not word:
            raise RuntimeError("Could not extract the Word of the Day headword.")
        safe_word_slug(word)

        download_audio(metadata["audio_url"], output_path=audio_path)

        episode = WodEpisode(
            word=word,
            date=actual_date,
            audio_path=audio_path,
            audio_url=str(metadata.get("audio_url", "")),
            page_url=request_url,
            source_url=str(metadata.get("source_url", "")) or build_source_url(word, actual_date),
            episode_id=str(metadata.get("episode_id", "")),
            episode_api_url=str(metadata.get("episode_api_url", "")),
            html_path=html_path,
        )
        save_episode_metadata(episode.to_metadata(), metadata_path)
        return episode


class LocalWodSource:
    """本地/外部预置素材源：跳过 WOD 网页请求，直接消费外部准备好的元数据与音频。"""

    def __init__(
        self,
        *,
        metadata_path: Path = METADATA_FILE,
        audio_path: Path = AUDIO_FILE,
        html_path: Path | None = HTML_FILE,
        word: str | None = None,
        wod_date: str | None = None,
        source_url: str | None = None,
        definition: str | None = None,
    ) -> None:
        self.metadata_path = Path(metadata_path)
        self.audio_path = Path(audio_path)
        self.html_path = Path(html_path) if html_path is not None else None
        self.word = word
        self.wod_date = wod_date
        self.source_url = source_url
        self.definition = definition

    def fetch(self) -> WodEpisode:
        if not self.audio_path.is_file() or self.audio_path.stat().st_size == 0:
            raise FileNotFoundError(f"Local WOD audio missing or empty: {self.audio_path}")

        metadata = load_episode_metadata(self.metadata_path)
        word = (self.word or str(metadata.get("word", ""))).strip()
        if not word:
            raise RuntimeError(
                f"Cannot determine WOD headword: pass --word or populate {self.metadata_path}."
            )
        safe_word_slug(word)

        resolved_date = (
            self.wod_date
            or str(metadata.get("date", "")).strip()
            or datetime.now(SHANGHAI_TZ).date().isoformat()
        )
        source_url = (
            self.source_url
            or str(metadata.get("source_url", "")).strip()
            or build_source_url(word, resolved_date)
        )
        definition = (
            self.definition
            if self.definition is not None
            else str(metadata.get("definition", "")).strip()
        )
        existing_html = self.html_path if (self.html_path and self.html_path.is_file()) else None

        episode = WodEpisode(
            word=word,
            date=resolved_date,
            audio_path=self.audio_path,
            audio_url=str(metadata.get("audio_url", "")),
            page_url=str(metadata.get("page_url", "")),
            source_url=source_url,
            episode_id=str(metadata.get("episode_id", "")),
            episode_api_url=str(metadata.get("episode_api_url", "")),
            html_path=existing_html,
            definition=definition,
        )
        save_episode_metadata(episode.to_metadata(), self.metadata_path)
        print(f"[WOD] Using local episode: word={episode.word}, date={episode.date}, audio={episode.audio_path}")
        return episode
