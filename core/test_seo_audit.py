import csv
import tempfile
from pathlib import Path

from django.test import SimpleTestCase

from scripts.seo_indexing_audit import (
    DEFAULT_BASE_URL,
    PageMetadataParser,
    load_csv_urls,
    mark_duplicate_metadata,
    normalize_url,
    robots_disallows,
)


class SeoAuditScriptTests(SimpleTestCase):
    def test_default_base_url_matches_the_preferred_canonical_origin(self):
        self.assertEqual(DEFAULT_BASE_URL, "https://ydcleaning.com.au")

    def test_metadata_parser_reads_indexing_and_internal_link_fields(self):
        parser = PageMetadataParser()
        parser.feed(
            '<html><head><title> Adelaide Cleaning </title>'
            '<meta name="description" content="A useful description">'
            '<meta name="robots" content="index, follow">'
            '<link rel="canonical" href="https://www.example.test/page/">'
            '</head><body><a href="/contact/">Contact</a></body></html>'
        )

        self.assertEqual(parser.title.strip(), "Adelaide Cleaning")
        self.assertEqual(parser.description, "A useful description")
        self.assertEqual(parser.robots, ["index, follow"])
        self.assertEqual(
            parser.canonical,
            "https://www.example.test/page/",
        )
        self.assertEqual(parser.internal_links, ["/contact/"])

    def test_normalization_removes_fragments_and_robots_rules_respect_allow(self):
        self.assertEqual(
            normalize_url("https://www.example.test/page/#section"),
            "https://www.example.test/page/",
        )
        rules = [
            ("disallow", "/booking/"),
            ("disallow", "/private/"),
            ("allow", "/private/public-guide/"),
        ]
        self.assertTrue(
            robots_disallows("https://www.example.test/booking/", rules)
        )
        self.assertFalse(
            robots_disallows(
                "https://www.example.test/private/public-guide/", rules
            )
        )

    def test_gsc_csv_url_column_is_imported(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "gsc-export.csv"
            with path.open("w", newline="", encoding="utf-8") as file:
                writer = csv.writer(file)
                writer.writerow(["Page", "Clicks", "Impressions"])
                writer.writerow(["https://www.example.test/a/", "1", "5"])
                writer.writerow(["https://www.example.test/b/", "0", "2"])

            self.assertEqual(
                load_csv_urls(path),
                [
                    "https://www.example.test/a/",
                    "https://www.example.test/b/",
                ],
            )

    def test_duplicate_metadata_ignores_redirect_aliases(self):
        canonical = {
            "url": "https://ydcleaning.com.au/page/",
            "final_destination": "https://ydcleaning.com.au/page/",
            "canonical_url": "https://ydcleaning.com.au/page/",
            "http_status": 200,
            "robots_indexable": True,
            "title": "Shared title",
            "meta_description": "Shared description",
            "issues": [],
        }
        redirect_alias = {
            **canonical,
            "url": "https://www.ydcleaning.com.au/page/",
            "issues": [],
        }
        other_canonical = {
            **canonical,
            "url": "https://ydcleaning.com.au/other/",
            "final_destination": "https://ydcleaning.com.au/other/",
            "canonical_url": "https://ydcleaning.com.au/other/",
            "meta_description": "Different description",
            "issues": [],
        }
        description_duplicate = {
            **other_canonical,
            "url": "https://ydcleaning.com.au/third/",
            "final_destination": "https://ydcleaning.com.au/third/",
            "canonical_url": "https://ydcleaning.com.au/third/",
            "title": "Unique title",
            "meta_description": "Shared description",
            "issues": [],
        }

        mark_duplicate_metadata(
            [
                canonical,
                redirect_alias,
                other_canonical,
                description_duplicate,
            ]
        )

        self.assertIn("duplicate title", canonical["issues"])
        self.assertIn("duplicate title", other_canonical["issues"])
        self.assertNotIn("duplicate title", redirect_alias["issues"])
        self.assertNotIn(
            "duplicate description",
            redirect_alias["issues"],
        )
        self.assertIn("duplicate description", canonical["issues"])
        self.assertIn(
            "duplicate description",
            description_duplicate["issues"],
        )
        self.assertNotIn(
            "duplicate description",
            other_canonical["issues"],
        )
