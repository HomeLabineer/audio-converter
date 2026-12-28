# Audio Converter

Converts all the audio files in a folder and its subfolders from one format to another. I wrote it to turn a pile of old WMA files into something modern.

- **Reads** mp3, wma, flac, wav, m4a, ogg, aac, opus, ape and aiff
- **Writes** mp3, wma, flac, wav, m4a, alac, ogg, aac, opus and aiff
- Keeps the usual tags, and the album art where the format allows it
- Can delete the originals or move them away, but only after checking each new file
- Never replaces a file unless you ask it to

## Install

You need Python 3.10 or newer, and [ffmpeg](https://ffmpeg.org).

1. Install ffmpeg: `sudo apt install ffmpeg` on Debian and Ubuntu, or `brew install ffmpeg` on a Mac.
2. Get the script:

   ```bash
   git clone https://github.com/HomeLabineer/audio-converter.git
   cd audio-converter
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```

## Use

Convert every WMA file to MP3, and leave the originals where they are:

```bash
.venv/bin/python audio_converter.py -f /path/to/music
```

Several formats at once:

```bash
.venv/bin/python audio_converter.py -f /path/to/music -i wma flac -o m4a
```

Everything that isn't MP3 yet, with the originals moved to another folder:

```bash
.venv/bin/python audio_converter.py -f /path/to/music -i all -a move -w /path/to/originals
```

At the end you see how many files were converted, skipped, failed, or need a look. The details are in `audio_conversion.log`.

| Option | What it does | Default |
|---|---|---|
| `-f`, `--folder-path` | The folder with your music | required |
| `-i`, `--input-format` | One or more formats to convert, or `all` | `wma` |
| `-o`, `--output-format` | The format to convert to | `mp3` |
| `-q`, `--audio-quality` | `low`, `medium` or `high` | `high` |
| `-a`, `--action` | What happens to the originals: `none`, `move` or `remove` | `none` |
| `-w`, `--wma-destination` | Where `move` puts them | `audio_backup` |
| `--overwrite` | Replace files that already exist in the new format | off |
| `--no-preserve-metadata` | Leave out tags and album art | off |
| `--max-workers` | How many files to convert at once. Fewer keeps your computer responsive | one per CPU core |
| `-l`, `--log-file` | The log file | `audio_conversion.log` |
| `--log-level` | `debug`, `info`, `warning`, `error` or `critical` | `info` |

## Good to know

- **Try it with `none` or `move` first.** `remove` really deletes the originals.
- **An original stays** if ffmpeg found a problem in it, if the new file isn't the same length, or if something in it couldn't come along, such as a second picture, a second audio track or surround sound. The log says which ones to check. Some MP3 and `.aac` files don't say how long they are. If one of those is cut off, the script can't tell.
- **Songs that are still being copied or downloaded:** wait until they're done before you use `remove` or `move`.
- **Moved originals keep their folders,** so two albums can both have an `01.wma`. `original_locations.txt` lists where each one came from and where it went. A folder with that file in it is never converted.
- **Two files with the same name** in one folder, such as `song.wma` and `song.flac`, become `song (wma).mp3` and `song (flac).mp3`.
- **Quality can't go up.** A 128k file saved as 320k is bigger, not better. Going from one lossy format to another always loses a little.
- **FLAC and ALAC lose nothing** from normal 16-bit and 24-bit music. **WAV and AIFF are written as 16-bit,** so a 24-bit original loses some detail there.
- **Album art** is kept in mp3, flac, m4a, alac and aiff. The other formats lose it.
- **Some formats hold fewer tags.** wav only keeps the basics, m4a and alac drop unusual ones, and plain `.aac` files hold none. Use m4a instead.

## Help

Something wrong, or an idea? [Open an issue](https://github.com/HomeLabineer/audio-converter/issues), with the line from the log if there is one. Pull requests are welcome. To run the tests:

```bash
.venv/bin/pip install pytest pytest-xdist
.venv/bin/python -m pytest -n auto
```

If it saved you some time, you can [leave a tip on Ko-fi](https://ko-fi.com/homelabineer).

## Built with AI

The first version was written with help from ChatGPT-4. Claude wrote most of 0.2.0, directed by HomeLabineer.

## License

[MIT](LICENSE)
