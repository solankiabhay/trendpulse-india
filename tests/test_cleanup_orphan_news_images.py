import json
import tempfile
import unittest
from pathlib import Path

from scripts.cleanup_orphan_news_images import find_orphans


class OrphanNewsImageCleanupTests(unittest.TestCase):
    def test_keeps_images_referenced_by_posts_and_rendered_pages(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image_dir = root / "assets" / "news-images"
            image_dir.mkdir(parents=True)
            (image_dir / "story-image.jpg").write_bytes(b"story")
            (image_dir / "page-image.webp").write_bytes(b"page")
            (image_dir / "orphan.png").write_bytes(b"orphan")
            (root / "posts.json").write_text(json.dumps({
                "posts": [{"image_path": "assets/news-images/story-image.jpg"}]
            }), encoding="utf-8")
            (root / "index.html").write_text(
                '<img src="assets/news-images/page-image.webp">', encoding="utf-8"
            )

            keep, orphans = find_orphans(root)

            self.assertEqual(keep, {
                "assets/news-images/story-image.jpg",
                "assets/news-images/page-image.webp",
            })
            self.assertEqual([path.name for path in orphans], ["orphan.png"])

    def test_fails_safe_when_posts_json_is_invalid(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "assets" / "news-images").mkdir(parents=True)
            (root / "posts.json").write_text("{broken", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                find_orphans(root)

    def test_fails_safe_when_posts_json_is_missing_or_has_wrong_shape(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "assets" / "news-images").mkdir(parents=True)
            with self.assertRaises(RuntimeError):
                find_orphans(root)
            (root / "posts.json").write_text(json.dumps({"unexpected": []}), encoding="utf-8")
            with self.assertRaises(RuntimeError):
                find_orphans(root)


if __name__ == "__main__":
    unittest.main()
