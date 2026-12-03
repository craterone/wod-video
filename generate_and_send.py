#!/usr/bin/env python3
"""Generate a Merriam-Webster WOD video, then send it to WeCom and Bilibili."""
from __future__ import annotations

import argparse
import sys

from run import DEFAULT_WOD_URL, run
from send_video import send_video
from upload_bilibili import upload as upload_bilibili


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate the WOD video, then publish it to WeCom and Bilibili."
    )
    parser.add_argument("--wod-url", default=DEFAULT_WOD_URL,
                        help="Merriam-Webster Word of the Day URL")
    parser.add_argument("--model", default="small",
                        choices=["tiny", "base", "small", "medium", "large"])
    parser.add_argument("--refresh-vocab", action="store_true",
                        help="Force Groq to select a fresh set of 10 words")
    args = parser.parse_args()

    video_path = run(
        model=args.model,
        refresh_vocab=args.refresh_vocab,
        wod_url=args.wod_url,
    )

    failures: list[str] = []
    print("\n========== SENDING TO WECOM ==========")
    try:
        send_video(video_path)
        print("WeCom delivery succeeded.")
    except Exception as exc:
        failures.append(f"WeCom: {type(exc).__name__}: {exc}")
        print(f"WeCom delivery FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)

    print("\n========== UPLOADING TO BILIBILI ==========")
    try:
        upload_bilibili(video_path)
        print("Bilibili publishing succeeded.")
    except Exception as exc:
        failures.append(f"Bilibili: {type(exc).__name__}: {exc}")
        print(f"Bilibili publishing FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)

    if failures:
        raise SystemExit("Publishing completed with errors: " + " | ".join(failures))
    print(f"\nAll done: generated and published {video_path.name}")


if __name__ == "__main__":
    main()
