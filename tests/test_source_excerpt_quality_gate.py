import sys
import unittest
from datetime import datetime, timezone

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import engine


class SourceExcerptQualityGateTests(unittest.TestCase):
    def test_flags_publisher_labelled_quote_rollup(self):
        body = "\n\n".join([
            'cricket.com.au: “Daniel Sams scored an important half-century.”',
            'cricket.com.au (additional detail): “His bowling will be important.”',
            'Sydney Thunder: “Reiley Mark comes into the squad.”',
            'Fox Sports: “The Renegades return to Sydney in winning form.”',
        ])
        self.assertTrue(engine.source_excerpt_rollup_needs_refresh(body))

    def test_does_not_flag_editorial_analysis_with_source_attribution(self):
        body = "\n\n".join([
            "Sydney Thunder's selection change gives the side another spin option.",
            "The key tactical question is whether Sams can restrict the Renegades' powerplay scoring.",
            "Fraser-McGurk's recent scoring rate makes early control especially important.",
            "Thunder's batting coach has called for a more complete team performance.",
        ])
        self.assertFalse(engine.source_excerpt_rollup_needs_refresh(body))

    def test_legacy_excerpt_rollup_is_not_indexable_even_with_long_summary(self):
        cfg = {**engine.DEFAULTS}
        summary = (
            "This report explains the confirmed developments, the relevant background and "
            "the implications for readers. It separates established facts from commentary, "
            "identifies what the available reporting does and does not confirm, and outlines "
            "the next developments that readers should watch. " * 4
        )
        quote = (
            "The published report describes the latest developments, the context behind the "
            "announcement, the statements made by the people involved and the questions that "
            "remain unanswered. It also sets out the background, the sequence of public "
            "statements and the details that readers should compare against the original "
            "documents before drawing conclusions. "
        )
        body = "\\n\\n".join([
            f'Publisher One: “{quote}”',
            f'Publisher Two: “{quote}”',
            f'Publisher Three: “{quote}”',
        ])
        post = {"lang": "en", "source_summary": summary, "article_body": body}
        self.assertGreater(len(engine.tidy(summary + "\\n\\n" + body)), cfg["min_article_chars"])
        self.assertGreaterEqual(len(summary.split()), cfg["min_index_words"])
        self.assertTrue(engine.source_excerpt_rollup_needs_refresh(body))
        self.assertIn("source_excerpt_rollup", engine.indexability_reasons(post, cfg))
        self.assertFalse(engine.indexable(post, cfg))

    def test_quality_gate_rejects_long_excerpt_rollup(self):
        now = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc)
        summary = (
            "This match preview examines the team news, recent performances and the tactical "
            "contest expected in the Big Bash League fixture. Sydney Thunder need a more complete "
            "performance after an inconsistent start, while Melbourne Renegades arrive with "
            "confidence after recent wins. Daniel Sams and Jake Fraser-McGurk are important players "
            "to watch, but the match may also turn on how Thunder manage the powerplay and middle "
            "overs. The confirmed squad change gives Thunder another spin option."
        )
        body = "\n\n".join([
            'cricket.com.au: “Daniel Sams scored an important half-century in the last match.”',
            'cricket.com.au (additional detail): “His left-arm bowling will be important.”',
            'cricket.com.au: “Jake Fraser-McGurk scored a rapid century two games ago.”',
            'Sydney Thunder: “Reiley Mark comes into the squad for Nic Maddinson.”',
            'Sydney Thunder: “The team has shown fight but needs a complete performance.”',
            'Fox Sports: “The Renegades return to Sydney in winning form.”',
        ])
        candidate = {
            "title": "Sydney Thunder v Melbourne Renegades: match preview",
            "summary": summary,
            "article_body": body,
            "sources": [
                {"title": "Preview", "url": "https://one.example/story", "publisher": "One"},
                {"title": "Team news", "url": "https://two.example/story", "publisher": "Two"},
            ],
            "published": now,
            "lang": "en",
        }
        reasons = engine.check_quality(candidate, dict(engine.DEFAULTS), now)
        self.assertIn("source_excerpt_rollup", reasons)


if __name__ == "__main__":
    unittest.main()
