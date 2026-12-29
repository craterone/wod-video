# Agents.md

本文件面向在本仓库中协作的 AI 编码助手与开发者，说明项目架构、运行方式、外部依赖与修改约束。

## 项目概述

`wod-video` 用于自动准备 Merriam-Webster 每日一词（Word of the Day）音频与词级字幕，调用 Groq 模型挑选 10 个中高级学习词汇及中文释义，使用 FFmpeg 渲染四阶段学习视频（896×1200），并自动发布到企业微信群机器人和 Bilibili。

视频结构包含四个拼接片段（由 `build_three_stage.py` 编排）：
1. **Stage 1（难词挖空首遍听读）**：开场显示单词海报至首个词时间戳，随后滚动字幕并对 AI 选出的 10 个难词以首字母+连字符遮罩，同时混入 `data/1.m4a` 开场提示音。
2. **Stage 2（过场提示）**：在单词海报上播放 `data/2.m4a` 过场音频。
3. **Stage 3（释义高亮复听）**：裁剪到首尾词区间，恢复完整单词，对 10 个难词加下划线与高亮，并在朗读时于双槽位显示中文释义；底部进度条与 Stage 1 连续衔接。
4. **Stage 4（词汇复盘卡）**：在 `data/bg.png` 上展示 10 词双语总结卡片，时长 3 秒。

## 解耦设计与模块职责

项目采用扁平模块布局（Flat Layout），所有 Python 模块位于仓库根目录，按“素材获取 → 内容加工与视觉渲染 → 流程编排 → 发布保护”清晰分层：

| 文件 | 职责 |
|---|---|
| `pyproject.toml` | 项目元数据、依赖清单、`py-modules` 与 `wod-*` CLI 入口配置 |
| `wod_source.py` | **WOD 素材源抽象（`WodSource`）**：包含 `MerriamWebsterSource`（网页抓取、`_wod_refresh` 防缓存、日期强校验、Art19 音频解析与下载）与 `LocalWodSource`（跳过网页请求，直接消费外部准备好的 `metadata.json` 与音频） |
| `transcript.py` | **词级字幕源抽象（`TranscriptSource`）**：统一输出秒级 `words.json`，包含 `WhisperTranscriptSource`（本地 OpenAI Whisper 转录）与 `SubtitleJsonTranscriptSource`（支持本地路径或 HTTP(S) URL 下载，原生解析 `data/episode_7151_subtitle.json` 格式的毫秒级分句 token，也兼容 `words.json`） |
| `vocabulary.py` | 调用 Groq API（`openai/gpt-oss-120b`）挑选 10 个难词及中文释义，缓存至 `data/vocabulary_cache.json`，并提供词形归一化与索引/释义映射 |
| `subtitles.py` | 词级时间戳分句换行、ASS 滚动字幕、双槽位中文释义与底部连续进度条生成 |
| `cards.py` | 开场单词海报（调用 `/workspace/wod/word-day.py`）与结尾 10 词双语复盘卡片绘制 |
| `media.py` | FFmpeg / FFprobe 音视频封装（时长探测、音频裁切、各阶段渲染、无损拼接与最终压缩） |
| `build_three_stage.py` | 编排 Stage 0–4 渲染并无损拼接输出 `data/wod_video.mp4`（可作为函数调用，也可作为独立 CLI 运行） |
| `video.py` | 单阶段视频合成入口（`wod-render`）及历史公开函数兼容门面 |
| `main.py` | 独立抓取 CLI（`wod-fetch`），薄封装委托 `wod_source.py` |
| `run.py` | 四阶段生成流水线：准备 WOD 素材 → 获取词级字幕 → 三阶段视频编排 → 二次压缩输出 `data/<word>_YYYY_MM_DD.mp4`（支持 `--subtitle-json` 与 `--skip-fetch` 解耦注入） |
| `publish_state.py` | 基于文件锁和视频 SHA-256 的分渠道幂等发布保护（记录在 `.publish_state.json`） |
| `send_video.py` | 上传 MP4（≤20MB）并推送至企业微信群机器人 |
| `upload_bilibili.py` | 从 `data/word_card.png` 裁切 4:3 封面，优先从 `metadata.json`（缺失时回退 HTML）提取来源与简介并投稿 Bilibili 及加入合集 |
| `generate_and_send.py` | 完整执行“生成视频 + 发布企业微信 + 投稿 Bilibili”（两个发布目标互相独立，任一失败最终返回非零退出码） |
| `install.sh` | 创建 `.venv` 并通过 `pip install -e .` 安装 `pyproject.toml` 定义的依赖 |
| `cron_daily.sh` | 生产环境每日定时任务脚本（文件锁、加载 `.cron_env`、代理与 CA 配置、Groq 预检、执行发布） |

### 静态资源与产物目录

- `data/input.png`：字幕主背景图（Git 追踪）。
- `data/bg.png`：结尾 10 词总结卡背景图（Git 追踪）。
- `data/Hiragino Sans GB.otf`：结尾卡片中文字体（Git 追踪）。
- `1.m4a`、`2.m4a`：开场与过场提示音素材；运行时从 `data/1.m4a`、`data/2.m4a` 读取。
- `data/` 其余文件（如 `word_of_the_day.html`、`metadata.json`、`audio.mp3`、`words.json`、`captions*.ass`、`word_card.png`、中间片段与最终 MP4）均为运行产物，已被 `.gitignore` 忽略。

## 依赖管理与常用命令

依赖统一在 `pyproject.toml` 中维护，不再使用 `requirements.txt`。由于代码通过 `Path(__file__).resolve().parent` 定位 `data/` 目录，**安装时必须使用可编辑模式（`-e .`）**。

```bash
# 安装依赖与可编辑包（需 Python >= 3.10）
./install.sh
# 或手动安装
.venv/bin/python -m pip install -e .

# 仅执行抓取与音频下载
.venv/bin/python main.py          # 或 .venv/bin/wod-fetch

# 仅从已有音频（或外部字幕 JSON）渲染单阶段视频
.venv/bin/python video.py --model medium
.venv/bin/python video.py --subtitle-json data/episode_7151_subtitle.json

# 一键生成最终三阶段视频（默认抓网页 + Whisper）
.venv/bin/python run.py --model medium     # 或 .venv/bin/wod-run --model medium

# 解耦模式：跳过网页抓取，直接使用本地音频与外部字幕 JSON（支持本地路径或 URL）
.venv/bin/python run.py --skip-fetch --subtitle-json data/episode_7151_subtitle.json --word stoic --date 2026-12-29

# 一键生成并发布到企业微信与 Bilibili
.venv/bin/python generate_and_send.py --refresh-vocab   # 或 .venv/bin/wod-publish --refresh-vocab

# 单独发布（仅用于补发，受 SHA-256 幂等保护）
.venv/bin/python send_video.py data/<video>.mp4
.venv/bin/python upload_bilibili.py data/<video>.mp4

# 定时任务安全预检（不生成视频、不发布）
/bin/bash ./cron_daily.sh --preflight-only
```

## 运行环境与外部依赖约束

修改代码前需注意以下生产环境约定（宿主路径为 `/workspace/wod-video`）：

1. **FFmpeg / FFprobe**：系统需安装支持 `libass` 滤镜的 `ffmpeg`（可通过 `ffmpeg -filters | grep ass` 确认）及 `ffprobe`。
2. **外部兄弟目录 `/workspace/wod`**：
   - `cards.py` 的 `generate_word_poster()` 会动态加载 `/workspace/wod/word-day.py`、`get_content.py` 及 `/workspace/wod/input.png` 生成开场单词海报。
   - `upload_bilibili.py` 的 `get_description()` 在 `metadata.json` 缺少 `definition` 时会回退导入 `/workspace/wod/get_content.py` 解析词条释义（失败时降级为空简介）。
3. **字体路径**：
   - 字幕 ASS 使用 `Liberation Sans` 与 `Noto Sans CJK SC`。
   - `generate_vocabulary_end_card()` 优先使用 `/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf` 与仓库内 `data/Hiragino Sans GB.otf`。
4. **必需环境变量**（生产环境由 `.cron_env` 或宿主环境变量注入）：
   - `GROQ_API_KEY`：Groq API 鉴权，用于预检与 AI 选词。
   - `WECOM_WEBHOOK_URL`：企业微信群机器人完整 Webhook URL 或单独的 bot key。
   - `YT_CRATER_ONE`：Bilibili 上传代理接口（`https://yt.crater.one/api/bilibili/upload`）的 Bearer Token。
5. **网络与代理**：`cron_daily.sh` 显式配置了本地代理（`127.0.0.1:3128`、`socks5h://127.0.0.1:1080`）与系统 CA 证书路径 `/etc/ssl/certs/ca-certificates.crt`。

## 幂等保护与安全规范

- **防重复发布**：`send_video.py` 与 `upload_bilibili.py` 均通过 `publish_state.publish_once()` 对视频内容做 SHA-256 去重，并使用 `fcntl.flock` 防止并发重复发送。不要删除或破坏该保护机制。
- **敏感信息隔离**：严禁在代码、日志、README 或提交记录中写入任何真实密钥、Token 或 Webhook；`.cron_env`、`.publish_state.json`、`.publish_state.lock` 必须保持被 Git 忽略。
- **日期新鲜度校验**：`wod_source.py` 会通过查询参数 `_wod_refresh` 绕过中间缓存，并强校验页面展示日期与目标日期一致，防止抓取到昨日页面并误发布。请勿轻易移除此校验。

## 开发与修改指南

- **保持同步配置**：新增、重命名或删除顶层 `.py` 模块时，需同步更新 `pyproject.toml` 中的 `[tool.setuptools].py-modules` 以及 `[project.scripts]`；新增第三方依赖时必须更新 `pyproject.toml` 中的 `dependencies`。
- **禁止遗留备份文件**：不要在仓库内创建或提交 `*.before*`、`*.bak` 等手工快照文件，版本回溯统一使用 Git。
- **兼容生产脚本**：`cron_daily.sh` 直接调用 `.venv/bin/python -u generate_and_send.py --refresh-vocab`，`build_three_stage.py`、`video.py`、`main.py` 均保持命令行与函数向后兼容。
- **改动验证**：完成代码修改后，至少检查所有 Python 模块语法编译（`python3 -m py_compile *.py`）、`pyproject.toml` 解析以及未引用到已删除符号；涉及字幕或选词逻辑时应针对关键函数做本地验证。
