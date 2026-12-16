import unittest

from affiliate.discovery import build_queue, classify, https_url


class AffiliateDiscoveryTests(unittest.TestCase):
    def test_classifies_ai_software(self):
        category, score = classify({"title": "AI writing software subscription"})
        self.assertEqual(category, "software")
        self.assertGreater(score, 0)

    def test_rejects_non_https_and_credentials_in_url(self):
        self.assertIsNone(https_url("http://merchant.example/item"))
        self.assertIsNone(https_url("https://user:pass@merchant.example/item"))
        self.assertEqual(https_url("https://merchant.example/item"), "https://merchant.example/item")

    def test_builds_unapproved_review_queue_and_deduplicates(self):
        records = [
            {"id": "a", "title": "Best AI software subscription plan", "merchant": "Vendor", "product_url": "https://vendor.example/a", "commission_rate": 20},
            {"id": "b", "title": "AI software subscription", "merchant": "Vendor", "product_url": "https://vendor.example/a/"},
            {"id": "c", "title": "Laptop price comparison", "merchant": "Store", "product_url": "http://store.example/laptop"},
        ]
        queue = build_queue(records)
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["category"], "software")
        self.assertFalse(queue[0]["approved"])
        self.assertEqual(queue[0]["review_status"], "needs_human_review")
        self.assertIsNone(queue[0]["affiliate_url"])


if __name__ == "__main__":
    unittest.main()
