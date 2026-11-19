#!/usr/bin/env python3
"""Generate a Merriam-Webster WOD learning video and send it to WeCom."""
from __future__ import annotations

import argparse

from run import DEFAULT_WOD_URL, run
from send_video import send_video


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate the WOD video, then upload and send it to the WeCom group."
    )
    parser.add_argument("--wod-url", default=DEFAULT_WOD_URL,
                        help="Merriam-Webster Word of the Day URL")
    parser.add_argument("--model", default="small",
                        choices=["tiny", "base", "small", "medium", "large"])
    parser.add_argument("--refresh-vocab", action="store_true",
                        help="Force Gemini to select a fresh set of 10 words")
    args = parser.parse_args()

    video_path = run(
        model=args.model,
        refresh_vocab=args.refresh_vocab,
        wod_url=args.wod_url,
    )
    print("\n========== SENDING VIDEO ==========")
    send_video(video_path)
    print(f"\nAll done: generated and sent {video_path.name}")


if __name__ == "__main__":
    main()
