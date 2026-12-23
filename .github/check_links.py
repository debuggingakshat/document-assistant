"""Check tracked Markdown's local inline links, HTML assets and heading anchors."""

import posixpath
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit


def markdown(path: str):
    fence = None
    for number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        marker = line.lstrip()[:3]
        if marker in {"```", "~~~"} and fence in {None, marker}:
            fence = marker if fence is None else None
        elif not fence:
            yield number, line


def anchors(path: str) -> set[str]:
    result = set()
    for _, line in markdown(path):
        result.update(re.findall(r'<a\s+id="([^"]+)"', line))
        if match := re.match(r"^#{1,6}\s+(.+)", line):
            slug = re.sub(r"[^\w -]", "", match[1].lower()).strip().replace(" ", "-")
            result.add(slug)
    return result


def main() -> None:
    paths = subprocess.check_output(["git", "ls-files", "-z"], text=True)
    files = set(paths.rstrip("\0").split("\0"))
    documents = {path: anchors(path) for path in files if path.endswith(".md")}
    failures = checked = 0
    for path in sorted(documents):
        for number, line in markdown(path):
            line = re.sub(r"`[^`]*`", "", line)
            links = re.findall(r"\]\(([^\s)]+)", line)
            links.extend(re.findall(r'(?:href|src|srcset)="([^"]+)"', line))
            for link in links:
                url = urlsplit(link)
                if url.scheme or url.netloc:
                    continue
                checked += 1
                base = "" if url.path.startswith("/") else posixpath.dirname(path)
                target = posixpath.normpath(posixpath.join(base, unquote(url.path).lstrip("/")))
                if not url.path:
                    target = path
                if target not in files or (
                    url.fragment and target in documents
                    and unquote(url.fragment) not in documents[target]
                ):
                    print(f"{path}:{number} broken link {link!r}")
                    failures += 1
    print(f"Checked {checked} local links in {len(documents)} Markdown files")
    if failures or not checked:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
