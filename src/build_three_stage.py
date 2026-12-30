"""四阶段 WOD 学习视频编排模块（Stage 1–4 渲染与无损拼接）。"""
from __future__ import annotations

import argparse
from pathlib import Path

from cards import generate_vocabulary_end_card, generate_word_poster
from media import (
    concat_videos,
    render_end_card_video,
    render_interlude_video,
    render_replay_video,
    trim_audio,
)
from subtitles import shift_words, write_ass
from transcript import SubtitleJsonTranscriptSource, load_transcript
from video import make_video
from vocabulary import (
    build_word_meanings,
    select_vocabulary_with_headword,
    vocabulary_word_indices,
)
from wod_source import load_episode_metadata

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def build_three_stage_video(
    *,
    words: list[dict] | None = None,
    headword: str | None = None,
    audio_path: Path | None = None,
    refresh_vocab: bool = False,
    data_dir: Path = DATA,
    output_path: Path | None = None,
) -> Path:
    """编排并无损拼接四阶段 WOD 学习视频，默认输出 data/wod_video.mp4。"""
    work_dir = Path(data_dir)
    resolved_audio = Path(audio_path) if audio_path is not None else work_dir / "audio.mp3"
    cover = work_dir / "input.png"
    end_bg = work_dir / "bg.png"
    intro_audio = work_dir / "1.m4a"
    interlude_audio = work_dir / "2.m4a"
    word_card = (work_dir / "word_card.png").resolve()
    final_output = Path(output_path) if output_path is not None else work_dir / "wod_video.mp4"

    for required in (resolved_audio, cover, end_bg, intro_audio, interlude_audio):
        if not required.exists():
            raise FileNotFoundError(required)

    if words is None:
        words = load_transcript(work_dir / "words.json").words
    if not words:
        raise RuntimeError("No word-level timestamps available for three-stage rendering.")

    if headword is None:
        metadata = load_episode_metadata(work_dir / "metadata.json")
        headword = str(metadata.get("word", "")).strip()

    # Stage 0：单次 Groq 请求同时精选 10 个难词与当期主词条封面释义，并映射到词级索引
    print("[Stage 0] AI selects ten vocabulary words and supplies Chinese meanings (including headword)")
    vocab, headword_meaning = select_vocabulary_with_headword(
        words,
        headword,
        refresh=refresh_vocab,
    )
    if headword:
        print(f"Headword meaning: {headword} — {headword_meaning}")
    print("AI selected words and initial meanings:")
    for item in vocab:
        print(f"  {item['text']} — {item['zh_meaning']}")

    indices = vocabulary_word_indices(words, vocab)
    if len(indices) < 10:
        raise RuntimeError(f"Only {len(indices)} selected word occurrences mapped")
    meanings = build_word_meanings(words, vocab)

    # Stage 0.5：生成开场单词海报（直接复用 Stage 0 返回的主词条释义，不再重复请求 Groq）
    print("[Stage 0.5] Generate word card after vocabulary selection")
    generate_word_poster(
        word_card,
        word=headword,
        metadata_path=work_dir / "metadata.json",
        meaning=headword_meaning or None,
    )

    first_word_start = min(float(w["start"]) for w in words)
    last_word_end = max(float(w["end"]) for w in words)
    replay_duration = last_word_end - first_word_start
    total_progress_duration = last_word_end + replay_duration

    # Stage 1：保留开场引导至最后一个词的时间戳，难词挖空并混入 1.m4a 提示音
    print("[Stage 1] WOD pass trimmed at the final subtitle timestamp; 1.m4a cue; selected words masked")
    first_pass_audio = trim_audio(
        resolved_audio,
        work_dir / "audio_first_pass_trimmed.m4a",
        duration=last_word_end,
    )
    seg1 = work_dir / "stage1.mp4"
    make_video(
        words,
        cover,
        first_pass_audio,
        seg1,
        intro_audio=intro_audio,
        poster_path=word_card,
        masked_indices=indices,
        headword=headword,
        ass_path=work_dir / "captions.ass",
        progress_phase="mask",
        progress_total_duration=total_progress_duration,
        progress_boundary=last_word_end,
    )

    # Stage 2：在单词海报上播放 2.m4a 过场音频（前后各留白 1 秒）
    print("[Stage 2] 2.m4a interlude on the same Word of the Day poster")
    seg2 = work_dir / "stage2.mp4"
    interlude_dur = render_interlude_video(word_card, interlude_audio, seg2)

    # Stage 3：裁剪到首尾词区间，恢复完整词形、下划线高亮并在双槽位显示中文释义
    print("[Stage 3] Trimmed WOD replay with underlined vocabulary and Chinese meanings")
    replay_audio = trim_audio(
        resolved_audio,
        work_dir / "audio_replay_trimmed.m4a",
        start=first_word_start,
        duration=replay_duration,
    )
    replay_words = shift_words(words, first_word_start)
    ass_replay = write_ass(
        replay_words,
        path=work_dir / "captions_replay.ass",
        underline_indices=indices,
        meanings=meanings,
        progress_phase="meaning",
        progress_total_duration=total_progress_duration,
        progress_offset=last_word_end,
        progress_boundary=last_word_end,
    )
    seg3 = work_dir / "stage3.mp4"
    render_replay_video(cover, replay_audio, ass_replay, seg3, duration=replay_duration)

    # Stage 4：在 data/bg.png 上展示 3 秒的 10 词双语复盘卡片
    print("[Stage 4] Three-second bilingual vocabulary recap on data/bg.png")
    end_card = generate_vocabulary_end_card(vocab, end_bg, work_dir / "vocabulary_end_card.png")
    seg4 = work_dir / "stage4.mp4"
    render_end_card_video(end_card, seg4, duration=3.0)

    # 无损拼接四个独立片段
    concat_videos([seg1, seg2, seg3, seg4], work_dir / "concat_list.txt", final_output)

    print("\nSELECTED VOCABULARY")
    for item in vocab:
        print(f"{item['text']} — {item['zh_meaning']}")
    print(
        f"FIRST_PASS_END={last_word_end:.3f}s; FIRST_PASS={seg1.stat().st_size} bytes; "
        f"INTERLUDE={interlude_dur:.3f}s; REPLAY_TRIM={first_word_start:.3f}-{last_word_end:.3f}s; "
        f"VOCAB_RECAP=3.000s"
    )
    print(f"OUTPUT={final_output} SIZE={final_output.stat().st_size}")
    return final_output


def main() -> None:
    parser = argparse.ArgumentParser(description="渲染并无损拼接四阶段 WOD 学习视频。")
    parser.add_argument("--refresh-vocab", action="store_true", help="强制 Groq 重新挑选 10 个词汇")
    parser.add_argument(
        "--subtitle-json",
        default=None,
        help="可选：指定外部字幕 JSON（本地路径或 URL，兼容 episode_*_subtitle.json）",
    )
    parser.add_argument("--audio", type=Path, default=None, help="可选：自定义音频文件路径")
    parser.add_argument("--word", default=None, help="可选：手动指定当期主词条")
    args = parser.parse_args()

    words = None
    if args.subtitle_json:
        words = SubtitleJsonTranscriptSource(args.subtitle_json).load().words

    build_three_stage_video(
        words=words,
        headword=args.word,
        audio_path=args.audio,
        refresh_vocab=args.refresh_vocab,
    )


if __name__ == "__main__":
    main()
