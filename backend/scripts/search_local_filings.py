"""Search the local 10-K collection without a database or embedding requests."""

import argparse
import json
from pathlib import Path

from scripts.filing_search import LocalSearch

DATA = Path(__file__).resolve().parents[2] / "data"


def build_index(destination: Path) -> None:
    from ingest.chunker import DocumentChunker

    chunker = DocumentChunker()
    corpus = {}
    for doc in json.loads((DATA / "filings.json").read_text()):
        path = Path(doc["local_path"]).with_suffix(".md")
        key = doc["ticker"] + path.parts[0]
        rows = chunker.chunk_file(DATA / "markdown" / path)
        corpus[key] = {"doc": doc, "rows": rows}
    with destination.open("x") as stream:
        json.dump(corpus, stream)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--build", action="store_true")
    action.add_argument("--query")
    args = parser.parse_args()
    if args.build:
        build_index(args.index)
        return
    corpus = json.loads(args.index.read_text())
    hits = LocalSearch(corpus).search(args.query)
    for rank, (_, key, index) in enumerate(hits, 1):
        item = corpus[key]
        print(f"{rank}. {key} · passage {index} · {item['doc']['source_url']}")
        print(item["rows"][index]["chunk_text"])
    if not hits:
        print("No matching passages.")


if __name__ == "__main__":
    main()
