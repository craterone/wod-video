# wod-video

自动生成 Merriam-Webster 每日一词（Word of the Day）三阶段学习视频，并自动发布到企业微信群机器人与 Bilibili。

## 流程架构与解耦说明

流水线由 `run.py` 编排为四个职责清晰、可独立替换的阶段：

1. **素材获取（`wod_source.py`）**：通过 `WodSource` 抽象解耦 WOD 网页请求。
   - 默认 `MerriamWebsterSource`：抓取页面（自动附加 `_wod_refresh` 防缓存并强校验展示日期）、解析 Art19 音频地址并下载 MP3。
   - 解耦 `LocalWodSource`（`--skip-fetch`）：跳过网页抓取，直接消费外部准备好的 `metadata.json` 与音频文件。
2. **词级字幕获取（`transcript.py`）**：通过 `TranscriptSource` 抽象解耦字幕生成，统一输出秒级 `data/words.json`。
   - 默认 `WhisperTranscriptSource`：本地 OpenAI Whisper 词级转录。
   - 解耦 `SubtitleJsonTranscriptSource`（`--subtitle-json <路径或URL>`）：直接读取或下载外部字幕 JSON（原生支持 `data/episode_7151_subtitle.json` 的毫秒级分句 token 格式，自动合并连字符词与标点，也兼容 `words.json`）。
3. **三阶段视频渲染（`build_three_stage.py` + `vocabulary.py` / `subtitles.py` / `cards.py` / `media.py`）**：
   - Stage 0：Groq AI 挑选 10 个中高级词汇及中文释义并缓存。
   - Stage 0.5：生成开场单词海报。
   - Stage 1–4：难词挖空首遍听读 → 过场提示 → 释义高亮复听 → 3 秒双语复盘卡，无损拼接为 `data/wod_video.mp4`。
4. **压缩与自动发布（`media.py` / `send_video.py` / `upload_bilibili.py` / `publish_state.py`）**：
   - 二次压缩为 `data/<word>_YYYY_MM_DD.mp4`，并通过 SHA-256 幂等锁独立发布至企业微信与 Bilibili。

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
3. 校验 `GROQ_API_KEY` 并对 Groq `/models` 接口做连通性预检；预检失败则中止后续流程。
4. 执行 `generate_and_send.py --refresh-vocab`，生成视频并强制请求新的 10 词精选结果。
5. 将生成的 MP4 推送至企业微信群机器人。
6. 裁切 4:3 封面并将视频投稿至 Bilibili 并加入指定合集。

Bilibili 投稿配置：

- 标题格式：`每日一词 - <word> <YYYY-MM-DD>`
- 上传接口：`https://yt.crater.one/api/bilibili/upload`
- 分区 ID：`208`
- 合集（Season）ID：`9714858`
- 标签：`背单词,英语学习,英语听力`
- 来源链接：对应日期的 Merriam-Webster WOD 页面地址

企业微信与 Bilibili 两个渠道互相独立，单渠道失败不会阻断另一渠道；任一失败最终返回非零退出码。

### 防重复发布保护

`send_video.py` 与 `upload_bilibili.py` 共用 `publish_state.py`。发布前按渠道分别计算视频 SHA-256 并检查 `.publish_state.json`，配合 `fcntl.flock` 防止并发或重试造成重复推送。该状态文件被 Git 忽略，请在宿主机重启间保留。

### 必需环境变量

通过宿主机密钥管理或被 Git 忽略的 `.cron_env` 注入：

| 变量名 | 用途 |
|---|---|
| `GROQ_API_KEY` | 定时预检与 Groq AI 选词 |
| `WECOM_WEBHOOK_URL` | 企业微信群机器人完整 Webhook URL 或机器人 key |
| `YT_CRATER_ONE` | Bilibili 上传代理接口 Bearer Token |

生产环境代理约定：

- HTTP/HTTPS：`http://127.0.0.1:3128`
- SOCKS：`socks5h://127.0.0.1:1080`
- CA 证书：`/etc/ssl/certs/ca-certificates.crt`

### 运维与安全预检命令

```bash
# 安全预检（仅校验 Groq 密钥与网络，不生成视频、不发布）
cd /workspace/wod-video
/bin/bash ./cron_daily.sh --preflight-only

# 手动触发完整每日任务
/bin/bash ./cron_daily.sh

# 查看日志
tail -f logs/daily_wod.log
tail -n 200 logs/daily_wod.log
```

## 常用开发与运行命令

### 一键生成视频（不发布）

```bash
# 默认模式：抓取 WOD 网页 + Whisper 转录 + 三阶段渲染
.venv/bin/python run.py --model medium

# 解耦模式：使用外部字幕 JSON（本地文件或 URL），跳过 Whisper 转录
.venv/bin/python run.py --subtitle-json data/episode_7151_subtitle.json

# 全解耦模式：跳过 WOD 网页请求与 Whisper 转录，直接用已有音频 + 外部字幕 JSON 渲染
.venv/bin/python run.py --skip-fetch \
  --audio data/audio.mp3 \
  --subtitle-json data/episode_7151_subtitle.json \
  --word stoic \
  --date 2026-12-29
```

### 一键生成并发布

```bash
.venv/bin/python generate_and_send.py --refresh-vocab
```

### 单阶段独立运行

```bash
# 仅抓取 WOD 页面并下载音频
.venv/bin/python main.py

# 仅从音频或字幕 JSON 渲染单阶段视频
.venv/bin/python video.py --model medium
.venv/bin/python video.py --subtitle-json data/episode_7151_subtitle.json

# 仅编排四阶段视频（基于 data/words.json 或指定 --subtitle-json）
.venv/bin/python build_three_stage.py --refresh-vocab
```

## 安装依赖

```bash
./install.sh
```

系统需安装支持 `libass` 滤镜的 FFmpeg（可通过 `ffmpeg -filters | grep ass` 确认）及 `ffprobe`。
