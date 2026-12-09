"""TEP DEXPI process model: fetch into data/raw (local cross-check only, never committed or shown; docs/DATA.md)."""

import argparse
import hashlib
import sys
import urllib.parse
import urllib.request
from pathlib import Path

COMMIT = "309f1433a718d42c503e8730664d93bb3531eba9"  # pyDEXPI v2.1.0
FOLDER = "data/dexpi_process_examples/Tennessee Eastman - Semantum export"
FILES = {
    "TennesseeEastman-vpd-enriched.xml": "07b2813114057f4cd50417b2ca8a6d5a48a7f5ddf8eed75199eaeec6d03d4590",
    "TennesseeEastmanHMB.xlsx": "4cf820ef371a15e67123c12de564f6fed82daf58fe93b7a69da3a772b4802a76",
}
RAW = Path("data/raw/dexpi")


def url(name: str) -> str:
    path = urllib.parse.quote(f"{FOLDER}/{name}")
    return f"https://raw.githubusercontent.com/process-intelligence-research/pyDEXPI/{COMMIT}/{path}"


def fetch(raw: Path = RAW) -> list[Path]:
    """Downloads each file once; a file already present must match its pinned sha256."""
    raw.mkdir(parents=True, exist_ok=True)
    out = []
    for name, sha in FILES.items():
        path = raw / name
        if path.exists():
            data = path.read_bytes()
        else:
            req = urllib.request.Request(url(name), headers={"User-Agent": "kingswalk-fetch"})
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
        got = hashlib.sha256(data).hexdigest()
        if got != sha:
            raise ValueError(f"{name}: sha256 {got}, pinned {sha}")
        if not path.exists():
            path.write_bytes(data)
        out.append(path)
    return out


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="python -m kingswalk.dexpi")
    p.add_argument("command", choices=["fetch"])
    p.parse_args(argv)
    for path in fetch():
        print(f"{path}: ok")


if __name__ == "__main__":
    main(sys.argv[1:])
