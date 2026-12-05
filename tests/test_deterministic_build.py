"""The generated-files check must not depend on the wall clock (CI flake: a story crossing a time window between steps)."""
import atexit, json, shutil, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import engine  # noqa: E402

CFG = engine.load_config(ROOT / "config.json")
ALL_POSTS = engine.load_posts(ROOT / "posts.json")["posts"]
# A recent sample keeps these renders fast; the behaviour does not depend on the corpus size.
POSTS = sorted((p for p in ALL_POSTS if engine.valid_post(p) and engine.indexable(p, CFG)), key=lambda p: p["published_at"])[-40:]


def tmp_root(posts=None):
    d = Path(tempfile.mkdtemp())
    atexit.register(shutil.rmtree, d, True)
    shutil.copy2(ROOT / "config.json", d / "config.json")
    (d / "assets").mkdir()
    (d / "posts.json").write_text(json.dumps({"version": 1, "posts": POSTS if posts is None else posts}), encoding="utf-8")
    return d


def newest(posts):
    return max(engine.parse_date(p["published_at"]) for p in posts if engine.valid_post(p) and engine.indexable(p, CFG))


class DeterministicBuild(unittest.TestCase):
    def test_check_replays_the_recorded_clock_not_the_wall_clock(self):
        t0 = newest(POSTS) + timedelta(hours=1)
        root = tmp_root()
        engine.render_site(root, CFG, POSTS, write=True, now=t0)
        self.assertEqual(engine.stored_build_time(root), t0.replace(microsecond=0))
        self.assertTrue(engine.check_generated(root))                       # no clock passed: replays the stamp
        self.assertFalse(engine.check_generated(root, now=t0 + timedelta(days=10)))  # sanity: output really is time-dependent

    def test_story_crossing_a_window_boundary_after_render_does_not_fail_the_check(self):
        t0 = newest(POSTS) + timedelta(hours=CFG["max_age_hours"]) - timedelta(minutes=1)  # newest story is 1 minute from leaving the window
        root = tmp_root()
        engine.render_site(root, CFG, POSTS, write=True, now=t0)
        self.assertTrue(engine.check_generated(root))
        self.assertFalse(engine.check_generated(root, now=t0 + timedelta(minutes=3)))  # the old behaviour would have failed here

    def test_idle_render_keeps_the_stamp_so_empty_runs_make_no_commit(self):
        t0 = datetime(2026, 12, 5, 10, 0, tzinfo=timezone.utc)
        root = tmp_root([])
        engine.render_site(root, CFG, [], write=True, now=t0)
        before = (root / engine.BUILD_INFO).read_text(encoding="utf-8")
        engine.render_site(root, CFG, [], write=True, now=t0 + timedelta(hours=3))
        self.assertEqual((root / engine.BUILD_INFO).read_text(encoding="utf-8"), before)
        self.assertTrue(engine.check_generated(root))

    def test_stamp_advances_when_visible_output_changes(self):
        t0 = newest(POSTS) + timedelta(hours=1)
        root = tmp_root()
        engine.render_site(root, CFG, POSTS, write=True, now=t0)
        t1 = t0 + timedelta(days=10)
        engine.render_site(root, CFG, POSTS, write=True, now=t1)
        self.assertEqual(engine.stored_build_time(root), t1.replace(microsecond=0))
        self.assertTrue(engine.check_generated(root))

    def test_missing_stamp_falls_back_to_the_wall_clock(self):
        root = tmp_root([])
        self.assertIsNone(engine.stored_build_time(root))
        (root / "en").mkdir(exist_ok=True)
        (root / engine.BUILD_INFO).write_text("not json", encoding="utf-8")
        self.assertIsNone(engine.stored_build_time(root))


if __name__ == "__main__":
    unittest.main()
