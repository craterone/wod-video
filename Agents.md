# Agents.md

本文件面向在本仓库中协作的 AI 编码助手与开发者，说明项目架构、运行方式、外部依赖与修改约束。

## 项目概述

`wod-video` 用于自动抓取 Merriam-Webster 每日一词（Word of the Day）页面与发音播客音频，通过 OpenAI Whisper 提取词级时间戳，调用 Groq 模型挑选 10 个中高级学习词汇及中文释义，使用 FFmpeg 渲染三阶段学习视频（896×1200），并自动发布到企业微信群机器人和 Bilibili。

视频结构包含四个拼接片段（由 `build_three_stage.py` 生成）：
1. **Stage 1（难词挖空首遍听读）**：开场显示单词海报至首个词时间戳，随后滚动字幕并对 AI 选出的 10 个难词以首字母+连字符遮罩，同时混入 `data/1.m4a` 开场提示音。
2. **Stage 2（过场提示）**：在单词海报上播放 `data/2.m4a` 过场音频。
3. **Stage 3（释义高亮复听）**：裁剪到首尾词区间，恢复完整单词，对 10 个难词加下划线与高亮，并在朗读时于双槽位显示中文释义；底部进度条与 Stage 1 连续衔接。
4. **Stage 4（词汇复盘卡）**：在 `data/bg.png` 上展示 10 词双语总结卡片，时长 3 秒。

## 目录与核心模块

项目采用扁平模块布局（Flat Layout），所有 Python 模块位于仓库根目录：

| 文件 | 职责 |
|---|---|
| `pyproject.toml` | 项目元数据、依赖清单、`py-modules` 与 `wod-*` CLI 入口配置 |
| `main.py` | 抓取 WOD 页面（`curl_cffi` 模拟 Chrome）、解析 Art19 音频地址并下载 `data/audio.mp3` |
| `video.py` | Whisper 词级转录、ASS 滚动字幕与进度条生成、开场单词海报与结尾词汇卡绘制、单阶段视频合成 |
| `vocabulary.py` | 调用 Groq API（`openai/gpt-oss-120b`）挑选 10 个难词及中文释义，缓存至 `data/vocabulary_cache.json` |
| `build_three_stage.py` | 编排 Stage 1–4 渲染并无损拼接输出 `data/wod_video.mp4` |
| `run.py` | 一键生成流水线：抓取 → 校验页面日期防缓存过期 → 下载音频 → 转录 → 三阶段渲染 → 二次压缩为 `data/<word>_YYYY_MM_DD.mp4` |
| `publish_state.py` | 基于文件锁和视频 SHA-256 的分渠道幂等发布保护（记录在 `.publish_state.json`） |
| `send_video.py` | 上传 MP4（≤20MB）并推送至企业微信群机器人 |
| `upload_bilibili.py` | 从 `data/word_card.png` 裁切 4:3 封面，提取简介并通过接口投稿 Bilibili 及加入合集 |
| `generate_and_send.py` | 完整执行“生成视频 + 发布企业微信 + 投稿 Bilibili”（两个发布目标互相独立，任一失败最终返回非零退出码） |
| `install.sh` | 创建 `.venv` 并通过 `pip install -e .` 安装 `pyproject.toml` 定义的依赖 |
| `cron_daily.sh` | 生产环境每日定时任务脚本（文件锁、加载 `.cron_env`、代理与 CA 配置、Groq 预检、执行发布） |

### 静态资源与产物目录

- `data/input.png`：字幕主背景图（Git 追踪）。
- `data/bg.png`：结尾 10 词总结卡背景图（Git 追踪）。
- `data/Hiragino Sans GB.otf`：结尾卡片中文字体（Git 追踪）。
- `1.m4a`、`2.m4a`：开场与过场提示音素材；运行时 `video.py` 与 `build_three_stage.py` 从 `data/1.m4a`、`data/2.m4a` 读取。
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

# 仅从已有音频转录并渲染单阶段视频
.venv/bin/python video.py --model medium   # 或 .venv/bin/wod-render --model medium

# 一键生成最终三阶段视频
.venv/bin/python run.py --model medium     # 或 .venv/bin/wod-run --model medium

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
   - `video.py` 的 `generate_word_poster()` 会动态加载 `/workspace/wod/word-day.py`、`get_content.py` 及 `/workspace/wod/input.png` 生成开场单词海报。
   - `upload_bilibili.py` 的 `get_description()` 也会尝试导入 `/workspace/wod/get_content.py` 解析词条释义（失败时降级为空简介）。
3. **字体路径**：
   - 字幕 ASS 使用 `Liberation Sans` 与 `Noto Sans CJK SC`。
   - `generate_vocabulary_end_card()` 使用 `/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf` 与 `/workspace/wod-video/data/Hiragino Sans GB.otf`。
4. **必需环境变量**（生产环境由 `.cron_env` 或宿主环境变量注入）：
   - `GROQ_API_KEY`：Groq API 鉴权，用于预检与 AI 选词。
   - `WECOM_WEBHOOK_URL`：企业微信群机器人完整 Webhook URL 或单独的 bot key。
   - `YT_CRATER_ONE`：Bilibili 上传代理接口（`https://yt.crater.one/api/bilibili/upload`）的 Bearer Token。
5. **网络与代理**：`cron_daily.sh` 显式配置了本地代理（`127.0.0.1:3128`、`socks5h://127.0.0.1:1080`）与系统 CA 证书路径 `/etc/ssl/certs/ca-certificates.crt`。

## 幂等保护与安全规范

- **防重复发布**：`send_video.py` 与 `upload_bilibili.py` 均通过 `publish_state.publish_once()` 对视频内容做 SHA-256 去重，并使用 `fcntl.flock` 防止并发重复发送。不要删除或破坏该保护机制。
- **敏感信息隔离**：严禁在代码、日志、README 或提交记录中写入任何真实密钥、Token 或 Webhook；`.cron_env`、`.publish_state.json`、`.publish_state.lock` 必须保持被 Git 忽略。
- **日期新鲜度校验**：`run.py` 会通过查询参数 `_wod_refresh` 绕过中间缓存，并强校验页面展示日期与目标日期一致，防止抓取到昨日页面并误发布。请勿轻易移除此校验。

## 开发与修改指南

- **保持同步配置**：新增、重命名或删除顶层 `.py` 模块时，需同步更新 `pyproject.toml` 中的 `[tool.setuptools].py-modules` 以及 `[project.scripts]`；新增第三方依赖时必须更新 `pyproject.toml` 中的 `dependencies`。
- **禁止遗留备份文件**：不要在仓库内创建或提交 `*.before*`、`*.bak` 等手工快照文件，版本回溯统一使用 Git。
- **兼容生产脚本**：`cron_daily.sh` 直接调用 `.venv/bin/python -u generate_and_send.py --refresh-vocab`，`run.py` 通过子进程调用 `build_three_stage.py`，重构接口或命令行参数时须保持向后兼容。
- **改动验证**：完成代码修改后，至少检查所有 Python 模块语法编译（`python3 -m py_compile *.py`）、`pyproject.toml` 解析以及未引用到已删除符号；涉及字幕或选词逻辑时应针对关键函数做本地验证。
