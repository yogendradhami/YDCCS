import tempfile
from email.message import Message
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from scripts.seo_historical_url_audit import (
    classify_record,
    finalize_records,
    load_inventory,
    normalize_url,
    parse_robots_txt,
    proposed_sitemap_urls,
    robots_disallows,
    validate_proposed_sitemap,
    _write_proposed_sitemap,
    audit_page,
)


class HistoricalSeoAuditTests(SimpleTestCase):
    def test_inventory_accepts_tab_delimited_csv_with_source_provenance(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "inventory.csv"
            path.write_text(
                "URL\tSource\n"
                "https://ydcleaning.com.au/a/\tGSC\n"
                "https://ydcleaning.com.au/a/#part\tSitemap\n",
                encoding="utf-8",
            )

            inventory = load_inventory(path)

        self.assertEqual(len(inventory), 1)
        record = inventory["https://ydcleaning.com.au/a/"]
        self.assertEqual(record["sources"], {"GSC", "Sitemap"})

    def test_inventory_rejects_empty_data_instead_of_generating_empty_reports(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "empty.csv"
            path.write_text("URL,Source\n", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "No valid URLs"):
                load_inventory(path)

    def test_googlebot_robots_group_overrides_wildcard_group(self):
        rules, _ = parse_robots_txt(
            "User-agent: *\nDisallow: /private/\n\n"
            "User-agent: Googlebot\nAllow: /private/public/\n"
            "Disallow: /private/\n"
        )

        self.assertFalse(
            robots_disallows(
                "https://ydcleaning.com.au/private/public/page/", rules
            )
        )
        self.assertTrue(
            robots_disallows(
                "https://ydcleaning.com.au/private/other/", rules
            )
        )

    def test_classification_excludes_redirects_noindex_and_uncertain_canonicals(self):
        eligible = {
            "http_status": 200,
            "redirect_chain": "",
            "redirect_loop": False,
            "robots_allowed": "YES",
            "meta_robots": "index, follow",
            "x_robots_tag": "",
            "final_url": "https://ydcleaning.com.au/page/",
            "original_url": "https://ydcleaning.com.au/page/",
            "canonical_match": "YES",
            "canonical_link_count": 1,
            "soft_404": False,
            "content_type": "text/html",
            "title": "Useful page",
            "meta_description": "Useful description",
            "body_text_length": 300,
        }
        self.assertEqual(classify_record(eligible), "ELIGIBLE")
        self.assertEqual(
            classify_record({**eligible, "redirect_chain": "301 old => new"}),
            "REDIRECT",
        )
        self.assertEqual(
            classify_record({**eligible, "x_robots_tag": "noindex, nofollow"}),
            "NOINDEX",
        )
        self.assertEqual(
            classify_record({**eligible, "canonical_match": "MISSING"}),
            "REVIEW",
        )
        self.assertEqual(
            classify_record(
                {**eligible, "original_url": "https://ydcleaning.com.au/dashboard/"}
            ),
            "REVIEW",
        )

    def test_duplicate_canonical_urls_are_grouped_and_alias_is_excluded(self):
        canonical = {
            "original_url": "https://ydcleaning.com.au/page/",
            "canonical_url": "https://ydcleaning.com.au/page/",
            "canonical_match": "YES",
            "classification": "ELIGIBLE",
            "robots_allowed": "YES",
            "redirect_chain": "",
            "recommended_action": "",
        }
        alias = {
            **canonical,
            "original_url": "https://ydcleaning.com.au/old-page/",
            "canonical_match": "NO",
            "classification": "REVIEW",
        }

        records = finalize_records([canonical, alias])

        self.assertEqual(canonical["classification"], "ELIGIBLE")
        self.assertEqual(alias["classification"], "DUPLICATE")
        self.assertEqual(
            canonical["duplicate_canonical_group"],
            alias["duplicate_canonical_group"],
        )
        self.assertEqual(
            proposed_sitemap_urls(records),
            ["https://ydcleaning.com.au/page/"],
        )

    def test_url_normalization_removes_fragments_and_default_ports(self):
        self.assertEqual(
            normalize_url("HTTPS://ydcleaning.com.au:443/page/#section"),
            "https://ydcleaning.com.au/page/",
        )

    def test_proposed_sitemap_is_well_formed_unique_and_https(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "proposed.xml"
            url = "https://ydcleaning.com.au/page/"
            record = {
                "canonical_url": url,
                "canonical_match": "YES",
                "classification": "ELIGIBLE",
                "robots_allowed": "YES",
                "redirect_chain": "",
            }

            _write_proposed_sitemap(path, [url])
            locations = validate_proposed_sitemap(path, [record])

        self.assertEqual(locations, [url])

    @patch("scripts.seo_historical_url_audit.fetch_url")
    def test_audit_page_detects_meta_and_header_noindex_nofollow(self, fetch_url):
        url = "https://ydcleaning.com.au/page/"
        headers = Message()
        headers["Content-Type"] = "text/html"
        headers["X-Robots-Tag"] = "noindex, nofollow"
        fetch_url.return_value = {
            "status": 200,
            "final_url": url,
            "headers": headers,
            "body": (
                b'<html><head><title>Page</title>'
                b'<meta name="description" content="Description">'
                b'<meta name="robots" content="noindex, nofollow">'
                b'<link rel="canonical" href="https://ydcleaning.com.au/page/">'
                b'</head><body>' + b"Useful page content. " * 20 + b"</body></html>"
            ),
            "chain": [],
            "loop": False,
            "elapsed": 0.1,
            "error": "",
        }

        record = audit_page(
            url,
            {"historical"},
            set(),
            {
                "https://ydcleaning.com.au": {
                    "known": True,
                    "status": 200,
                    "error": "",
                    "rules": [],
                }
            },
            5,
            0,
            None,
        )

        self.assertEqual(record["classification"], "NOINDEX")
        self.assertTrue(record["nofollow"])
        self.assertEqual(record["canonical_match"], "YES")

