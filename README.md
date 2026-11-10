# wod-video

## One-command pipeline

Run the complete workflow (crawl page → resolve Art19 audio → download MP3 → Whisper word timestamps → render video):

```bash
.venv/bin/python run.py --model base
```

The generated video is `data/wod_video.mp4`. The background image must exist at `data/input.png`.

## Individual stages

Run only the crawler and audio download:

```bash
.venv/bin/python main.py
```

Render video from the downloaded audio (without crawling again):

```bash
.venv/bin/python video.py --model base
```

The video stage uses OpenAI Whisper's native `word_timestamps=True` output (no WhisperX or forced-alignment model), writes `data/words.json` and `data/captions.ass`, then burns the three-row rolling word captions into the background and muxes the original audio with FFmpeg.

Supported models: `tiny`, `base`, `small`, `medium`, `large`. The device is selected automatically: CUDA when available, otherwise CPU.

## Dependencies

```bash
./install.sh
```

FFmpeg must be installed with libass support (`ffmpeg -filters | grep ass`).

Outputs: `data/word_of_the_day.html`, `data/metadata.json`, `data/audio.mp3`, `data/words.json`, `data/captions.ass`, `data/wod_video.mp4`.
