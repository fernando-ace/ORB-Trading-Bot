"""Independent restricted-panel replay from a content-addressed public minute archive."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

ARCHIVE = Path("data/stocks_bars_1m.parquet")
PREFIX = ARCHIVE.with_suffix(".parquet.part")
SIZE = 10_927_267_185
SHA256 = "59bc5acc7d278680c9090c53b10de6d6add796ebf19586be3873f19e3e789d7b"
REV = "0c6f25f287918b1421c2572d2c9e2b75bd8959a9"
URL = f"https://huggingface.co/datasets/CryptoSpartan/stocks_bars_1m/resolve/{REV}/stocks_bars_1m.parquet"


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fetch() -> None:
    """Use immutable HTTP byte ranges, with a digest check before publication."""
    if ARCHIVE.exists():
        if ARCHIVE.stat().st_size != SIZE or sha256(ARCHIVE) != SHA256:
            raise ValueError("Local archive integrity check failed")
        return
    parts = Path("data/archive_parts")
    parts.mkdir(exist_ok=True, parents=True)
    prefix_size = PREFIX.stat().st_size if PREFIX.exists() else 0
    chunk = 64 * 1024**2
    offsets = list(range(prefix_size, SIZE, chunk))

    def part(start: int) -> Path:
        stop = min(start + chunk, SIZE)
        output = parts / f"{start}-{stop}"
        if output.exists() and output.stat().st_size == stop - start:
            return output
        for attempt in range(6):
            try:
                with requests.get(
                    URL,
                    headers={"Range": f"bytes={start}-{stop - 1}"},
                    stream=True,
                    timeout=(20, 90),
                ) as response:
                    response.raise_for_status()
                    expected = f"bytes {start}-{stop - 1}/{SIZE}"
                    if response.headers.get("Content-Range") != expected:
                        raise ValueError(
                            "Archive server did not honor exact byte range"
                        )
                    temp = output.with_suffix(".partial")
                    with temp.open("wb") as target:
                        for block in response.iter_content(1024**2):
                            target.write(block)
                    if temp.stat().st_size != stop - start:
                        raise IOError("Truncated archive range")
                    temp.replace(output)
                    return output
            except (requests.RequestException, OSError):
                if attempt == 5:
                    raise
                time.sleep(2**attempt)
        raise AssertionError("unreachable")

    with ThreadPoolExecutor(max_workers=12) as pool:
        files = list(pool.map(part, offsets))
    if PREFIX.exists() and PREFIX.stat().st_size != prefix_size:
        raise RuntimeError("Another downloader is modifying the archive prefix")
    with PREFIX.open("ab") as target:
        for file in files:
            with file.open("rb") as src:
                shutil.copyfileobj(src, target, length=8 * 1024**2)
    if PREFIX.stat().st_size != SIZE or sha256(PREFIX) != SHA256:
        raise ValueError("Archive integrity check failed")
    PREFIX.replace(ARCHIVE)
    for file in files:
        file.unlink()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["fetch"])
    args = p.parse_args()
    fetch()
