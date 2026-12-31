"""WOD 素材获取模块（基于 Twig 最新期次 API 与本地离线源）。

通过 `TwigApiSource` 从 Twig 接口拉取最新一期的 Word of the Day 元数据、
音频文件、词级字幕直链与 RSS XML 简介，并保留 `LocalWodSource` 用于离线调试。
"""
from __future__ import annotations

import json
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Protocol
from urllib.parse import urlparse, urlunparse
from zoneinfo import ZoneInfo

import requests

from env_loader import load_dotenv
from publish_state import get_generated_episode, make_episode_key

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
AUDIO_FILE = DATA / "audio.mp3"
METADATA_FILE = DATA / "metadata.json"
EPISODE_XML_FILE = DATA / "episode.xml"
SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")

DEFAULT_TWIG_API_URL = "https://twig-server-dev.inky.video/v1/sources/8/episodes/latest"
TWIG_API_URL_ENV = "TWIG_API_URL"
TWIG_API_KEY_ENV = "TWIG_API_KEY"


class WodDataMissingError(RuntimeError):
    """Twig 接口返回数据缺失、下载失败或关键素材为空时抛出。"""


class DuplicateEpisodeError(RuntimeError):
    """当前拉取的期次已生成过视频，拒绝重复生成时抛出。"""


@dataclass(slots=True)
class WodEpisode:
    """单期 Word of the Day 的标准化素材元数据。"""

    word: str
    date: str
    audio_path: Path
    audio_url: str = ""
    subtitle_url: str = ""
    source_url: str = ""
    episode_id: str = ""
    external_id: str = ""
    published_at: str = ""
    xml_path: Path | None = None
    definition: str = ""

    @property
    def word_slug(self) -> str:
        """返回适合文件名的单词安全标识。"""
        return safe_word_slug(self.word)

    @property
    def episode_key(self) -> str:
        """返回用于去重记录的唯一期次键。"""
        return make_episode_key(
            episode_id=self.episode_id,
            external_id=self.external_id,
            word=self.word,
            wod_date=self.date,
        )

    @property
    def output_filename(self) -> str:
        """返回约定格式的输出视频文件名：<word>_YYYY_MM_DD.mp4。"""
        return f"{self.word_slug}_{self.date.replace('-', '_')}.mp4"

    def to_metadata(self) -> dict:
        """序列化为兼容下游模块的 metadata.json 字典。"""
        data = {
            "word": self.word,
            "date": self.date,
            "episode_id": self.episode_id,
            "external_id": self.external_id,
            "published_at": self.published_at,
            "audio_url": strip_url_query(self.audio_url),
            "subtitle_url": strip_url_query(self.subtitle_url),
            "source_url": self.source_url or build_source_url(self.word, self.date),
        }
        if self.definition:
            data["definition"] = self.definition
        return data


class WodSource(Protocol):
    """WOD 素材来源抽象协议。"""

    def fetch(self) -> WodEpisode:
        """准备并返回当期 WOD 的音频、字幕地址与元数据。"""
        ...


def safe_word_slug(word: str) -> str:
    """将单词规范化为可用于文件名的纯小写下划线标识。"""
    slug = re.sub(r"[^a-z0-9]+", "_", str(word).lower()).strip("_")
    if not slug:
        raise WodDataMissingError(f"Could not create a safe filename from headword: {word!r}")
    return slug


def build_source_url(word: str, wod_date: str) -> str:
    """构造 Merriam-Webster 对应日期词条的规范来源链接。"""
    slug = re.sub(r"\s+", "-", word.strip().lower())
    return f"https://www.merriam-webster.com/word-of-the-day/{slug}-{wod_date}"


def strip_url_query(url: str) -> str:
    """去除 URL 中的签名/查询参数，避免在日志或元数据中保留临时签名。"""
    text = str(url or "").strip()
    if not text:
        return ""
    parsed = urlparse(text)
    if not parsed.scheme or not parsed.netloc:
        return text
    return urlunparse(parsed._replace(query="", fragment=""))


def _is_http_url(value: object) -> bool:
    return isinstance(value, str) and value.strip().startswith(("https://", "http://"))


def date_from_url(url: str) -> str | None:
    """从带日期后缀的 WOD URL 中提取 YYYY-MM-DD，提取失败返回 None。"""
    if not url:
        return None
    match = re.search(r"-(\d{4})-(\d{2})-(\d{2})$", urlparse(url).path.rstrip("/"), re.I)
    if not match:
        return None
    year, month, day = map(int, match.groups())
    return date(year, month, day).isoformat()


def _parse_iso_date(value: str) -> str | None:
    """从 ISO-8601 时间戳（如 2026-12-29T05:00:01Z）中解析 YYYY-MM-DD。"""
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text).date().isoformat()
    except ValueError:
        return None


def _parse_rss_pub_date(value: str) -> str | None:
    """从 RSS pubDate（如 Tue, 29 Dec 2026 00:00:01 -0500）中解析日期。"""
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return parsedate_to_datetime(text).date().isoformat()
    except (TypeError, ValueError):
        return None


def _clean_html_description(html_fragment: str) -> str:
    """将 RSS <description> 中的 HTML 清洗为适合 B 站简介的整洁纯文本。"""
    from bs4 import BeautifulSoup

    raw = str(html_fragment or "").strip()
    if not raw:
        return ""

    soup = BeautifulSoup(raw, "html.parser")
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for block in soup.find_all(["p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"]):
        block.append("\n")

    text = soup.get_text()
    text = text.replace("\xa0", " ").replace("\r\n", "\n").replace("\r", "\n")

    lines: list[str] = []
    for raw_line in text.split("\n"):
        cleaned = re.sub(r"[ \t]+", " ", raw_line).strip()
        if not cleaned:
            continue
        # 去除纯导航链接文案
        if cleaned.lower() in {"see the entry >", "see the entry"}:
            continue
        lines.append(cleaned)
    return "\n".join(lines).strip()


def parse_rss_item_xml(xml_text: str) -> dict[str, str]:
    """解析 Twig 接口返回的 RSS <item> XML，提取 link、pub_date 与清洗后的 description。"""
    text = str(xml_text or "").strip()
    if not text:
        return {"link": "", "pub_date": "", "description": ""}

    # <item> 片段包含 itunes:/merriam: 等前缀但通常未内联 xmlns 声明，补齐命名空间以通过 XML 解析
    prefixes = sorted(set(re.findall(r"</?([A-Za-z_][\w.-]*):[A-Za-z_]", text)))
    xmlns_attrs = " ".join(f'xmlns:{prefix}="urn:{prefix}"' for prefix in prefixes)
    wrapped = f"<rss {xmlns_attrs}>{text}</rss>"

    try:
        root = ET.fromstring(wrapped)
    except ET.ParseError as exc:
        print(f"[WOD] Warning: failed to parse episode XML ({exc}); falling back to empty XML fields.")
        return {"link": "", "pub_date": "", "description": ""}

    item = root.find("item")
    if item is None:
        item = root

    def _child_text(tag: str) -> str:
        node = item.find(tag)
        return (node.text or "").strip() if node is not None and node.text else ""

    link = _child_text("link")
    pub_date = _child_text("pubDate")
    description_html = _child_text("description")
    description = _clean_html_description(description_html)
    return {
        "link": link,
        "pub_date": pub_date,
        "description": description,
    }


def save_episode_metadata(metadata: dict, path: Path = METADATA_FILE) -> Path:
    """将词条元数据写入 JSON 文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def load_episode_metadata(path: Path = METADATA_FILE) -> dict:
    """读取本地 metadata.json，若文件不存在返回空字典。"""
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def download_audio(url: str, output_path: Path = AUDIO_FILE, *, timeout: int = 120) -> Path:
    """下载 WOD 播客音频并校验文件非空。"""
    if not _is_http_url(url):
        raise WodDataMissingError(f"Invalid audio download URL: {strip_url_query(url)!r}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"[WOD] Downloading audio: {strip_url_query(url)}")
    try:
        with requests.get(url, stream=True, timeout=timeout) as response:
            response.raise_for_status()
            with output_path.open("wb") as target:
                for chunk in response.iter_content(chunk_size=1024 * 256):
                    if chunk:
                        target.write(chunk)
    except requests.RequestException as exc:
        raise WodDataMissingError(
            f"Failed to download audio from {strip_url_query(url)}: {type(exc).__name__}: {exc}"
        ) from exc

    if not output_path.exists() or output_path.stat().st_size == 0:
        raise WodDataMissingError(f"Audio download produced an empty file: {output_path}")
    print(f"[WOD] Saved audio: {output_path} ({output_path.stat().st_size:,} bytes)")
    return output_path


def resolve_twig_api_url(api_url: str | None = None) -> str:
    """解析 Twig 接口地址（优先显式参数，其次环境变量 TWIG_API_URL，最后默认值）。"""
    resolved = (api_url or os.environ.get(TWIG_API_URL_ENV, "") or DEFAULT_TWIG_API_URL).strip()
    if not _is_http_url(resolved):
        raise WodDataMissingError(f"Invalid Twig API URL: {resolved!r}")
    return resolved


def resolve_twig_api_key(api_key: str | None = None) -> str:
    """解析 Twig API Bearer Token（优先显式参数，其次环境变量 TWIG_API_KEY）。"""
    resolved = (api_key or os.environ.get(TWIG_API_KEY_ENV, "")).strip()
    if not resolved:
        raise WodDataMissingError(f"Missing required environment variable: {TWIG_API_KEY_ENV}")
    return resolved


class TwigApiSource:
    """Twig 最新 WOD 接口素材源：拉取元数据、校验缺失与重复、下载音频并保存 XML/元数据。"""

    def __init__(
        self,
        *,
        api_url: str | None = None,
        api_key: str | None = None,
        data_dir: Path = DATA,
        check_duplicate: bool = True,
        timeout: int = 30,
    ) -> None:
        self.api_url = resolve_twig_api_url(api_url)
        self.api_key = api_key
        self.data_dir = Path(data_dir)
        self.check_duplicate = check_duplicate
        self.timeout = timeout

    def fetch(self) -> WodEpisode:
        token = resolve_twig_api_key(self.api_key)
        print(f"[Twig] Fetching latest episode: {strip_url_query(self.api_url)}")
        try:
            response = requests.get(
                self.api_url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                },
                timeout=self.timeout,
            )
            response.raise_for_status()
            payload = response.json()
        except requests.RequestException as exc:
            raise WodDataMissingError(
                f"Twig API request failed ({strip_url_query(self.api_url)}): "
                f"{type(exc).__name__}: {exc}"
            ) from exc
        except ValueError as exc:
            raise WodDataMissingError("Twig API returned invalid JSON.") from exc

        if not isinstance(payload, dict):
            raise WodDataMissingError("Twig API response root is not a JSON object.")

        episode_info = payload.get("episode")
        if not isinstance(episode_info, dict):
            raise WodDataMissingError("Twig API response missing 'episode' object.")

        word = str(episode_info.get("title") or "").strip()
        if not word:
            raise WodDataMissingError("Twig API response missing 'episode.title' (headword).")
        safe_word_slug(word)

        episode_id = str(episode_info.get("id") or "").strip()
        external_id = str(episode_info.get("externalId") or "").strip()
        published_at = str(episode_info.get("publishedAt") or "").strip()

        xml_text = str(payload.get("xml") or "").strip()
        xml_info = parse_rss_item_xml(xml_text)

        source_url = xml_info["link"]
        wod_date = (
            date_from_url(source_url)
            or _parse_rss_pub_date(xml_info["pub_date"])
            or _parse_iso_date(published_at)
        )
        if not wod_date:
            raise WodDataMissingError(
                f"Could not determine publication date for episode {episode_id or word!r}."
            )
        if not source_url:
            source_url = build_source_url(word, wod_date)

        # 强校验音频与字幕链接是否存在（缺失即报错并通知）
        audio_info = payload.get("audio")
        audio_url = str(audio_info.get("url") or "").strip() if isinstance(audio_info, dict) else ""
        if not _is_http_url(audio_url):
            raise WodDataMissingError(
                f"Episode {episode_id or word} ({wod_date}) missing audio.url in Twig API response."
            )

        subtitle_info = payload.get("subtitle")
        subtitle_url = (
            str(subtitle_info.get("url") or "").strip() if isinstance(subtitle_info, dict) else ""
        )
        if not _is_http_url(subtitle_url):
            raise WodDataMissingError(
                f"Episode {episode_id or word} ({wod_date}) missing subtitle.url in Twig API response."
            )

        episode_key = make_episode_key(
            episode_id=episode_id,
            external_id=external_id,
            word=word,
            wod_date=wod_date,
        )
        if self.check_duplicate:
            previous = get_generated_episode(episode_key)
            if previous is not None:
                prev_time = previous.get("generated_at", "unknown time")
                prev_video = previous.get("video", "")
                raise DuplicateEpisodeError(
                    f"Duplicate WOD episode: {word} ({wod_date}, {episode_key}) "
                    f"was already generated at {prev_time} ({prev_video}). "
                    "Pass --force (or --allow-duplicate) to regenerate."
                )

        audio_path = self.data_dir / "audio.mp3"
        metadata_path = self.data_dir / "metadata.json"
        xml_path = self.data_dir / "episode.xml"

        download_audio(audio_url, output_path=audio_path)

        saved_xml_path: Path | None = None
        if xml_text:
            xml_path.parent.mkdir(parents=True, exist_ok=True)
            xml_path.write_text(xml_text, encoding="utf-8")
            saved_xml_path = xml_path

        episode = WodEpisode(
            word=word,
            date=wod_date,
            audio_path=audio_path,
            audio_url=audio_url,
            subtitle_url=subtitle_url,
            source_url=source_url,
            episode_id=episode_id,
            external_id=external_id,
            published_at=published_at,
            xml_path=saved_xml_path,
            definition=xml_info["description"],
        )
        save_episode_metadata(episode.to_metadata(), metadata_path)
        print(
            f"[Twig] Ready episode: id={episode.episode_id or '-'}, "
            f"word={episode.word}, date={episode.date}"
        )
        return episode


class LocalWodSource:
    """本地/离线素材源：直接消费本地已有音频与元数据，便于离线开发与调试。"""

    def __init__(
        self,
        *,
        metadata_path: Path = METADATA_FILE,
        audio_path: Path = AUDIO_FILE,
        word: str | None = None,
        wod_date: str | None = None,
        source_url: str | None = None,
        definition: str | None = None,
        subtitle_url: str | None = None,
    ) -> None:
        self.metadata_path = Path(metadata_path)
        self.audio_path = Path(audio_path)
        self.word = word
        self.wod_date = wod_date
        self.source_url = source_url
        self.definition = definition
        self.subtitle_url = subtitle_url

    def fetch(self) -> WodEpisode:
        if not self.audio_path.is_file() or self.audio_path.stat().st_size == 0:
            raise WodDataMissingError(f"Local WOD audio missing or empty: {self.audio_path}")

        metadata = load_episode_metadata(self.metadata_path)
        word = (self.word or str(metadata.get("word", ""))).strip()
        if not word:
            raise WodDataMissingError(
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
        resolved_subtitle_url = (
            self.subtitle_url
            if self.subtitle_url is not None
            else str(metadata.get("subtitle_url", "")).strip()
        )

        episode = WodEpisode(
            word=word,
            date=resolved_date,
            audio_path=self.audio_path,
            audio_url=str(metadata.get("audio_url", "")),
            subtitle_url=resolved_subtitle_url,
            source_url=source_url,
            episode_id=str(metadata.get("episode_id", "")),
            external_id=str(metadata.get("external_id", "")),
            published_at=str(metadata.get("published_at", "")),
            definition=definition,
        )
        save_episode_metadata(episode.to_metadata(), self.metadata_path)
        print(
            f"[WOD] Using local episode: word={episode.word}, "
            f"date={episode.date}, audio={episode.audio_path}"
        )
        return episode
