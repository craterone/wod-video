"""轻量级 .env 文件加载器（纯标准库实现，无第三方依赖）。"""
from __future__ import annotations

import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = ROOT / ".env"

_KEY_PATTERN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_DOUBLE_QUOTE_ESCAPES = {
    "n": "\n",
    "r": "\r",
    "t": "\t",
    '"': '"',
    "\\": "\\",
}
_TRUTHY_VALUES = {"1", "true", "yes", "on"}


def _parse_double_quoted(raw: str) -> str:
    """解析双引号包裹的值，支持常见转义字符。"""
    chars: list[str] = []
    idx = 1
    length = len(raw)
    while idx < length:
        ch = raw[idx]
        if ch == "\\" and idx + 1 < length:
            nxt = raw[idx + 1]
            if nxt in _DOUBLE_QUOTE_ESCAPES:
                chars.append(_DOUBLE_QUOTE_ESCAPES[nxt])
            else:
                chars.append("\\" + nxt)
            idx += 2
            continue
        if ch == '"':
            return "".join(chars)
        chars.append(ch)
        idx += 1
    return "".join(chars)


def _parse_single_quoted(raw: str) -> str:
    """解析单引号包裹的值（不做转义处理）。"""
    end = raw.find("'", 1)
    if end == -1:
        return raw[1:]
    return raw[1:end]


def _parse_unquoted(raw: str) -> str:
    """解析无引号值，仅在空白字符后遇到 # 时视为行尾注释。"""
    for idx, ch in enumerate(raw):
        if ch == "#" and idx > 0 and raw[idx - 1].isspace():
            return raw[:idx].rstrip()
    return raw.strip()


def parse_env_text(content: str) -> dict[str, str]:
    """解析 .env 文本内容并返回键值对字典。"""
    parsed: dict[str, str] = {}
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export ") or line.startswith("export\t"):
            line = line[6:].strip()
        if "=" not in line:
            continue

        key, raw_value = line.split("=", 1)
        key = key.strip()
        if not _KEY_PATTERN.match(key):
            continue

        value_part = raw_value.strip()
        if not value_part:
            value = ""
        elif value_part.startswith('"'):
            value = _parse_double_quoted(value_part)
        elif value_part.startswith("'"):
            value = _parse_single_quoted(value_part)
        else:
            value = _parse_unquoted(value_part)
        parsed[key] = value
    return parsed


def load_dotenv(
    env_path: str | Path | None = None,
    *,
    override: bool = False,
) -> dict[str, str]:
    """从 .env 文件加载环境变量到 os.environ。

    默认读取仓库根目录下的 `.env`，且不覆盖已存在的环境变量（override=False）。
    当文件不存在时静默返回空字典。
    """
    path = Path(env_path) if env_path is not None else DEFAULT_ENV_FILE
    if not path.is_file():
        return {}

    entries = parse_env_text(path.read_text(encoding="utf-8-sig"))
    loaded: dict[str, str] = {}
    for key, value in entries.items():
        if override or key not in os.environ:
            os.environ[key] = value
            loaded[key] = value
    return loaded


def env_flag(name: str, default: bool = False) -> bool:
    """读取布尔类型环境变量（1/true/yes/on 为 True，其余为 False）。"""
    raw = os.environ.get(name)
    if raw is None:
        return default
    cleaned = raw.strip().lower()
    if not cleaned:
        return default
    return cleaned in _TRUTHY_VALUES
