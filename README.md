# wod-video

Generate a Merriam-Webster Word of the Day learning video and publish it automatically to WeCom and Bilibili.

## Daily automated publishing

The production schedule runs every day at **09:00 Asia/Shanghai**. The cron host uses UTC, so the installed entry is **01:00 UTC**:

> **Important:** the Box must remain running at the scheduled time. When the Box is hibernated, its VM and cron daemon are stopped, so the job is skipped (cron does not catch up automatically after wake). Keep the Box running, or use an external scheduler that can wake the Box before 01:00 UTC.

```cron
0 1 * * * cd /workspace/wod-video && /bin/bash ./cron_daily.sh >> logs/daily_wod.log 2>&1
```

Install or update the schedule on the server:

```bash
crontab -e
```

Add the line above, save, then verify it:

```bash
crontab -l
```

### What the scheduled job does

cron_daily.sh runs the following steps:

1. Changes to /workspace/wod-video and acquires a lock at /tmp/wod-video-cron.lock to prevent overlapping runs.
2. Loads runtime secrets from .cron_env and configures the HTTP/SOCKS proxies and CA bundle needed by the server environment.
3. Checks that GROQ_API_KEY is present and validates it against the Groq models endpoint. If the preflight fails, video generation is skipped.
4. Runs generate_and_send.py --refresh-vocab to fetch the latest WOD, generate the video, and request a fresh set of vocabulary items from Groq.
5. Sends the generated MP4 to the WeCom group bot.
6. Uploads the same video to Bilibili with a generated 4:3 cover, then adds the submission to the configured collection.

The Bilibili title format is:

```text
每日一词 - <word> <YYYY-MM-DD>
```

Current Bilibili settings:

- Upload endpoint: https://yt.crater.one/api/bilibili/upload
- Partition ID: 208
- Collection (season) ID: 9714858
- Tags: 背单词,英语学习,英语听力
- The source URL points to the corresponding Merriam-Webster WOD article.
- If the API does not receive a section ID, it adds the submission to the collection's first section.

WeCom delivery and Bilibili publishing are attempted independently. A failure in one destination does not prevent attempting the other; any publishing failure makes the overall job exit with an error.

### Duplicate-publishing protection

`send_video.py` and `upload_bilibili.py` share `publish_state.py`. Before publishing, it calculates the video's SHA-256 and checks `.publish_state.json` separately for WeCom and Bilibili. After a destination succeeds, the result is recorded; running the same command again with identical video bytes skips that destination. A file lock prevents concurrent local invocations from publishing the same video twice. The state file is local, ignored by Git, and must be preserved across Box restarts. If it is deleted, previously published videos will no longer be recognized. A newly rendered file with different bytes is treated as a new video.

### Required runtime secrets

Provide these variables to the cron process through the server's secret manager / environment injection or the ignored .cron_env file:

| Variable | Purpose |
|---|---|
| GROQ_API_KEY | Required preflight and fresh AI vocabulary selection |
| WECOM_WEBHOOK_URL | WeCom group bot webhook URL or bot key |
| YT_CRATER_ONE | Bearer token for the Bilibili upload API |

Do not commit .cron_env or put secret values in this README. The repository's .gitignore excludes .cron_env.

The cron environment also needs the configured proxy endpoints used by cron_daily.sh:

- HTTP/HTTPS: http://127.0.0.1:3128
- SOCKS: socks5h://127.0.0.1:1080
- CA bundle: /etc/ssl/certs/ca-certificates.crt

Make sure these proxy services and the CA bundle are available on the host when cron runs.

### Test and operate the scheduled job

Run a safe preflight test. This checks the Groq credential and network access, but does not generate or publish a video:

```bash
cd /workspace/wod-video
/bin/bash ./cron_daily.sh --preflight-only
```

Run the complete daily publishing workflow manually:

```bash
cd /workspace/wod-video
/bin/bash ./cron_daily.sh
```

Follow the cron log:

```bash
tail -f logs/daily_wod.log
```

Check recent execution results:

```bash
tail -n 200 logs/daily_wod.log
```

To temporarily disable automatic publishing, remove or comment out the cron entry with crontab -e. Restore the same entry to re-enable it.

## One-command video generation

Run only the video-generation pipeline (crawl page → resolve Art19 audio → download MP3 → Whisper word timestamps → render video):

```bash
.venv/bin/python run.py --model medium
```

The generated video is saved using the WOD word and date under data/.

To generate and publish manually without the cron preflight wrapper:

```bash
.venv/bin/python generate_and_send.py --refresh-vocab
```

This sends the generated video to WeCom and uploads it to Bilibili. Both destination credentials must be available in the environment. Do not manually call `send_video.py` or `upload_bilibili.py` after this command; those are individual-stage commands. The per-destination SHA-256 guard prevents accidental duplicate publishing when the same MP4 is retried.

## Individual stages

Run only the crawler and audio download:

```bash
.venv/bin/python main.py
```

Render video from the downloaded audio (without crawling again):

```bash
.venv/bin/python video.py --model medium
```

Before the first subtitle, the video shows a word poster generated by /workspace/wod/word-day.py (generate_word_card) until the first word timestamp.

The video stage uses OpenAI Whisper's native word_timestamps=True output (no WhisperX or forced-alignment model), writes data/words.json and data/captions.ass, then burns the three-row rolling word captions into the background and muxes the original audio with FFmpeg. The AI-selected ten vocabulary items include AI-generated Chinese meanings (no Youdao lookup); the final 3-second screen displays all ten English words and Chinese meanings over data/bg.png. The optional cue asset data/1.mp3 is mixed in at 1 second; the WOD narration is reduced to 20% volume from 0–4 seconds.

Supported models: tiny, base, small, medium, large. The device is selected automatically: CUDA when available, otherwise CPU.

## Dependencies

```bash
./install.sh
```

FFmpeg must be installed with libass support (ffmpeg -filters | grep ass).

Outputs include data/word_of_the_day.html, data/metadata.json, data/audio.mp3, data/1.mp3, data/words.json, data/captions.ass, and the generated MP4. Keep data/1.mp3 alongside the project to enable the intro cue mix.
