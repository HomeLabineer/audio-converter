# Changelog

Every version lists what was **added**, **changed**, **fixed** or **removed**.

## 0.2.0 (unreleased)

Earlier versions crashed on every normal run. Please update.

### Added

- Writes WMA and OGG, and reads WAV
- A line at the end with how many files were converted, skipped, failed, or need a look
- `--version`

### Changed

- An original is only deleted or moved after its new file has been checked. If something looks wrong, it stays and the log says why
- Moved originals keep their folders. `original_locations.txt` now also lists where each one went
- ALAC files are saved as `.m4a`, the way players expect them
- Hidden files and folders with moved originals are left out
- `Ctrl`+`C` finishes the songs being converted, then stops
- `ffmpy` is no longer needed, and Python 3.10 or newer is

### Fixed

- The crash after "Found … files", and names such as `song.wm.mp3`
- Moving originals could replace one song with another of the same name
- `song.wma` and `song.flac` in one folder were both written to `song.mp3`, so one was lost
- WAV and ALAC output failed
- FLAC files with album art couldn't be converted to M4A
- A failed or stopped run could leave a broken file that later runs took for a finished one
- `--no-preserve-metadata` kept the tags, and tags from OGG and Opus files were lost
- Files that were skipped were logged as errors

### Removed

- APE as an output format. ffmpeg can only read it

## 0.1.2 (2023-11-05)

### Added

- Tags are kept. `--no-preserve-metadata` leaves them out

## 0.1.1 (2023-05-04)

### Added

- Several input formats at once, or `all`
- `--max-workers`

## 0.1.0 (2023-05-04)

### Added

- The first version
