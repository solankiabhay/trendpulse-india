#!/usr/bin/env python3
"""Remove cached news images that are no longer referenced by retained stories/pages.

The command is intentionally dry-run by default. Pass --delete to remove only
unreferenced files inside assets/news-images. It never touches shared site
assets such as the logo or default social image.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

IMAGE_REF_RE = re.compile(r"assets/news-images/[A-Za-z0-9._-]+")
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".avif"}


def referenced_images(root: Path) -> set[str]:
    """Collect image paths used by retained story records and rendered pages."""
    references: set[str] = set()

    posts_file = root / "posts.json"
    if not posts_file.is_file():
        raise RuntimeError(f"Cannot safely clean images without {posts_file}")
    try:
        payload = json.loads(posts_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Cannot safely read {posts_file}: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("posts"), list):
        raise RuntimeError(f"Unexpected posts.json structure in {posts_file}")
    for post in payload["posts"]:
        if not isinstance(post, dict):
            raise RuntimeError(f"Unexpected story record in {posts_file}")
        image_path = post.get("image_path")
        if image_path is None:
            continue
        if not isinstance(image_path, str):
            raise RuntimeError(f"Invalid image_path in {posts_file}")
        if image_path.startswith("assets/news-images/"):
            relative = Path(image_path)
            if relative.is_absolute() or ".." in relative.parts or len(relative.parts) != 3:
                raise RuntimeError(f"Unsafe image_path in {posts_file}: {image_path}")
            references.add(relative.as_posix())

    # Keep images referenced by any generated HTML page, including article,
    # category, homepage and country pages.
    for html_file in root.rglob("*.html"):
        if "assets/news-images" in html_file.parts:
            continue
        try:
            content = html_file.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise RuntimeError(f"Cannot safely inspect {html_file}: {exc}") from exc
        references.update(IMAGE_REF_RE.findall(content))

    return references


def find_orphans(root: Path) -> tuple[set[str], list[Path]]:
    image_dir = root / "assets" / "news-images"
    if not image_dir.is_dir():
        return set(), []
    keep = referenced_images(root)
    candidates = sorted(
        path for path in image_dir.iterdir()
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
        and path.relative_to(root).as_posix() not in keep
    )
    return keep, candidates


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="repository root")
    parser.add_argument("--delete", action="store_true", help="actually delete orphan images")
    args = parser.parse_args()
    root = args.root.resolve()

    try:
        keep, candidates = find_orphans(root)
    except RuntimeError as exc:
        parser.error(str(exc))

    total_bytes = sum(path.stat().st_size for path in candidates)
    action = "Deleting" if args.delete else "Would delete"
    print(f"Referenced news images: {len(keep)}")
    print(f"Orphan news images: {len(candidates)} ({total_bytes / 1024 / 1024:.2f} MiB)")
    for path in candidates:
        print(f"{action}: {path.relative_to(root).as_posix()}")
    if args.delete:
        for path in candidates:
            path.unlink()
        print(f"Deleted {len(candidates)} orphan news images.")
    else:
        print("Dry run only. Re-run with --delete to remove these files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
