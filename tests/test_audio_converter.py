"""Runs the real thing on short made-up sounds. Needs ffmpeg."""

import errno
import json
import os
import signal
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import audio_converter as ac


def ffmpeg(*arguments: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *arguments], check=True)


def sound(path: Path, title: str = "", seconds: float = 2, cover: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ["-metadata", f"title={title}"] if title else []
    if not cover:
        ffmpeg("-f", "lavfi", "-i", f"sine=440:d={seconds}", *tags, str(path))
        return path
    # In steps: some ffmpeg versions stop the sound as soon as the one picture is written
    plain, picture = path.with_name(f"plain-{path.name}"), path.with_name(f"{path.stem}.png")
    ffmpeg("-f", "lavfi", "-i", f"sine=440:d={seconds}", *tags, str(plain))
    ffmpeg("-f", "lavfi", "-i", "color=red:s=64x64:d=0.1", "-frames:v", "1", str(picture))
    ffmpeg("-i", str(plain), "-i", str(picture), "-map", "0", "-map", "1", "-c", "copy", "-disposition:v", "attached_pic", str(path))
    plain.unlink()
    picture.unlink()
    return path


def info(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)], check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


def title(path: Path) -> str | None:
    data = info(path)
    tags = {**data["streams"][0].get("tags", {}), **data["format"].get("tags", {})}
    return {k.lower(): v for k, v in tags.items()}.get("title")


def has_cover(path: Path) -> bool:
    return any(s["codec_type"] == "video" for s in info(path)["streams"])


def names(folder: Path) -> list[str]:
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())


@pytest.fixture
def music(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "music").mkdir()
    monkeypatch.chdir(tmp_path)  # the log and the backup folder land here
    return tmp_path / "music"


def convert(music: Path, *options: str) -> int:
    return ac.main(["-f", str(music), *options])


def log() -> str:
    return Path("audio_conversion.log").read_text()


def test_the_defaults_work_and_names_stay_right(music: Path) -> None:
    sound(music / "A" / "01.wma", "One")
    sound(music / "Mr. Smith.WMA", "Two")
    sound(music / "other.flac")
    assert convert(music) == 0
    assert names(music) == ["A/01.mp3", "A/01.wma", "Mr. Smith.WMA", "Mr. Smith.mp3", "other.flac"]
    assert title(music / "A" / "01.mp3") == "One"


@pytest.mark.parametrize("name", list(ac.OUTPUTS))
def test_every_output_format(music: Path, name: str) -> None:
    sound(music / ("s.flac" if name != "flac" else "s.wav"), "Song")
    assert convert(music, "-i", "flac", "wav", "-o", name) == 0
    target = music / f"s.{ac.OUTPUTS[name].extension}"
    assert info(target)["streams"][0]["codec_name"] in (ac.OUTPUTS[name].codec, name, "vorbis", "opus")
    assert name == "aac" or title(target) == "Song"  # plain .aac can't hold tags


@pytest.mark.parametrize("kind", ["ogg", "opus", "wma", "m4a", "flac", "aiff"])
def test_tags_kept_or_left_out(music: Path, kind: str) -> None:
    if kind == "aiff":
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=2", "-metadata", "title=Song", "-write_id3v2", "1", str(music / "s.aif")], check=True)
    else:
        sound(music / f"s.{kind}", "Song")
    assert convert(music, "-i", kind) == 0
    assert title(music / "s.mp3") == "Song"
    assert convert(music, "-i", kind, "--overwrite", "--no-preserve-metadata") == 0
    assert title(music / "s.mp3") is None


@pytest.mark.parametrize(("name", "kept"), [("mp3", True), ("m4a", True), ("alac", True), ("aiff", True), ("opus", False), ("ogg", False), ("wav", False)])
def test_album_art(music: Path, name: str, kept: bool) -> None:
    sound(music / "s.flac", cover=True)
    assert convert(music, "-i", "flac", "-o", name) == 0
    assert has_cover(music / f"s.{ac.OUTPUTS[name].extension}") is kept


def test_art_that_cant_be_copied_doesnt_stop_the_music(music: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sound(music / "s.flac", cover=True)
    real = ac.ffmpeg_command

    def broken(source: Path, target: Path, output: ac.Output, quality: str, keep_tags: bool, cover: bool) -> list[str]:
        command = real(source, target, output, quality, keep_tags, cover)
        return [*command[:-1], "-c:v", "no-such-codec", command[-1]] if cover else command

    monkeypatch.setattr(ac, "ffmpeg_command", broken)
    assert convert(music, "-i", "flac", "-a", "remove") == 1
    assert names(music) == ["s.flac", "s.mp3"]  # the original still has the picture
    assert not has_cover(music / "s.mp3") and "album art couldn't be copied" in log()


def test_moving_keeps_the_album_folders(music: Path) -> None:
    for album in ("A", "B"):
        sound(music / album / "01.wma", album)
    assert convert(music, "-a", "move") == 0
    backup = Path("audio_backup")
    assert names(backup) == ["A/01.wma", "B/01.wma", "original_locations.txt"]
    assert [title(backup / a / "01.wma") for a in "AB"] == ["A", "B"]
    lines = (backup / "original_locations.txt").read_text().splitlines()
    assert sorted(lines) == [f"{music / a / '01.wma'}\t{backup.resolve() / a / '01.wma'}" for a in "AB"]


def test_moving_never_replaces_an_earlier_original(music: Path) -> None:
    for name in ("First", "Second"):
        sound(music / "01.wma", name)
        assert convert(music, "-a", "move", "--overwrite") == 0
    assert title(Path("audio_backup/01.wma")) == "First" and title(Path("audio_backup/01 (2).wma")) == "Second"


def test_the_backup_folder_isnt_converted(music: Path) -> None:
    sound(music / "a.wma")
    backup = music / "old"
    for _ in range(2):
        assert convert(music, "-i", "all", "-a", "move", "-w", str(backup)) == 0
    assert names(music) == ["a.mp3", "old/a.wma", "old/original_locations.txt"]


def test_two_songs_with_one_name_both_survive(music: Path) -> None:
    sound(music / "s.wma", "FromWma")
    sound(music / "s.flac", "FromFlac")
    assert convert(music, "-i", "wma", "flac", "-a", "remove") == 0
    assert names(music) == ["s (flac).mp3", "s (wma).mp3"]
    assert title(music / "s (flac).mp3") == "FromFlac" and title(music / "s (wma).mp3") == "FromWma"


def test_names_that_only_differ_in_case_are_left_alone(tmp_path: Path) -> None:
    sources = [tmp_path / "Song.wma", tmp_path / "song.wma", tmp_path / "x.wma"]
    jobs, unclear = ac.plan(sources, ac.OUTPUTS["mp3"])
    assert [j.source.name for j in jobs] == ["x.wma"] and unclear == sources[:2]


def test_a_damaged_original_is_kept(music: Path) -> None:
    whole = sound(music / "s.flac", seconds=20).read_bytes()
    (music / "s.flac").write_bytes(whole[: len(whole) // 2])
    assert convert(music, "-i", "flac", "-a", "remove") == 1
    assert (music / "s.flac").exists() and "check it" in log()


def test_a_shorter_result_keeps_the_original() -> None:
    assert ac.what_is_wrong(ac.Probe(200), ac.Probe(150), "")
    assert ac.what_is_wrong(ac.Probe(None), ac.Probe(150), "")
    assert ac.what_is_wrong(ac.Probe(200), ac.Probe(200.2), "") == ""


@pytest.mark.parametrize("action", ["none", "remove", "move"])
def test_a_file_that_isnt_audio_leaves_nothing_behind(music: Path, action: str) -> None:
    (music / "bad.wma").write_text("not audio")
    assert convert(music, "-a", action) == 1
    assert names(music) == ["bad.wma"] and "Failed to convert" in log()


def test_a_failed_overwrite_keeps_what_was_there(music: Path) -> None:
    (music / "s.wma").write_text("not audio")
    before = sound(music / "s.mp3", "Mine").read_bytes()
    assert convert(music, "--overwrite") == 1
    assert (music / "s.mp3").read_bytes() == before


def test_existing_files_are_skipped_with_a_reason(music: Path) -> None:
    sound(music / "s.wma", "New")
    sound(music / "s.mp3", "Mine")
    assert convert(music, "-a", "remove") == 0
    assert title(music / "s.mp3") == "Mine" and (music / "s.wma").exists()
    assert "INFO - Skipped" in log() and "s.mp3 already exists" in log() and "ERROR" not in log()
    assert convert(music, "--overwrite") == 0
    assert title(music / "s.mp3") == "New"


def test_all_leaves_out_the_output_format(music: Path) -> None:
    sound(music / "a.m4a")
    sound(music / "b.ogg")
    assert convert(music, "-i", "all", "-o", "alac", "-a", "remove") == 0
    assert names(music) == ["a.m4a", "b.m4a"]


@pytest.mark.parametrize("name", ["it's \"odd\" & $HOME.wma", "-dash.wma", "naïve – 日本.wma", "100% a:b.wma"])
def test_odd_names(music: Path, name: str) -> None:
    if os.name == "nt":
        pytest.skip("not allowed on Windows")
    sound(music / name)
    assert convert(music, "-a", "remove") == 0
    assert names(music) == [name.replace(".wma", ".mp3")]


def test_hidden_files_are_ignored(music: Path) -> None:
    (music / "._song.wma").write_text("macOS leaves these behind")
    assert convert(music) == 0
    assert names(music) == ["._song.wma"]


@pytest.mark.parametrize("options", [
    ["-i", "m4a", "-o", "m4a"], ["-i", "m4a", "-o", "alac"], ["-o", "ape"], ["--max-workers", "0"], ["-a", "move", "-w", "music"], ["-a", "move", "-w", "."],
])
def test_settings_that_make_no_sense(music: Path, options: list[str]) -> None:
    sound(music / "s.wma")
    with pytest.raises(SystemExit) as e:
        convert(music, *options)
    assert e.value.code == 2 and names(music) == ["s.wma"]


def test_missing_folder_or_ffmpeg(music: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        convert(music / "nope")
    monkeypatch.setattr(ac.shutil, "which", lambda tool: None)
    with pytest.raises(SystemExit):
        convert(music)
    assert "Install ffmpeg first" in capsys.readouterr().err


@pytest.mark.parametrize(("make", "output", "reason"), [
    (["-f", "lavfi", "-i", "sine=440:d=2", "-f", "lavfi", "-i", "sine=880:d=2", "-map", "0", "-map", "1", "s.m4a"], "flac", "audio tracks"),
    (["-f", "lavfi", "-i", "anullsrc=cl=5.1:d=2", "-t", "2", "s.m4a"], "mp3", "6 channels to 2"),
])
def test_an_original_with_more_in_it_is_kept(music: Path, monkeypatch: pytest.MonkeyPatch, make: list[str], output: str, reason: str) -> None:
    ffmpeg(*make[:-1], str(music / make[-1]))
    assert convert(music, "-i", "m4a", "-o", output, "-a", "remove") == 1
    assert (music / "s.m4a").exists() and reason in log()


def test_an_earlier_backup_folder_is_never_converted(music: Path) -> None:
    sound(music / "A" / "a.flac")
    assert convert(music, "-i", "flac", "-a", "move", "-w", str(music / "old")) == 0
    assert convert(music, "-i", "all", "-a", "remove") == 0  # another run that doesn't know about it
    assert names(music) == ["A/a.mp3", "old/A/a.flac", "old/original_locations.txt"]


@pytest.mark.parametrize("action", ["remove", "move"])
def test_an_original_that_changes_meanwhile_is_kept(music: Path, monkeypatch: pytest.MonkeyPatch, action: str) -> None:
    source = sound(music / "s.wma")
    real = ac.save_to_disk

    def still_copying(path: Path) -> None:
        real(path)
        with open(source, "ab") as f:
            f.write(b"more")

    monkeypatch.setattr(ac, "save_to_disk", still_copying)
    assert convert(music, "-a", action) == 1
    assert source.exists() and "changed in the meantime" in log()


def test_an_original_that_disappears_doesnt_stop_the_run(music: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("a", "b"):
        sound(music / f"{name}.wma")
    real = ac.save_to_disk

    def gone(path: Path) -> None:
        real(path)
        (music / "a.wma").unlink(missing_ok=True)

    monkeypatch.setattr(ac, "save_to_disk", gone)
    assert convert(music, "--max-workers", "1") == 1
    assert names(music) == ["a.mp3", "b.mp3", "b.wma"]


def test_overwrite_never_puts_a_bad_file_over_a_good_one(music: Path) -> None:
    whole = sound(music / "s.flac", seconds=20).read_bytes()
    (music / "s.flac").write_bytes(whole[: len(whole) // 2])
    good = sound(music / "s.mp3", "Good", seconds=20).read_bytes()
    assert convert(music, "-i", "flac", "--overwrite", "-a", "remove") == 1
    assert (music / "s.mp3").read_bytes() == good and (music / "s.flac").exists()


def test_a_file_that_appears_meanwhile_isnt_replaced(music: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sound(music / "s.wma")
    real = ac.run

    def run(command: list[str]) -> "subprocess.CompletedProcess[str]":
        if command[0] == "ffmpeg":
            (music / "s.mp3").write_text("mine")
        return real(command)

    monkeypatch.setattr(ac, "run", run)
    assert convert(music, "-a", "remove") == 0
    assert (music / "s.mp3").read_text() == "mine" and (music / "s.wma").exists()


def test_two_runs_at_once(music: Path) -> None:
    for n in range(4):
        sound(music / f"{n}.flac", seconds=20)
    command = [sys.executable, ac.__file__, "-f", str(music), "-i", "flac", "-l"]
    runs = [subprocess.Popen([*command, f"{q}.log", "-q", q], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for q in ("low", "high")]
    assert [r.wait(60) for r in runs] == [0, 0]
    assert names(music) == sorted([f"{n}.flac" for n in range(4)] + [f"{n}.mp3" for n in range(4)])
    assert all(abs(float(info(music / f"{n}.mp3")["format"]["duration"]) - 20) < 1 for n in range(4))


def test_both_ways_to_write_an_accent_are_one_name(tmp_path: Path) -> None:
    sources = [tmp_path / unicodedata.normalize(form, f"café.{kind}") for form, kind in (("NFC", "wma"), ("NFD", "flac"))]
    jobs, _ = ac.plan(sources, ac.OUTPUTS["mp3"])
    assert [j.target.name.split(" ")[1] for j in jobs] == ["(wma).mp3", "(flac).mp3"]


def test_a_very_long_name_doesnt_stop_the_run(music: Path) -> None:
    sound(music / "short.wma")
    (music / ("x" * 250 + ".wma")).write_bytes((music / "short.wma").read_bytes())
    assert convert(music, "-a", "remove") == 0
    assert names(music) == ["short.mp3", "x" * 250 + ".mp3"]


def test_a_full_backup_disk_leaves_no_piece_behind(music: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sound(music / "s.wma")

    def full(source: str, destination: str) -> None:
        Path(destination).write_bytes(b"half")
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(ac.shutil, "move", full)
    assert convert(music, "-a", "move") == 1
    assert (music / "s.wma").exists() and names(Path("audio_backup")) == ["original_locations.txt"]


@pytest.mark.skipif(os.name == "nt", reason="Ctrl+C works differently there")
def test_ctrl_c_finishes_what_it_started(music: Path) -> None:
    for n in range(6):
        sound(music / f"{n}.flac", seconds=400, cover=True)
    run = subprocess.Popen([sys.executable, ac.__file__, "-f", str(music), "-i", "flac", "-o", "m4a", "-a", "remove", "--max-workers", "2"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    until = time.monotonic() + 20
    while not list(music.glob(".converting-*")) and time.monotonic() < until:
        time.sleep(0.02)
    os.killpg(run.pid, signal.SIGINT)  # as a terminal does: to the whole group
    assert run.wait(60) == 130
    left = names(music)
    assert len(left) == 6 and len({n.split(".")[0] for n in left}) == 6  # every song once: the original or its new file
    assert any(n.endswith(".flac") for n in left)
    assert all(has_cover(music / n) for n in left)


def test_files_that_dont_say_how_long_they_are(music: Path) -> None:
    # Loud, then silent: the length ffprobe guesses from the first part is far off
    ffmpeg("-f", "lavfi", "-i", "anoisesrc=d=20", "-f", "lavfi", "-i", "anullsrc=d=100", "-filter_complex", "[0][1]concat=n=2:v=0:a=1",
           "-t", "120", "-q:a", "2", "-write_xing", "0", str(music / "s.mp3"))
    assert abs(float(info(music / "s.mp3")["format"]["duration"]) - 120) > 10
    assert convert(music, "-i", "mp3", "-o", "aac", "-a", "remove") == 0
    assert names(music) == ["s.aac"]
