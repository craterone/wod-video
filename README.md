# wod-video

## Stage 1: Merriam-Webster WOTD

```bash
.venv/bin/python main.py base
```

Downloads the Word of the Day page and pronunciation audio, then writes word timestamps and SRT/VTT captions.

## Stage 2: WhisperX + scrolling-caption video

Place the uploaded background image at `data/input.png`, then run:

```bash
.venv/bin/python video.py --model base
```

The script runs WhisperX ASR + forced alignment, writes `data/words.json` and `data/captions.ass`, then burns a three-row rolling word caption into the still background and muxes the original audio using FFmpeg.

### WhisperX environment

WhisperX 3.8.x requires PyTorch 2.8.x, torchaudio 2.8.x, torchvision 0.23.x, pyannote-audio 4.x, and torchcodec. On CPU-only Linux, install CPU PyTorch wheels first from the official PyTorch CPU wheel index, then install the project requirements:

```bash
.venv/bin/pip install --index-url https://download.pytorch.org/whl/cpu torch==2.8.* torchaudio==2.8.* torchvision==0.23.*
.venv/bin/pip install -r requirements.txt
```

FFmpeg must be installed with libass support (`ffmpeg -filters | grep ass`).

Outputs: `data/words.json`, `data/captions.ass`, `data/wod_video.mp4`.
