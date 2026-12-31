# wod-video

从 Twig 接口自动获取 Merriam-Webster 每日一词（Word of the Day）音频、词级字幕与 RSS 简介，渲染三阶段学习视频，并自动发布到企业微信群机器人与 Bilibili。

## 流程架构与模块说明

流水线由 `run.py` 编排为四个职责清晰的阶段：

1. **素材获取（`wod_source.py`）**：
   - `TwigApiSource`：请求 `TWIG_API_URL`（默认 `https://twig-server-dev.inky.video/v1/sources/8/episodes/latest`，使用 `TWIG_API_KEY` Bearer 鉴权）获取最新一期 WOD 元数据、预签名音频直链、字幕直链与 RSS `xml`。
   - 从 `xml` 的 `<description>` 清洗纯文本简介写入 `metadata.json`（用于 Bilibili 简介），下载 MP3 至 `data/audio.mp3`。
   - `LocalWodSource`（`--skip-fetch`）：跳过接口请求，直接消费本地已有音频与元数据用于离线调试。
2. **词级字幕标准化（`transcript.py`）**：
   - `SubtitleJsonTranscriptSource`：下载 Twig 返回的字幕 JSON（或读取本地文件），将分句 + 毫秒级 token 格式（参考 `data/episode_7151_subtitle.json`，自动合并连字符词与标点）标准化为秒级 `data/words.json`，也兼容已标准化的 `words.json`。
3. **三阶段视频渲染（`build_three_stage.py` + `vocabulary.py` / `subtitles.py` / `cards.py` / `media.py`）**：
   - Stage 0：Groq AI 挑选 10 个中高级词汇及中文释义并缓存。
   - Stage 0.5：生成开场单词海报。
   - Stage 1–4：难词挖空首遍听读 → 过场提示 → 释义高亮复听 → 3 秒双语复盘卡，无损拼接为 `data/wod_video.mp4`。
4. **压缩、防重登记与自动发布（`media.py` / `send_video.py` / `upload_bilibili.py` / `publish_state.py`）**：
   - 二次压缩为 `data/<word>_YYYY_MM_DD.mp4`，将当前期次写入 `.publish_state.json` 的已生成记录。
   - 通过分渠道 SHA-256 幂等锁独立发布至企业微信与 Bilibili。

### 去重记录与企业微信告警

- 允许跨日生成（不强校验发布日期必须等于当天），通过 `.publish_state.json` 中的 `generated` 字段按期次唯一键（优先 `episode:<id>`）记录已生成的视频。
- 当检测到**重复期次**（已生成过）或**素材/字幕缺失**（音频、字幕、词头缺失或下载/解析失败）时，流水线会立即报错中止，并通过 `send_video.notify_wecom_error()` 向企业微信群机器人发送异常告警文本。

## 每日定时自动发布

生产环境定时任务每天 **09:00 Asia/Shanghai** 执行。由于宿主机使用 UTC 时区，crontab 配置为 **01:00 UTC**：

> **注意：** 宿主 VM 在定时时间点必须处于运行状态；休眠后 cron 守护进程停止，唤醒后不会自动补跑。

```cron
0 1 * * * cd /workspace/wod-video && /bin/bash ./cron_daily.sh >> logs/daily_wod.log 2>&1
```

配置或检查 crontab：

```bash
crontab -e
crontab -l
```

### 定时脚本执行步骤

`cron_daily.sh` 会依次执行：

1. 切换至 `/workspace/wod-video` 并获取 `/tmp/wod-video-cron.lock` 文件锁，避免重叠执行。
2. 加载 `.cron_env` 中的运行时密钥，并配置 HTTP/SOCKS 代理与系统 CA 证书路径。
3. 校验 `GROQ_API_KEY` 与 `TWIG_API_KEY`，并对 Groq `/models` 与 Twig 接口做连通性预检；预检失败则中止后续流程。
4. 执行 `src/generate_and_send.py --refresh-vocab`，从 Twig 拉取最新一期并生成视频（强制请求新的 10 词精选结果）。
5. 将生成的 MP4 推送至企业微信群机器人，并随后分两条纯文本发送「小红书标题 (Title)」与「小红书正文 (Content)」（方便在微信中长按整条一键复制发布）。
6. 裁切 4:3 封面并将视频投稿至 Bilibili 并加入指定合集。

Bilibili 投稿配置：

- 标题格式：`每日一词 - <word> <YYYY-MM-DD>`
- 简介来源：Twig 返回 RSS `xml` 中清洗后的 `<description>` 文本（最多 1000 字）
- 上传接口：`https://yt.crater.one/api/bilibili/upload`
- 分区 ID：`208`
- 合集（Season）ID：`9714858`
- 标签：`背单词,英语学习,英语听力`
- 来源链接：对应日期的 Merriam-Webster WOD 页面地址

企业微信与 Bilibili 两个渠道互相独立，单渠道失败不会阻断另一渠道；任一失败最终返回非零退出码。

### 防重复生成与发布保护

`run.py`、`send_video.py` 与 `upload_bilibili.py` 共用 `publish_state.py` 维护 `.publish_state.json`（配合 `fcntl.flock` 文件锁）：

- `generated`：按期次唯一键记录已生成的 episode，防止重复生成（重复即报错并发送微信告警）。
- `published`：按渠道记录视频 SHA-256，防止并发或重试造成重复推送。
- `xhs_day_count`：记录下一次企业微信小红书打卡文案的天数（默认从 1 开始，支持通过 `XHS_DAY_START` 环境变量或 `--day-count` 覆盖），每次企业微信发送成功后自动递增。

该状态文件被 Git 忽略，请在宿主机重启间保留。

### 必需环境变量

程序启动时会自动读取仓库根目录下的 `.env`（可参考 `.env.example` 创建，已加入 `.gitignore`，且不会覆盖已设置的系统环境变量）；生产定时脚本同时兼容 `.env` 与 `.cron_env`（后者优先级更高）：

| 变量名 | 用途 |
|---|---|
| `TWIG_API_KEY` | Twig 最新 WOD 接口 Bearer Token（必填） |
| `TWIG_API_URL` | Twig 最新 WOD 接口地址（可选，默认 `https://twig-server-dev.inky.video/v1/sources/8/episodes/latest`） |
| `GROQ_API_KEY` | 定时预检与 Groq AI 选词 |
| `WECOM_WEBHOOK_KEY` | 企业微信群机器人 key（仅填写 key，用于视频推送与重复/缺失告警） |
| `YT_CRATER_ONE` | Bilibili 上传代理接口 Bearer Token（开启 `--wecom-only` 时可不填） |
| `WECOM_ONLY` | 可选，设为 `true` 或 `1` 时默认仅发送企业微信，跳过 Bilibili 投稿 |
| `XHS_DAY_START` | 可选，企业微信附带小红书打卡文案的起始天数（正整数，默认 `1`，发送成功后自动持久化递增） |

生产环境代理约定：

- HTTP/HTTPS：`http://127.0.0.1:3128`
- SOCKS：`socks5h://127.0.0.1:1080`
- CA 证书：`/etc/ssl/certs/ca-certificates.crt`

### 运维与安全预检命令

```bash
# 安全预检（仅校验 Groq 与 Twig 密钥及连通性，不生成视频、不发布）
cd /workspace/wod-video
/bin/bash ./cron_daily.sh --preflight-only

# 手动触发完整每日任务
/bin/bash ./cron_daily.sh

# 手动触发每日任务（仅发送到企业微信，跳过 Bilibili 投稿）
/bin/bash ./cron_daily.sh --wecom-only

# 强制重新生成并发布已记录过的期次（跳过 DuplicateEpisodeError 检查）
/bin/bash ./cron_daily.sh --force

# 查看日志
tail -f logs/daily_wod.log
tail -n 200 logs/daily_wod.log
```

## 常用开发与运行命令

### 一键生成视频（不发布）

```bash
# 默认模式：从 Twig 接口获取最新音频与字幕 JSON 并渲染三阶段视频
.venv/bin/python src/run.py            # 或 .venv/bin/wod-run

# 强制重新生成已记录过的期次（-f / --force 与 --allow-duplicate 等效）
.venv/bin/python src/run.py --force

# 本地调试：强制重新生成并关闭企业微信错误告警
.venv/bin/python src/run.py --force --no-wecom-alert

# 离线模式：跳过 Twig 请求，直接使用本地已有音频与字幕 JSON 渲染
.venv/bin/python src/run.py --skip-fetch --allow-duplicate --no-wecom-alert \
  --audio data/audio.mp3 \
  --subtitle-json data/episode_7151_subtitle.json \
  --word stoic \
  --date 2026-12-29
```

### 一键生成并发布

```bash
# 生成并同时发布到企业微信与 Bilibili
.venv/bin/python src/generate_and_send.py --refresh-vocab   # 或 .venv/bin/wod-publish --refresh-vocab

# 生成并仅发送到企业微信（跳过 Bilibili 投稿）
.venv/bin/python src/generate_and_send.py --refresh-vocab --wecom-only

# 强制重新生成并发布（忽略已生成期次的重复检查）
.venv/bin/python src/generate_and_send.py --refresh-vocab --force
```

### 单阶段独立运行

```bash
# 仅从 Twig 接口拉取最新一期音频、XML 元数据与词级字幕
.venv/bin/python src/main.py           # 或 .venv/bin/wod-fetch

# 仅从字幕 JSON 与音频渲染单阶段视频
.venv/bin/python src/video.py --subtitle-json data/words.json

# 仅编排四阶段视频（基于 data/words.json 或指定 --subtitle-json）
.venv/bin/python src/build_three_stage.py --refresh-vocab
```

## 安装依赖

```bash
./install.sh
```

系统需安装支持 `libass` 滤镜的 FFmpeg（可通过 `ffmpeg -filters | grep ass` 确认）及 `ffprobe`。
