#!/usr/bin/env python3
"""Convert the audio files in a folder and its subfolders from one format to another.

Copyright (C) 2023 HomeLabineer. MIT License, see LICENSE.

    python3 audio_converter.py -f /path/to/music -i wma flac -o mp3

An original is only deleted or moved after its new file has been checked, and no file is
ever replaced unless you ask for it with --overwrite.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import unicodedata
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from tqdm import tqdm

__version__ = "0.2.0"

log = logging.getLogger("audio_converter")


@dataclass(frozen=True)
class Output:
    """How to write one format."""

    extension: str
    codec: str
    quality: dict[str, list[str]]
    cover: bool = False  # ffmpeg can store album art in it
    extra: tuple[str, ...] = ()


def same(*options: str) -> dict[str, list[str]]:
    return {level: list(options) for level in ("low", "medium", "high")}


def bitrate(low: str, medium: str, high: str) -> dict[str, list[str]]:
    return {"low": ["-b:a", low], "medium": ["-b:a", medium], "high": ["-b:a", high]}


OUTPUTS = {
    "mp3": Output("mp3", "libmp3lame", {"low": ["-q:a", "5"], "medium": ["-q:a", "2"], "high": ["-b:a", "320k"]}, cover=True),
    "wma": Output("wma", "wmav2", bitrate("64k", "128k", "192k")),
    "flac": Output("flac", "flac", {"low": ["-compression_level", "1"], "medium": ["-compression_level", "5"],
                                    "high": ["-compression_level", "8"]}, cover=True),
    "wav": Output("wav", "pcm_s16le", same()),
    "m4a": Output("m4a", "aac", bitrate("64k", "128k", "256k"), cover=True),
    "ogg": Output("ogg", "libvorbis", {"low": ["-q:a", "3"], "medium": ["-q:a", "5"], "high": ["-q:a", "7"]}),
    "aac": Output("aac", "aac", bitrate("64k", "128k", "256k")),
    "alac": Output("m4a", "alac", same(), cover=True),  # ALAC is kept in .m4a files
    "opus": Output("opus", "libopus", bitrate("64k", "128k", "192k")),
    "aiff": Output("aiff", "pcm_s16be", same(), cover=True, extra=("-write_id3v2", "1")),
}

# Input format -> file extensions. ffmpeg can read APE but not write it.
INPUTS: dict[str, tuple[str, ...]] = {name: (name,) for name in ("mp3", "wma", "flac", "wav", "m4a", "ogg", "aac", "opus", "ape")}
INPUTS["aiff"] = ("aiff", "aif")

# Lists where moved originals came from. A folder with this file in it is never converted
MOVED_LIST = "original_locations.txt"

# These keep their tags with the audio track instead of the file
TAGS_ON_TRACK = {"ogg", "opus"}


@dataclass(frozen=True)
class Job:
    source: Path
    target: Path


@dataclass(frozen=True)
class Result:
    """What happened to one file: "converted", "skipped", "check" (converted, but look at it) or "failed"."""

    job: Job
    status: str
    reason: str = ""
    stamp: tuple[int, int] | None = None  # the original's size and time when it was read


@dataclass(frozen=True)
class Probe:
    seconds: float | None
    covers: int = 0
    tracks: int = 1
    channels: int = 0


# finding files ------------------------------------------------------------------


def extension(path: Path) -> str:
    return path.suffix.lower().lstrip(".")


def find_audio_files(folder: Path, extensions: set[str], leave_out: Path | None = None) -> list[Path]:
    """Files with these extensions, without hidden ones and without any folder of moved originals."""
    found = []
    for root, folders, files in os.walk(folder):
        here = Path(root)
        folders[:] = sorted(name for name in folders if here / name != leave_out and not (here / name / MOVED_LIST).exists())
        found += [here / name for name in sorted(files) if not name.startswith(".") and extension(Path(name)) in extensions]
    return found


def plan(sources: list[Path], output: Output) -> tuple[list[Job], list[Path]]:
    """Gives every source its own target. song.wma and song.flac side by side become "song (wma).mp3"
    and "song (flac).mp3". Returns the jobs, and the sources that still can't be told apart."""

    def key(path: Path) -> str:
        # Windows and macOS see Song.mp3 and song.mp3 as one file, and macOS both ways to write an accent
        return unicodedata.normalize("NFC", str(path)).casefold()

    jobs = [Job(s, s.with_suffix(f".{output.extension}")) for s in sources]
    shared = Counter(key(j.target) for j in jobs)
    jobs = [j if shared[key(j.target)] == 1
            else Job(j.source, j.source.with_name(f"{j.source.stem} ({extension(j.source)}).{output.extension}")) for j in jobs]
    shared = Counter(key(j.target) for j in jobs)
    return [j for j in jobs if shared[key(j.target)] == 1], [j.source for j in jobs if shared[key(j.target)] > 1]


# converting ---------------------------------------------------------------------


def run(command: list[str]) -> subprocess.CompletedProcess[str]:
    # In a group of its own, so Ctrl+C stops this script and not the conversion halfway through
    return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                          start_new_session=True, creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))


def measure(path: Path) -> float | None:
    """The real length, by playing the whole file at full speed."""
    done = run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "null", "-progress", "pipe:1", "-"])
    found = re.findall(r"^out_time_us=(\d+)", done.stdout, re.M)
    return int(found[-1]) / 1_000_000 if found else None


def probe(path: Path) -> Probe:
    done = run(["ffprobe", "-v", "warning", "-show_entries", "format=duration:stream=codec_type,channels:stream_disposition=attached_pic",
                "-of", "json", str(path)])
    try:
        data = json.loads(done.stdout or "{}")
    except ValueError:
        data = {}
    try:
        seconds = float(data["format"]["duration"])
    except (KeyError, TypeError, ValueError):
        seconds = None
    if "Estimating duration" in done.stderr:  # many MP3 and all .aac files don't say how long they are
        seconds = measure(path)
    streams = data.get("streams", [])
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    covers = sum(1 for s in streams if s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic"))
    return Probe(seconds, covers, len(audio), int(audio[0].get("channels", 0)) if audio else 0)


def ffmpeg_command(source: Path, target: Path, output: Output, quality: str, keep_tags: bool, cover: bool) -> list[str]:
    command = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(source), "-map", "0:a:0"]
    if cover:
        command += ["-map", "0:v:0", "-c:v", "copy", "-disposition:v:0", "attached_pic"]
    command += ["-c:a", output.codec, *output.quality[quality], *output.extra]
    if not keep_tags:
        command += ["-map_metadata", "-1", "-map_metadata:s:a", "-1", "-map_chapters", "-1"]
    elif extension(source) in TAGS_ON_TRACK:
        command += ["-map_metadata", "0:s:a:0"]
    else:
        command += ["-map_metadata", "0"]
    return [*command, str(target)]


def first_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[0] if lines else "no reason given"


def what_is_wrong(before: Probe, after: Probe, errors: str) -> str:
    """Why the original should be kept, or "" when the new file can stand in for it."""
    if errors.strip():
        return f"ffmpeg found a problem in the original: {first_line(errors)}"
    if before.seconds is None or after.seconds is None:
        return "its length couldn't be checked"
    if abs(before.seconds - after.seconds) > max(1.0, before.seconds * 0.01):
        return f"the original is {before.seconds:.0f} s long, the new file {after.seconds:.0f} s"
    if before.tracks > 1:
        return f"only the first of its {before.tracks} audio tracks was converted"
    if after.channels < before.channels:
        return f"it went from {before.channels} channels to {after.channels}"
    return ""


def convert(job: Job, output: Output, quality: str, overwrite: bool, keep_tags: bool) -> Result:
    # Written under another name first, so a stopped or failed run never leaves half a file behind.
    # The name is unique, so two runs at once don't write to the same file
    partial = job.target.with_name(f".converting-{uuid.uuid4().hex}.{output.extension}")
    try:
        if job.target.exists() and not overwrite:
            return Result(job, "skipped", f"{job.target.name} already exists")
        stamp = stamp_of(job.source)
        before = probe(job.source)
        want_cover = before.covers > 0 and output.cover and keep_tags
        done = run(ffmpeg_command(job.source, partial, output, quality, keep_tags, want_cover))
        problem = f"only the first of its {before.covers} pictures was kept" if want_cover and before.covers > 1 else ""
        if done.returncode != 0 and want_cover:  # some kinds of picture can't be copied
            done = run(ffmpeg_command(job.source, partial, output, quality, keep_tags, cover=False))
            problem = "its album art couldn't be copied"
        if done.returncode != 0:
            return Result(job, "failed", first_line(done.stderr))
        after = probe(partial)
        if not after.seconds:
            return Result(job, "failed", "the new file has no sound in it")
        problem = what_is_wrong(before, after, done.stderr) or problem
        if job.target.exists():
            if not overwrite:
                return Result(job, "skipped", f"{job.target.name} appeared in the meantime")
            if problem:
                return Result(job, "failed", f"{problem}. {job.target.name} was already there and wasn't replaced")
        save_to_disk(partial)
        os.replace(partial, job.target)
        return Result(job, "check" if problem else "converted", problem, stamp)
    except OSError as e:
        return Result(job, "failed", str(e))
    finally:
        partial.unlink(missing_ok=True)


def stamp_of(path: Path) -> tuple[int, int]:
    found = path.stat()
    return found.st_size, found.st_mtime_ns


def save_to_disk(path: Path) -> None:
    """Makes sure the new file survives a power cut before its original goes."""
    with open(path, "r+b") as f:
        os.fsync(f.fileno())


# originals ------------------------------------------------------------------------


def claim_name(path: Path) -> Path:
    """Reserves the path with an empty file, or "name (2).ext" and so on when it's taken."""
    candidate, n = path, 2
    while True:
        try:
            candidate.open("x").close()
            return candidate
        except FileExistsError:
            candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
            n += 1


def move_original(source: Path, folder: Path, backup: Path) -> Path:
    """Moves it into the backup folder, in the same subfolder it came from."""
    wanted = backup / source.relative_to(folder)
    wanted.parent.mkdir(parents=True, exist_ok=True)
    # Written first: it also keeps later runs from converting this folder
    moved_list = open(backup / MOVED_LIST, "a", encoding="utf-8", errors="surrogateescape")
    with moved_list:
        destination = claim_name(wanted)
        try:
            shutil.move(str(source), str(destination))
        except BaseException:
            if source.exists():
                destination.unlink(missing_ok=True)  # half a copy, for example when that disk is full
            raise
        moved_list.write(f"{source}\t{destination}\n")
    return destination


def finish(result: Result, action: str, folder: Path, backup: Path) -> str:
    """Logs one result, and deletes or moves the original if that's safe. Returns the final status."""
    source, target = result.job.source, result.job.target
    if result.status == "skipped":
        log.info("Skipped %s: %s", source, result.reason)
    elif result.status == "failed":
        log.error("Failed to convert %s: %s", source, result.reason)
    elif result.status == "check":
        log.warning("Converted %s to %s, but check it: %s. The original was kept", source, target, result.reason)
    else:
        try:
            if stamp_of(source) != result.stamp:
                log.warning("Converted %s to %s, but check it: the original changed in the meantime. It was kept", source, target)
                return "check"
            log.info("Converted %s (%d bytes) to %s (%d bytes)", source, source.stat().st_size, target, target.stat().st_size)
            if action == "remove":
                source.unlink()
                log.info("Deleted the original %s", source)
            elif action == "move":
                log.info("Moved the original %s to %s", source, move_original(source, folder, backup))
        except OSError as e:
            log.error("Converted %s, but something went wrong with the original: %s", source, e)
            return "check"
    return result.status


# command line -----------------------------------------------------------------------


def workers(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("needs to be 1 or more")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Convert the audio files in a folder and its subfolders.")
    parser.add_argument("-f", "--folder-path", required=True, type=Path, help="folder with the audio files")
    parser.add_argument("-i", "--input-format", nargs="+", default=["wma"], choices=[*INPUTS, "all"], metavar="FORMAT",
                        help=f"formats to convert: {', '.join(INPUTS)}, or all (default: wma)")
    parser.add_argument("-o", "--output-format", default="mp3", choices=list(OUTPUTS), metavar="FORMAT",
                        help=f"format to convert to: {', '.join(OUTPUTS)} (default: mp3)")
    parser.add_argument("-q", "--audio-quality", default="high", choices=["low", "medium", "high"], help="default: high")
    parser.add_argument("-a", "--action", default="none", choices=["none", "remove", "move"],
                        help="what to do with an original once its new file has been checked (default: none)")
    parser.add_argument("-w", "--wma-destination", default=Path("audio_backup"), type=Path, metavar="FOLDER",
                        help="where --action move puts the originals (default: audio_backup)")
    parser.add_argument("--overwrite", action="store_true", help="replace files that already exist in the new format")
    parser.add_argument("--no-preserve-metadata", action="store_false", dest="preserve_metadata",
                        help="leave out tags and album art")
    parser.add_argument("--max-workers", default=os.cpu_count() or 1, type=workers, metavar="N",
                        help="files to convert at the same time (default: one per CPU core)")
    parser.add_argument("-l", "--log-file", default="audio_conversion.log", help="default: audio_conversion.log")
    parser.add_argument("--log-level", default="info", type=str.lower, choices=["debug", "info", "warning", "error", "critical"],
                        help="default: info")
    parser.add_argument("--version", action="version", version=__version__)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    folder, backup = args.folder_path.resolve(), args.wma_destination.resolve()
    output = OUTPUTS[args.output_format]

    missing = [tool for tool in ("ffmpeg", "ffprobe") if shutil.which(tool) is None]
    if missing:
        parser.error(f"{' and '.join(missing)} not found. Install ffmpeg first")
    if not folder.is_dir():
        parser.error(f"{args.folder_path} isn't a folder")
    if args.action == "move" and folder.is_relative_to(backup):
        parser.error("the folder for the originals can't be the music folder, or a folder above it")

    names = list(INPUTS) if "all" in args.input_format else args.input_format
    extensions = {e for name in names for e in INPUTS[name]} - {output.extension}
    if not extensions:
        parser.error(f"the files are already .{output.extension}, so there's nothing to convert")

    handler = logging.FileHandler(args.log_file, encoding="utf-8", errors="backslashreplace")
    handler.setFormatter(logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))
    log.addHandler(handler)
    log.setLevel(args.log_level.upper())
    try:
        return convert_all(args, folder, backup, output, extensions)
    finally:
        log.removeHandler(handler)
        handler.close()


def convert_all(args: argparse.Namespace, folder: Path, backup: Path, output: Output, extensions: set[str]) -> int:
    sources = find_audio_files(folder, extensions, leave_out=backup)
    log.info("Found %d files to convert to %s in %s", len(sources), args.output_format, folder)
    if not sources:
        print(f"No {', '.join(sorted(extensions))} files found in {folder}")
        return 0

    jobs, unclear = plan(sources, output)
    counts: Counter[str] = Counter(failed=len(unclear))
    for source in unclear:
        log.error("Skipped %s: another file next to it would get the same new name", source)

    with ThreadPoolExecutor(max_workers=args.max_workers) as pool:
        running = {pool.submit(convert, job, output, args.audio_quality, args.overwrite, args.preserve_metadata) for job in jobs}
        try:
            for done in tqdm(as_completed(running), total=len(jobs), desc="Converting", unit="file"):
                running.discard(done)
                counts[finish(done.result(), args.action, folder, backup)] += 1
        except KeyboardInterrupt:
            print("\nStopping. Files that are being converted now are finished first.", file=sys.stderr)
            pool.shutdown(wait=True, cancel_futures=True)
            for done in running:
                if not done.cancelled():
                    counts[finish(done.result(), args.action, folder, backup)] += 1
            log.info("Stopped before the end")
            print("Stopped. Run it again to do the rest.", file=sys.stderr)
            return 130

    summary = f"{counts['converted']} converted, {counts['skipped']} skipped, {counts['check']} to check, {counts['failed']} failed"
    log.info("Finished: %s", summary)
    print(f"{summary}. Details are in {args.log_file}")
    return 1 if counts["failed"] or counts["check"] else 0


if __name__ == "__main__":
    sys.exit(main())
