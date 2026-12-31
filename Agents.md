# Agents.md

本文件面向在本仓库中协作的 AI 编码助手与开发者，说明项目架构、运行方式、外部依赖与修改约束。

## 项目概述

`wod-video` 从 Twig 接口自动获取 Merriam-Webster 每日一词（Word of the Day）音频、词级字幕与 RSS XML 简介，调用 Groq 模型挑选 10 个中高级学习词汇及中文释义，使用 FFmpeg 渲染四阶段学习视频（896×1200），并自动发布到企业微信群机器人和 Bilibili。

视频结构包含四个拼接片段（由 `build_three_stage.py` 编排）：
1. **Stage 1（难词挖空首遍听读）**：开场显示单词海报至首个词时间戳，随后滚动字幕并对 AI 选出的 10 个难词以首字母+连字符遮罩，同时混入 `data/1.m4a` 开场提示音。
2. **Stage 2（过场提示）**：在单词海报上播放 `data/2.m4a` 过场音频。
3. **Stage 3（释义高亮复听）**：裁剪到首尾词区间，恢复完整单词，对 10 个难词加下划线与高亮，并在朗读时于双槽位显示中文释义；底部进度条与 Stage 1 连续衔接。
4. **Stage 4（词汇复盘卡）**：在 `data/bg.png` 上展示 10 词双语总结卡片，时长 3 秒。

## 解耦设计与模块职责

项目采用 `src/` 布局（通过 `pyproject.toml` 的 `package-dir = {"" = "src"}` 暴露顶层模块），所有 Python 源码统一位于 `src/` 目录，按“素材获取 → 内容加工与视觉渲染 → 流程编排 → 发布与防重告警”清晰分层：

| 文件 | 职责 |
|---|---|
| `pyproject.toml` | 项目元数据、依赖清单、`package-dir`、`py-modules` 与 `wod-*` CLI 入口配置 |
| `src/env_loader.py` | 纯标准库 `.env` 加载器（`load_dotenv` / `env_flag`），自动读取仓库根目录 `.env` 且不覆盖已有系统环境变量 |
| `src/wod_source.py` | **WOD 素材源抽象（`WodSource`）**：包含 `TwigApiSource`（调用 Twig 最新期次接口，校验词头/音频/字幕完整性与重复状态、解析 RSS `xml` 中的 `<link>` 与清洗后的 `<description>`、下载音频）与 `LocalWodSource`（本地离线调试源），并定义 `WodDataMissingError` 与 `DuplicateEpisodeError` |
| `src/transcript.py` | **词级字幕源抽象（`TranscriptSource`）**：统一输出秒级 `words.json`，提供 `SubtitleJsonTranscriptSource`（支持本地路径或 HTTP(S) URL 下载，原生解析 `data/episode_7151_subtitle.json` 格式的毫秒级分句 token，也兼容 `words.json`） |
| `src/vocabulary.py` | 单次调用 Groq API（`openai/gpt-oss-120b`）同时挑选 10 个难词及当期主词条封面中文释义，缓存至 `data/vocabulary_cache.json`，并提供词形归一化与索引/释义映射 |
| `src/subtitles.py` | 词级时间戳分句换行、ASS 滚动字幕、双槽位中文释义与底部连续进度条生成 |
| `src/cards.py` | 开场单词海报（调用仓库内 `src/word-day.py`）与结尾 10 词双语复盘卡片绘制 |
| `src/word-day.py` | 开场单词海报（封面）渲染器：复用选词阶段的 Groq 主词条释义（独立运行时回退调用 `vocabulary.explain_headword`），读取 `data/input.png` 与仓库内中文字体 |
| `src/media.py` | FFmpeg / FFprobe 音视频封装（时长探测、音频裁切、各阶段渲染、无损拼接与最终压缩） |
| `src/build_three_stage.py` | 编排 Stage 0–4 渲染并无损拼接输出 `data/wod_video.mp4`（可作为函数调用，也可作为独立 CLI 运行） |
| `src/video.py` | 单阶段视频合成入口（`wod-render`）及公共渲染门面 |
| `src/main.py` | 独立拉取 CLI（`wod-fetch`），通过 `TwigApiSource` 与 `SubtitleJsonTranscriptSource` 拉取最新音频、XML、元数据与词级字幕 |
| `src/run.py` | 四阶段生成流水线：拉取 Twig 最新期次并防重/防缺失校验 → 标准化词级字幕 → 三阶段视频编排 → 二次压缩输出 `data/<word>_YYYY_MM_DD.mp4` 并登记已生成期次；重复或缺失时报错并通过企业微信告警 |
| `src/publish_state.py` | 基于 `fcntl.flock` 文件锁维护 `.publish_state.json`，提供期次防重复生成记录（`generated`）、视频 SHA-256 分渠道幂等发布保护（`published`）与小红书打卡天数持久计数（`xhs_day_count`） |
| `src/xhs_copy.py` | 参考 `../wod` 模板生成「小红书标题 (Title)」与「小红书正文 (Content)」（含 1000 字符与企业微信字节上限三级降级、RSS 简介拆段与主词条中文释义读取） |
| `src/send_video.py` | 上传 MP4（≤20MB）并推送至企业微信群机器人，随后分两条纯文本发送小红书标题与正文；同时提供 `send_text()` / `notify_wecom_error()` 发送文本告警通知 |
| `src/upload_bilibili.py` | 从 `data/word_card.png` 裁切 4:3 封面，从 `metadata.json` 提取来源链接与清洗后的 `description` 简介并投稿 Bilibili 及加入合集 |
| `src/generate_and_send.py` | 完整执行“生成视频 + 发布企业微信 + 投稿 Bilibili”（两个发布目标互相独立，任一失败最终返回非零退出码；支持 `--wecom-only` 或 `WECOM_ONLY=true` 仅发送到企业微信） |
| `install.sh` | 创建 `.venv` 并通过 `pip install -e .` 安装 `pyproject.toml` 定义的依赖 |
| `cron_daily.sh` | 生产环境每日定时任务脚本（文件锁、加载 `.cron_env`、代理与 CA 配置、Groq 与 Twig 预检、执行发布） |

### 静态资源与产物目录

- `data/input.png`：字幕主背景图（Git 追踪）。
- `data/bg.png`：结尾 10 词总结卡背景图（Git 追踪）。
- `data/Hiragino Sans GB.otf`、`data/NotoSansCJK-Regular.ttc`：海报与结尾卡片中文字体（Git 追踪）。
- `data/1.m4a`、`data/2.m4a`：开场与过场提示音素材（Git 追踪）。
- `data/` 其余文件（如 `episode.xml`、`metadata.json`、`audio.mp3`、`subtitle_raw.json`、`words.json`、`captions*.ass`、`word_card.png`、中间片段与最终 MP4）均为运行产物，已被 `.gitignore` 忽略。

## 依赖管理与常用命令

依赖统一在 `pyproject.toml` 中维护，不再使用 `requirements.txt`。由于代码通过 `Path(__file__).resolve().parent.parent` 定位仓库根目录与 `data/`，**安装时必须使用可编辑模式（`-e .`）**。

```bash
# 安装依赖与可编辑包（需 Python >= 3.10）
./install.sh
# 或手动安装
.venv/bin/python -m pip install -e .

# 仅执行 Twig 拉取（音频、XML 元数据与词级字幕）
.venv/bin/python src/main.py          # 或 .venv/bin/wod-fetch

# 仅从已有音频与字幕 JSON 渲染单阶段视频
.venv/bin/python src/video.py --subtitle-json data/words.json

# 一键从 Twig 接口生成最终三阶段视频（加 -f/--force 或 --allow-duplicate 可强制重新生成已记录期次）
.venv/bin/python src/run.py           # 或 .venv/bin/wod-run
.venv/bin/python src/run.py --force

# 离线模式：跳过 Twig 请求，直接使用本地音频与外部字幕 JSON
.venv/bin/python src/run.py --skip-fetch --allow-duplicate --no-wecom-alert \
  --subtitle-json data/episode_7151_subtitle.json --word stoic --date 2026-12-29

# 一键生成并发布到企业微信与 Bilibili（加 -f/--force 或 --allow-duplicate 可强制重新生成）
.venv/bin/python src/generate_and_send.py --refresh-vocab   # 或 .venv/bin/wod-publish --refresh-vocab
.venv/bin/python src/generate_and_send.py --refresh-vocab --force

# 一键生成并仅发送到企业微信（跳过 Bilibili 投稿）
.venv/bin/python src/generate_and_send.py --refresh-vocab --wecom-only

# 单独发布（仅用于补发，受 SHA-256 幂等保护）
.venv/bin/python src/send_video.py data/<video>.mp4
.venv/bin/python src/upload_bilibili.py data/<video>.mp4

# 定时任务安全预检（不生成视频、不发布）
/bin/bash ./cron_daily.sh --preflight-only
```

## 运行环境与外部依赖约束

修改代码前需注意以下生产环境约定（宿主路径为 `/workspace/wod-video`）：

1. **FFmpeg / FFprobe**：系统需安装支持 `libass` 滤镜的 `ffmpeg`（可通过 `ffmpeg -filters | grep ass` 确认）及 `ffprobe`。
2. **内置开场单词海报渲染**：
   - `cards.py` 的 `generate_word_poster()` 直接加载仓库内的 `src/word-day.py` 及 `data/input.png` 生成开场单词海报，不再依赖外部兄弟目录 `/workspace/wod`。
3. **字体路径**：
   - 字幕 ASS 使用 `Liberation Sans` 与 `Noto Sans CJK SC`。
   - `generate_vocabulary_end_card()` 优先使用 `/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf` 与仓库内 `data/Hiragino Sans GB.otf`。
4. **必需环境变量**（自动从仓库根目录 `.env` 加载，不覆盖已有系统环境变量；生产环境同时兼容 `.cron_env`）：
   - `TWIG_API_KEY`：Twig 最新 WOD 接口鉴权 Bearer Token。
   - `TWIG_API_URL`：Twig 最新 WOD 接口 URL（可选，默认 `https://twig-server-dev.inky.video/v1/sources/8/episodes/latest`）。
   - `GROQ_API_KEY`：Groq API 鉴权，用于预检与 AI 选词。
   - `WECOM_WEBHOOK_KEY`：企业微信群机器人 key（仅填写 key，用于视频发布与重复/缺失告警通知）。
   - `YT_CRATER_ONE`：Bilibili 上传代理接口（`https://yt.crater.one/api/bilibili/upload`）的 Bearer Token（使用 `--wecom-only` 时可不填）。
   - `WECOM_ONLY`：可选布尔值（`true`/`1`），开启时默认仅发送企业微信。
   - `XHS_DAY_START`：可选正整数（默认 `1`），企业微信附带小红书打卡文案的起始天数（持久化保存在 `.publish_state.json` 中自动递增，也支持 `--day-count` 临时覆盖）。
5. **网络与代理**：`cron_daily.sh` 显式配置了本地代理（`127.0.0.1:3128`、`socks5h://127.0.0.1:1080`）与系统 CA 证书路径 `/etc/ssl/certs/ca-certificates.crt`。

## 幂等保护与安全规范

- **期次防重与缺失告警**：不再强校验期次日期必须等于当天（允许次日生成），改为通过 `publish_state.py` 在 `.publish_state.json` 的 `generated` 字段记录已生成的期次。遇到重复期次（`DuplicateEpisodeError`）或音频/字幕/必要元数据缺失（`WodDataMissingError`）时，必须报错中止并通过 `send_video.notify_wecom_error()` 发送企业微信告警。
- **防重复发布**：`send_video.py` 与 `upload_bilibili.py` 均通过 `publish_state.publish_once()` 对视频内容做 SHA-256 去重，并使用 `fcntl.flock` 防止并发重复发送。不要删除或破坏该保护机制。
- **敏感信息隔离**：严禁在代码、日志、README 或提交记录中写入任何真实密钥、Token 或 Webhook；`.env`、`.env.local`、`.cron_env`、`test_key.json`、`.publish_state.json`、`.publish_state.lock` 必须保持被 Git 忽略。

## 开发与修改指南

- **保持同步配置**：新增、重命名或删除顶层 `.py` 模块时，需同步更新 `pyproject.toml` 中的 `[tool.setuptools].py-modules` 以及 `[project.scripts]`；新增第三方依赖时必须更新 `pyproject.toml` 中的 `dependencies`。
- **禁止遗留备份文件**：不要在仓库内创建或提交 `*.before*`、`*.bak` 等手工快照文件，版本回溯统一使用 Git。
- **兼容生产脚本**：`cron_daily.sh` 直接调用 `.venv/bin/python -u src/generate_and_send.py --refresh-vocab`。
- **改动验证**：完成代码修改后，至少检查所有 Python 模块语法编译（`python3 -m py_compile src/*.py`）、`pyproject.toml` 解析以及未引用到已删除符号；涉及拉取、字幕、防重或告警逻辑时应做本地验证。
