"""FFmpeg 与 FFprobe 音视频处理封装模块。

集中维护视频分辨率（896x1200）、帧率（30fps）及编码参数，避免在多个脚本中
散落冗长的命令行拼接。
"""
from __future__ import annotations

import subprocess
from pathlib import Path

VIDEO_WIDTH = 896
VIDEO_HEIGHT = 1200
VIDEO_FPS = 30
SCALE_PAD_FILTER = (
    f"scale={VIDEO_WIDTH}:{VIDEO_HEIGHT}:force_original_aspect_ratio=decrease,"
    f"pad={VIDEO_WIDTH}:{VIDEO_HEIGHT}:(ow-iw)/2:(oh-ih)/2,setsar=1"
)


def ffmpeg_filter_path(path: Path) -> str:
    """转义供 FFmpeg filtergraph（如 ass=...）使用的文件路径。"""
    value = str(path)
    return (
        value.replace("\\", r"\\")
        .replace(":", r"\:")
        .replace("'", r"\'")
        .replace("[", r"\[")
        .replace("]", r"\]")
    )


def probe_duration(media_path: Path) -> float:
    """通过 ffprobe 获取音视频文件时长（秒）。"""
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(media_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return float(result.stdout.strip())


def trim_audio(
    input_audio: Path,
    output_audio: Path,
    *,
    start: float | None = None,
    duration: float | None = None,
) -> Path:
    """按起止时间裁切音频并编码为 AAC（192kbps）。"""
    output_audio.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-i", str(input_audio)]
    if start is not None:
        cmd.extend(["-ss", f"{start:.3f}"])
    if duration is not None:
        cmd.extend(["-t", f"{duration:.3f}"])
    cmd.extend(["-vn", "-c:a", "aac", "-b:a", "192k", str(output_audio)])
    subprocess.run(cmd, check=True)
    return output_audio


def render_stage1_video(
    background: Path,
    audio: Path,
    ass_path: Path,
    output: Path,
    *,
    duration: float,
    poster_path: Path | None = None,
    poster_duration: float = 0.0,
    intro_audio: Path | None = None,
) -> Path:
    """渲染带可选开场海报、开场提示音混音和烧录字幕的视频片段（Stage 1 / 单阶段）。"""
    show_poster = poster_path is not None and poster_duration > 0
    cmd = ["ffmpeg", "-y"]
    if show_poster:
        cmd.extend(
            [
                "-loop",
                "1",
                "-framerate",
                str(VIDEO_FPS),
                "-t",
                f"{poster_duration:.3f}",
                "-i",
                str(poster_path),
            ]
        )
    cmd.extend(["-loop", "1", "-framerate", str(VIDEO_FPS), "-i", str(background)])

    background_index = 1 if show_poster else 0
    wod_audio_index = background_index + 1
    cmd.extend(["-i", str(audio)])
    intro_index = wod_audio_index + 1
    if intro_audio is not None:
        cmd.extend(["-i", str(intro_audio)])

    filter_parts: list[str] = []
    # 开场 0–4 秒将原播客音量压低至 20%，并在第 1 秒混入提示音
    if intro_audio is not None:
        filter_parts.extend(
            [
                f"[{wod_audio_index}:a]volume=0.2:enable='between(t,0,4)'[wod]",
                f"[{intro_index}:a]adelay=1000|1000[cue]",
                "[wod][cue]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                "alimiter=limit=0.95:level=false[aout]",
            ]
        )
    else:
        filter_parts.append(f"[{wod_audio_index}:a]anull[aout]")

    escaped_ass = ffmpeg_filter_path(ass_path)
    if show_poster:
        filter_parts.append(
            f"[{background_index}:v][0:v]overlay=0:0:eof_action=pass:repeatlast=0[with_poster];"
            f"[with_poster]ass={escaped_ass}[vout]"
        )
    else:
        filter_parts.append(f"[{background_index}:v]ass={escaped_ass}[vout]")

    output.parent.mkdir(parents=True, exist_ok=True)
    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-tune",
            "stillimage",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            "-movflags",
            "+faststart",
            "-t",
            f"{duration:.3f}",
            str(output),
        ]
    )
    print(f"[Poster] visible for {poster_duration:.3f}s before the first subtitle")
    print(f"[Output] capped at WOD audio duration {duration:.3f}s")
    print("[FFmpeg] " + " ".join(cmd))
    subprocess.run(cmd, check=True)
    return output


def render_interlude_video(
    poster_path: Path,
    interlude_audio: Path,
    output: Path,
    *,
    delay_seconds: float = 1.0,
    pad_seconds: float = 1.0,
) -> float:
    """渲染 Stage 2 过场片段：单词海报 + 前后留白的提示音频，返回提示音原始时长。"""
    audio_duration = probe_duration(interlude_audio)
    delay_ms = round(delay_seconds * 1000)
    total_duration = audio_duration + delay_seconds + pad_seconds
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-framerate",
            str(VIDEO_FPS),
            "-i",
            str(poster_path),
            "-i",
            str(interlude_audio),
            "-filter_complex",
            f"[1:a]adelay={delay_ms}|{delay_ms},apad=pad_dur={pad_seconds:g}[aout]",
            "-map",
            "0:v",
            "-map",
            "[aout]",
            "-vf",
            SCALE_PAD_FILTER,
            "-r",
            str(VIDEO_FPS),
            "-t",
            f"{total_duration:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-tune",
            "stillimage",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(output),
        ],
        check=True,
    )
    return audio_duration


def render_replay_video(
    background: Path,
    audio: Path,
    ass_path: Path,
    output: Path,
    *,
    duration: float,
) -> Path:
    """渲染 Stage 3 释义高亮复听视频。"""
    escaped_ass = ffmpeg_filter_path(ass_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-framerate",
            str(VIDEO_FPS),
            "-i",
            str(background),
            "-i",
            str(audio),
            "-filter_complex",
            f"[0:v]{SCALE_PAD_FILTER},ass={escaped_ass}[v]",
            "-map",
            "[v]",
            "-map",
            "1:a",
            "-t",
            f"{duration:.3f}",
            "-r",
            str(VIDEO_FPS),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-tune",
            "stillimage",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(output),
        ],
        check=True,
    )
    return output


def render_end_card_video(
    end_card_path: Path,
    output: Path,
    *,
    duration: float = 3.0,
) -> Path:
    """渲染 Stage 4 结尾 10 词复盘静态画面。"""
    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-framerate",
            str(VIDEO_FPS),
            "-i",
            str(end_card_path),
            "-t",
            f"{duration:.3f}",
            "-an",
            "-vf",
            SCALE_PAD_FILTER,
            "-r",
            str(VIDEO_FPS),
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "20",
            "-tune",
            "stillimage",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(output),
        ],
        check=True,
    )
    return output


def concat_videos(
    segments: list[Path],
    concat_list_path: Path,
    output: Path,
) -> Path:
    """无损拼接各阶段视频片段。"""
    concat_list_path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for seg in segments:
        # 优先使用相对于 concat 列表文件的路径以兼容 FFmpeg concat demuxer
        try:
            rel = seg.resolve().relative_to(concat_list_path.resolve().parent)
            lines.append(f"file '{rel.as_posix()}'")
        except ValueError:
            lines.append(f"file '{seg.resolve().as_posix()}'")
    concat_list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list_path),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(output),
        ],
        check=True,
    )
    return output


def compress_final_video(input_video: Path, output_video: Path) -> Path:
    """保持 896x1200 分辨率不变，通过 H.264/AAC 二次压缩生成最终发布成品。"""
    output_video.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            str(input_video),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0",
            "-c:v",
            "libx264",
            "-preset",
            "slow",
            "-crf",
            "25",
            "-pix_fmt",
            "yuv420p",
            "-profile:v",
            "high",
            "-level",
            "4.1",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-movflags",
            "+faststart",
            str(output_video),
        ],
        check=True,
    )
    return output_video
