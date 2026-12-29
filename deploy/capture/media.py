"""The pictures and the recording made fit to publish: only the chunks that draw a PNG, a GIF and an MP4 that carry nothing else."""

from __future__ import annotations

import shutil
import struct
import subprocess
import zlib
from pathlib import Path

#: The PNG chunks that draw the picture (`deploy/no-identity.py` refuses any other: text, a time, EXIF, a colour profile).
KEEP = (b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND")
SIGNATURE = b"\x89PNG\r\n\x1a\n"


def chunks(data: bytes):
    """`(kind, body)` for every chunk of a PNG."""
    assert data[:8] == SIGNATURE, "not a PNG"
    at = 8
    while at + 8 <= len(data):
        size, kind = struct.unpack(">I4s", data[at:at + 8])
        yield kind, data[at + 8:at + 8 + size]
        at += 12 + size


def chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def strip(data: bytes) -> bytes:
    """The same picture with only `KEEP` and its pixels recompressed at the best level, in one IDAT; pixels and size unchanged."""
    kept = [(kind, body) for kind, body in chunks(data) if kind in KEEP]
    pixels = zlib.decompress(b"".join(body for kind, body in kept if kind == b"IDAT"))
    out = [SIGNATURE]
    for kind, body in kept:
        if kind == b"IDAT":
            continue
        if kind == b"IEND":
            out.append(chunk(b"IDAT", zlib.compress(pixels, 9)))
        out.append(chunk(kind, body))
    return b"".join(out)


def publish_pictures(raw: Path, into: Path) -> int:
    """Every `<name>.png` of `raw`, stripped, as `into/<name>.png`; how many. Pictures this run did not take are kept: a
    `--only` run replaces its own and leaves the rest that the docs show."""
    into.mkdir(parents=True, exist_ok=True)
    found = sorted(raw.glob("*.png"))
    for picture in found:
        (into / picture.name).write_bytes(strip(picture.read_bytes()))
    return len(found)


#: Seconds cut from the head of the take: the browser's first frames are a blank page before the console has drawn.
TRIM_START = 0.8


def publish_demo(recording: Path, into: Path) -> float:
    """The recording as `into/demo.gif` and `into/demo.mp4`; its length in seconds."""
    into.mkdir(parents=True, exist_ok=True)
    ffmpeg = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    seconds = _length(recording, ffmpeg) - TRIM_START
    gif, mp4 = into / "demo.gif", into / "demo.mp4"
    bare = ["-map_metadata", "-1", "-fflags", "+bitexact"]
    scale = "scale=1000:-2:flags=lanczos"
    subprocess.run([ffmpeg, "-v", "error", "-y", "-ss", str(TRIM_START), "-i", str(recording), "-an", *bare, "-c:v", "libx264", "-preset", "slow", "-crf", "26",
                    "-pix_fmt", "yuv420p", "-flags:v", "+bitexact", "-vf", scale, "-movflags", "+faststart", str(mp4)],
                   check=True, timeout=600)
    subprocess.run([ffmpeg, "-v", "error", "-y", "-ss", str(TRIM_START), "-i", str(recording), "-an", *bare,
                    "-vf", f"fps=10,{scale},split[a][b];[a]palettegen=max_colors=96:stats_mode=diff[p];[b][p]paletteuse=dither=none:diff_mode=rectangle",
                    "-loop", "0", str(gif)], check=True, timeout=600)
    return seconds


def _length(recording: Path, ffmpeg: str) -> float:
    probe = shutil.which("ffprobe") or str(Path(ffmpeg).with_name("ffprobe"))
    said = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(recording)],
                          capture_output=True, text=True, check=True, timeout=60).stdout.strip()
    return float(said)
