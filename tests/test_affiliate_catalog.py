import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class AffiliateFoundationTests(unittest.TestCase):
    def test_catalogue_has_all_launch_categories_and_is_not_live(self):
        catalogue = json.loads((ROOT / "affiliate" / "products.json").read_text(encoding="utf-8"))
        self.assertEqual(catalogue["schema_version"], 1)
        self.assertEqual(catalogue["catalog_status"], "not_live")
        self.assertTrue(catalogue["products"])
        self.assertTrue(all(item.get("approved") is False for item in catalogue["products"]))
        self.assertTrue(all(not item.get("affiliate_url") for item in catalogue["products"]))
        ids = {item["id"] for item in catalogue["categories"]}
        self.assertEqual(
            ids,
            {"technology", "software", "finance", "home", "education", "travel"},
        )

    def test_preview_page_is_noindex_and_discloses_affiliate_relationship(self):
        page = (ROOT / "en" / "affiliate" / "index.html").read_text(encoding="utf-8")
        self.assertIn('name="robots" content="noindex,follow"', page)
        self.assertIn("Affiliate disclosure", page)
        self.assertIn("No affiliate offers are live", page)
        self.assertIn("data-compare-bar", page)
        self.assertIn("data-comparison-table", page)
        self.assertIn("Laptop buying checklist", page)
        self.assertIn("There is no universal best laptop", page)
        self.assertIn("data-product-search", page)
        self.assertIn("data-workload-filter", page)
        self.assertIn("data-processor-filter", page)
        self.assertIn("data-ram-filter", page)
        self.assertIn("data-ssd-filter", page)
        self.assertIn("data-shortlist-summary", page)
        self.assertIn("data-reset-filters", page)

    def test_renderer_requires_approved_https_affiliate_url(self):
        script = (ROOT / "assets" / "affiliate.js").read_text(encoding="utf-8")
        self.assertIn('product.approved === true', script)
        self.assertIn('url.protocol === "https:"', script)
        self.assertIn('rel = "sponsored nofollow noopener"', script)
        self.assertIn('affiliate_outbound_click', script)
        self.assertIn('Select to compare', script)
        self.assertIn('Not verified', script)
        self.assertIn('selected.size >= 3', script)
        self.assertIn('data-product-search', script)
        self.assertIn('searchable.includes(searchQuery)', script)
        self.assertIn("No products match", script)
        self.assertIn("renderShortlist", script)
        self.assertIn("gpuVerified(product)", script)
        self.assertIn("Showing ", script)


if __name__ == "__main__":
    unittest.main()
