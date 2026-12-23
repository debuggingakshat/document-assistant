# /// script
# requires-python = ">=3.12"
# ///
"""Resume the pinned SEC 10-K corpus without replacing existing filings."""

import argparse
import hashlib
import json
import re
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib import request

DATA_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = DATA_DIR / "downloads"


def load_filings() -> list[dict[str, str]]:
    rows = json.loads((DATA_DIR / "filings.json").read_text(encoding="utf-8"))
    if len(rows) != 25 or len({row["accession_number"] for row in rows}) != 25:
        raise ValueError("Expected 25 distinct pinned filings.")
    for row in rows:
        path = Path(row["local_path"])
        if (
            path.is_absolute()
            or ".." in path.parts
            or not row["source_url"].startswith(
                "https://www.sec.gov/Archives/edgar/data/"
            )
        ):
            raise ValueError(f"Invalid pinned filing: {path}")
    return rows


def get_bytes(url: str, user_agent: str) -> bytes:
    req = request.Request(
        url, headers={"Accept": "text/html", "User-Agent": user_agent}
    )
    with request.urlopen(req, timeout=60) as response:
        return response.read()


def publish(path: Path, content: bytes, *, replace: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete_on_close=False) as tmp:
        tmp.write(content)
        tmp.close()
        if replace:
            Path(tmp.name).replace(path)
        else:
            # Publish a complete file only if another run hasn't already created it.
            path.hardlink_to(tmp.name)


def download_filings(output_dir: Path, user_agent: str) -> dict:
    user_agent = user_agent.strip()
    if (
        not user_agent.isascii()
        or not user_agent.isprintable()
        or not re.search(r"\S+ [^ @]+@[^ @]+\.[a-zA-Z]+$", user_agent)
        or user_agent.lower().endswith("@example.com")
    ):
        raise ValueError("Supply a SEC user agent with your name and contact email.")

    filings = load_filings()
    for filing in filings:
        path = output_dir / filing["local_path"]
        exists = path.exists()
        content = (
            path.read_bytes() if exists else get_bytes(filing["source_url"], user_agent)
        )
        if hashlib.sha256(content).hexdigest() != filing["html_sha256"]:
            raise ValueError(
                f"Checksum mismatch for {path}. Inspect the source before retrying."
            )
        if not exists:
            publish(path, content)
            time.sleep(0.2)

    manifest = {
        "source": "SEC EDGAR",
        "generated_at_utc": datetime.now(UTC).isoformat(),
        "form": "10-K",
        "downloaded_count": len(filings),
        "filings": filings,
    }
    publish(
        output_dir / "manifest.json",
        (json.dumps(manifest, indent=2) + "\n").encode(),
        replace=True,
    )
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--user-agent", required=True, help="Name followed by contact email"
    )
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    args = parser.parse_args()
    try:
        result = download_filings(args.output_dir, args.user_agent)
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Verified {result['downloaded_count']} filings in {args.output_dir}")
