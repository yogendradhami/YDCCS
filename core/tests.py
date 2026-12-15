import json
import re
from datetime import datetime, timedelta
from html.parser import HTMLParser
from unittest.mock import patch
from urllib.parse import urlsplit
from xml.etree import ElementTree

from django.conf import settings
from django.core.cache import cache
from django.db import DatabaseError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from bookings.models import Booking
from core.seo_data import SERVICE_DEFINITIONS
from core.sitemaps import LocalServiceSitemap
from dashboard.models import CompanySettings
from google_reviews.models import GoogleReview
from services.models import Service
from customers.models import Customer
from core.test_utils import mark_public_email_verified


class AnchorCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.anchors = []
        self.breadcrumb_depth = 0
        self.current_anchor = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "nav" and attributes.get("aria-label") == "Breadcrumb":
            self.breadcrumb_depth += 1
        elif tag == "a":
            self.current_anchor = {
                "href": attributes.get("href", ""),
                "class": attributes.get("class", ""),
                "aria_current": attributes.get("aria-current", ""),
                "breadcrumb": self.breadcrumb_depth > 0,
                "text": [],
            }

    def handle_data(self, data):
        if self.current_anchor is not None:
            self.current_anchor["text"].append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.current_anchor is not None:
            self.current_anchor["text"] = "".join(
                self.current_anchor["text"]
            ).strip()
            self.anchors.append(self.current_anchor)
            self.current_anchor = None
        elif tag == "nav" and self.breadcrumb_depth:
            self.breadcrumb_depth -= 1


class SmokeTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        CompanySettings.objects.create(
            business_name="YD Commercial Cleaning Services",
            phone="0430 049 865",
            email="info@ydcleaning.com.au",
        )
        Service.objects.create(
            slug="carpet-steam-cleaning-adelaide",
            name="Carpet Steam Cleaning",
            description="Professional carpet steam cleaning in Adelaide.",
            overview="Deep-clean carpet steam cleaning for homes and businesses.",
            introduction="Carpet steam cleaning for Adelaide homes and offices.",
            hero_image="services/carpet-steam-cleaning-adelaide.jpg",
            process=["Inspect the carpet and confirm the requested scope."],
            faqs=[{
                "question": "Can I request carpet steam cleaning?",
                "answer": "Yes. Contact us to discuss your property and requirements.",
            }],
            included=["Deep carpet extraction", "Stain treatment"],
            packages=[{"name": "Standard", "price": "$120"}],
            is_active=True,
        )
        Service.objects.create(
            slug="standard-bathroom-cleaning-adelaide",
            name="Standard Bathroom Cleaning Adelaide",
            description="Bathroom cleaning for Adelaide homes.",
            overview="Cleaning for bathrooms based on the requested scope.",
            introduction="Arrange bathroom cleaning for your property.",
            hero_image="services/standard-bathroom-cleaning-adelaide.jpg",
            process=["Discuss the bathroom cleaning requirements."],
            included=["Bathroom surfaces"],
            packages=[],
            faqs=[],
            is_active=True,
        )

    def assert_internal_links_resolve(
        self,
        response,
        *,
        class_names=(),
        include_breadcrumbs=False,
    ):
        anchors = AnchorCollector()
        anchors.feed(response.content.decode("utf-8"))
        for anchor in anchors.anchors:
            anchor_classes = set(anchor["class"].split())
            if not (
                anchor_classes.intersection(class_names)
                or include_breadcrumbs and anchor["breadcrumb"]
            ):
                continue

            path = urlsplit(anchor["href"]).path
            if path.startswith("/"):
                with self.subTest(internal_link=path):
                    self.assertEqual(self.client.get(path).status_code, 200)

    def test_root_url_resolves(self):
        response = self.client.get("/")
        # Expect 200 or 302 depending on auth/redirects; assert no server error
        self.assertLess(response.status_code, 500)

    @override_settings(
        STORAGES={
            "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
            "staticfiles": {
                "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
            },
        },
    )
    def test_home_page_renders_with_quote_upload_scripts(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertIn("js/fast-image-upload.js", body)
        self.assertIn("js/quote-image-upload.js", body)

    def test_homepage_google_reviews_carousel_markup(self):
        GoogleReview.objects.create(
            review_id="homepage-carousel-review",
            reviewer_name="Homepage customer",
            comment="A long review remains available to the responsive carousel.",
            rating="4",
        )
        cache.delete("homepage_google_reviews")

        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-review-carousel')
        self.assertContains(response, 'class="home-reviews-viewport"')
        self.assertContains(response, 'class="home-reviews-track"')
        self.assertContains(response, 'class="review-carousel-control review-prev"')
        self.assertContains(response, 'class="review-carousel-control review-next"')
        self.assertContains(response, 'type="button"')
        self.assertContains(response, 'aria-label="4 out of 5 stars"')
        self.assertNotContains(
            response,
            '"A long review remains available to the responsive carousel."',
        )

    def test_public_resource_pages(self):
        public_urls = [
            "/resources/",
            "/guides/",
            "/case-studies/",
            "/faq/",
            "/blog/",
            "/corporate/",
            "/corporate/proposal/",
            "/corporate/team-contact/",
            "/corporate/multi-site/",
            "/insurance/",
            "/referral-program/",
            "/eco-friendly-cleaning/",
            "/emergency-cleaning/",
            "/terms/",
            "/privacy/",
            "/booking-terms/",
            "/legal/",
            "/reviews/",
            "/google/reviews/",
            "/gallery/",
            "/cleaning-challenge/",
        ]

        for url in public_urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertLess(response.status_code, 500)
                self.assertNotEqual(response.status_code, 404)

    def test_local_redirect_and_rss_feed(self):
        local_response = self.client.get("/local/")
        self.assertLess(local_response.status_code, 500)
        self.assertIn(local_response.status_code, (200, 302))

        rss_response = self.client.get("/rss.xml")
        self.assertEqual(rss_response.status_code, 200)
        self.assertIn(
            "application/rss+xml",
            rss_response["Content-Type"],
        )

    def test_sitemap_route(self):
        sitemap_response = self.client.get("/sitemap.xml")
        self.assertEqual(sitemap_response.status_code, 200)
        self.assertIn("xml", sitemap_response["Content-Type"])
        sitemap = sitemap_response.content.decode("utf-8")
        self.assertIn("<urlset", sitemap)
        self.assertNotIn("<sitemapindex", sitemap)
        sitemap_url_count = sitemap.count("<url>")
        self.assertGreaterEqual(sitemap_url_count, 250)
        self.assertGreaterEqual(sitemap_url_count, 250)
        self.assertGreater(sitemap_url_count, 1700)
        self.assertLess(sitemap_url_count, 5000)
        self.assertIn(f"<loc>{settings.SITE_URL}/</loc>", sitemap)
        sitemap_root = ElementTree.fromstring(sitemap_response.content)
        sitemap_urls = [
            element.text
            for element in sitemap_root.iter()
            if element.tag.endswith("loc")
        ]
        self.assertEqual(len(sitemap_urls), len(set(sitemap_urls)))
        self.assertTrue(
            all(url.startswith(f"{settings.SITE_URL}/") for url in sitemap_urls)
        )
        local_service_sitemap = LocalServiceSitemap()
        local_service_urls = {
            f"{settings.SITE_URL}{local_service_sitemap.location(item)}"
            for item in local_service_sitemap.items()
        }
        self.assertGreaterEqual(len(local_service_urls), 1600)
        self.assertLess(len(local_service_urls), 1800)
        self.assertTrue(local_service_urls.issubset(set(sitemap_urls)))
        self.assertIn(
            f"{settings.SITE_URL}/videos/cleaning-services-adelaide/",
            sitemap_urls,
        )
        self.assertIn(
            f"{settings.SITE_URL}/videos/customer-testimonial/",
            sitemap_urls,
        )
        booking_entry = next(
            entry
            for entry in sitemap_root
            if any(
                element.tag.endswith("loc")
                and element.text == f"{settings.SITE_URL}/booking/"
                for element in entry
            )
        )
        self.assertFalse(
            any(element.tag.endswith("lastmod") for element in booking_entry)
        )
        self.assertFalse(
            any(
                f"{settings.SITE_URL}{path}" in sitemap_urls
                for path in (
                    "/admin/",
                    "/dashboard/",
                    "/portal/",
                    "/employee/",
                )
            )
        )
        self.assertIn(f"{settings.SITE_URL}/booking/", sitemap_urls)
        self.assertNotIn("X-Robots-Tag", sitemap_response.headers)
        self.assertIn("public, max-age=86400", sitemap_response["Cache-Control"])

    def test_sitemap_includes_all_public_static_routes_without_aliases(self):
        from core.sitemaps import StaticViewSitemap

        sitemap = self.client.get("/sitemap.xml").content.decode("utf-8")
        static_sitemap = StaticViewSitemap()
        for item in static_sitemap.items():
            with self.subTest(item=item):
                self.assertIn(
                    f"{settings.SITE_URL}{static_sitemap.location(item)}",
                    sitemap,
                )
        self.assertNotIn(f"{settings.SITE_URL}/corporate/success/", sitemap)
        self.assertNotIn(f"{settings.SITE_URL}/google-reviews/", sitemap)

    def test_sitemap_database_failure_serves_cached_xml(self):
        from core.urls import SITEMAP_CACHE_KEY

        cached_xml = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            '<url><loc>https://ydcleaning.com.au/</loc></url>'
            '<url><loc>https://ydcleaning.com.au/booking/</loc></url>'
            '</urlset>'
        ).encode("utf-8")
        cache.set(SITEMAP_CACHE_KEY, cached_xml, timeout=60)
        try:
            with patch(
                "core.urls.django_sitemap",
                side_effect=DatabaseError("database unavailable"),
            ):
                sitemap_response = self.client.get("/sitemap.xml")
        finally:
            cache.delete(SITEMAP_CACHE_KEY)

        self.assertEqual(sitemap_response.status_code, 200)
        self.assertIn("xml", sitemap_response["Content-Type"])
        sitemap_root = ElementTree.fromstring(sitemap_response.content)
        sitemap_urls = [
            element.text
            for element in sitemap_root.iter()
            if element.tag.endswith("loc")
        ]
        self.assertEqual(
            sitemap_urls,
            [
                "https://ydcleaning.com.au/",
                "https://ydcleaning.com.au/booking/",
            ],
        )

    def test_sitemap_database_failure_includes_proposed_snapshot_and_all_suburbs(self):
        from core.urls import SITEMAP_CACHE_KEY
        from core.views import _get_adelaide_areas

        cache.delete(SITEMAP_CACHE_KEY)
        try:
            with patch(
                "core.urls.django_sitemap",
                side_effect=DatabaseError("database unavailable"),
            ):
                sitemap_response = self.client.get("/sitemap.xml")
        finally:
            cache.delete(SITEMAP_CACHE_KEY)

        self.assertEqual(sitemap_response.status_code, 200)
        self.assertIn("xml", sitemap_response["Content-Type"])
        sitemap_root = ElementTree.fromstring(sitemap_response.content)
        sitemap_urls = [
            element.text
            for element in sitemap_root.iter()
            if element.tag.endswith("loc")
        ]
        self.assertEqual(len(sitemap_urls), len(set(sitemap_urls)))
        self.assertTrue(
            all(url.startswith(f"{settings.SITE_URL}/") for url in sitemap_urls)
        )
        for area in _get_adelaide_areas():
            with self.subTest(suburb=area["slug"]):
                self.assertIn(
                    f"{settings.SITE_URL}/local/adelaide/{area['slug']}/",
                    sitemap_urls,
                )

    def test_robots_exists(self):
        resp = self.client.get("/robots.txt")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "text/plain; charset=utf-8")
        body = resp.content.decode("utf-8")
        self.assertIn("User-agent: *", body)
        self.assertIn("Allow: /", body)
        robots_lines = {
            line.strip()
            for line in body.splitlines()
            if line.strip()
        }
        self.assertNotIn("Disallow: /", robots_lines)
        self.assertNotIn("Disallow: /booking/", robots_lines)
        for private_path in (
            "/admin/",
            "/dashboard/",
            "/portal/",
            "/employee/",
            "/checkout/",
            "/account/",
            "/login/",
            "/register/",
            "/password-reset/",
        ):
            self.assertNotIn(f"Disallow: {private_path}", robots_lines)
        self.assertIn(f"Sitemap: {settings.SITE_URL}/sitemap.xml", body)

    def test_booking_page_is_indexable_with_self_referencing_canonical(self):
        response = self.client.get("/booking/")
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")
        self.assertRegex(
            body,
            r'<meta\s+name="robots"\s+content="index,\s*follow"\s*>',
        )
        self.assertIn(
            f'<link rel="canonical" href="{settings.SITE_URL}/booking/">',
            body,
        )
        self.assertIn(
            "Request residential or commercial cleaning in Adelaide.",
            body,
        )
        self.assertNotIn("X-Robots-Tag", response.headers)

    def test_testimonials_page_includes_live_google_reviews_section(self):
        GoogleReview.objects.create(
            review_id="smoke-test-review",
            reviewer_name="Test Google Reviewer",
            rating="5",
            comment="Excellent cleaning service.",
        )

        resp = self.client.get("/testimonials/")
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode("utf-8")
        self.assertIn("Recent Google Reviews", body)
        self.assertIn("Excellent cleaning service.", body)

    def test_customer_testimonial_video_schema_has_timezone_aware_upload_date(self):
        response = self.client.get(reverse("customer_testimonial_video"))

        self.assertEqual(response.status_code, 200)
        video_schema = json.loads(response.context["video_schema"])
        upload_date = datetime.fromisoformat(video_schema["uploadDate"])

        self.assertIsNotNone(upload_date.tzinfo)
        self.assertIsNotNone(upload_date.utcoffset())

    def test_cleaning_services_video_schema_upload_date_includes_timezone(self):
        response = self.client.get(reverse("cleaning_services_video"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '"uploadDate": "2026-08-17T00:00:00+09:30"')

    def test_footer_special_services_section_uses_simple_links(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode("utf-8")
        self.assertNotIn("special-service-card", body)
        self.assertIn("/eco-friendly-cleaning/", body)
        self.assertIn("/emergency-cleaning/", body)
        self.assertIn("/insurance/", body)
        self.assertIn("/referral-program/", body)

    def test_eco_friendly_page_has_modern_sections(self):
        resp = self.client.get("/eco-friendly-cleaning/")
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode("utf-8")
        self.assertIn("A better cleaning experience for your space", body)
        self.assertIn("A better cleaning experience for your space", body)
        self.assertIn("What we use", body)

    def test_home_meta_and_og(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode("utf-8")
        self.assertIn("<title", body)
        self.assertIn('name="description"', body)
        self.assertIn('property="og:image"', body)

    def test_service_page_has_normalized_adelaide_seo_metadata(self):
        resp = self.client.get("/services/oven-cleaning-adelaide/")
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode("utf-8")
        self.assertIn("Oven Cleaning in Adelaide | YD Commercial Cleaning", body)
        self.assertNotIn("Adelaide Adelaide", body)
        self.assertNotIn("in Adelaide, Adelaide.", body)
        self.assertNotIn("Adelaide, Adelaide SA", body)

    def test_service_pages_use_dedicated_seo_metadata_when_available(self):
        cases = [
            ("/services/commercial-cleaning-adelaide/", "Commercial Cleaning Adelaide | Professional Business Cleaners"),
            ("/services/office-cleaning-adelaide/", "Office Cleaning Adelaide | Professional Office Cleaners"),
        ]
        for url, expected_title in cases:
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200)
                body = resp.content.decode("utf-8")
                self.assertIn(expected_title, body)
                self.assertNotIn("Adelaide Adelaide", body)

    def test_all_supported_service_locations_are_indexable(self):
        curated = self.client.get(
            "/services/bathroom-cleaning-adelaide-glenelg/"
        )
        self.assertEqual(curated.status_code, 200)
        self.assertIn(
            'content="index, follow"',
            curated.content.decode("utf-8"),
        )

        unprofiled = self.client.get(
            "/services/bathroom-cleaning-adelaide-aldgate/"
        )
        self.assertEqual(unprofiled.status_code, 200)
        self.assertIn(
            'content="index, follow"',
            unprofiled.content.decode("utf-8"),
        )
        sitemap = self.client.get("/sitemap.xml").content.decode("utf-8")
        self.assertIn(
            f"{settings.SITE_URL}/services/bathroom-cleaning-adelaide-aldgate/",
            sitemap,
        )

    @patch("core.views._get_service_google_reviews", return_value=[])
    def test_service_directory_and_definition_pages_are_reachable(self, _reviews):
        directory = self.client.get(reverse("services_home"))
        self.assertEqual(directory.status_code, 200)

        anchors = AnchorCollector()
        anchors.feed(directory.content.decode("utf-8"))
        directory_service_urls = {
            anchor["href"]
            for anchor in anchors.anchors
            if "btn" in anchor["class"].split()
        }

        expected_slugs = {
            *(f"{slug}-adelaide" for slug in SERVICE_DEFINITIONS),
            "standard-bathroom-cleaning-adelaide",
        }
        for service_slug in expected_slugs:
            service_url = reverse("service_page", args=[service_slug])
            with self.subTest(service_slug=service_slug):
                self.assertIn(service_url, directory_service_urls)
                response = self.client.get(service_url, follow=True)
                self.assertEqual(response.status_code, 200)

                related_anchors = AnchorCollector()
                related_anchors.feed(response.content.decode("utf-8"))
                related_links = [
                    anchor for anchor in related_anchors.anchors
                    if "related-service-card" in anchor["class"].split()
                ]
                self.assertGreaterEqual(len(related_links), 3)
                self.assertLessEqual(len(related_links), 6)

    @patch("core.views._get_service_google_reviews", return_value=[])
    def test_service_page_renders_related_faqs_process_breadcrumbs_and_resources(
        self, _reviews
    ):
        response = self.client.get(
            reverse("service_page", args=["carpet-steam-cleaning-adelaide"])
        )
        self.assertEqual(response.status_code, 200)
        service = response.context["service"]
        self.assertEqual(
            service["process"],
            ["Inspect the carpet and confirm the requested scope."],
        )
        self.assertGreaterEqual(len(response.context["faq_section"]["entries"]), 5)
        self.assertTrue(all(
            package.get("name") and package.get("description")
            for package in service["packages"]
        ))

        body = response.content.decode("utf-8")
        self.assertIn('aria-label="Breadcrumb"', body)
        self.assertIn(
            f'"@id": "{settings.SITE_URL}/#localbusiness"',
            body,
        )
        self.assertNotIn("Satisfaction Guaranteed", body)
        self.assertNotIn("Happy Adelaide Customers", body)
        self.assertIn("fetchpriority=\"high\"", body)

        anchors = AnchorCollector()
        anchors.feed(body)
        breadcrumb_urls = {
            urlsplit(anchor["href"]).path
            for anchor in anchors.anchors
            if anchor["breadcrumb"]
        }
        self.assertIn(reverse("home"), breadcrumb_urls)
        self.assertIn(reverse("services_home"), breadcrumb_urls)
        self.assert_internal_links_resolve(
            response,
            class_names=("related-service-card", "service-resource-link"),
            include_breadcrumbs=True,
        )

    @patch("core.views._get_service_google_reviews", return_value=[])
    def test_quick_quote_offers_every_defined_service(self, _reviews):
        from quotes.forms import QuickQuoteForm

        service_choices = set(dict(
            QuickQuoteForm.base_fields["service"].choices
        ))
        missing_choices = set(SERVICE_DEFINITIONS) - service_choices
        missing_choices.discard("bathroom-cleaning")
        self.assertFalse(missing_choices)
        self.assertIn("standard-bathroom-cleaning", service_choices)

        response = self.client.get(
            reverse("service_page", args=["bathroom-cleaning-adelaide"])
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["quick_quote_preset_service"],
            "standard-bathroom-cleaning",
        )

    def test_definition_only_services_are_in_the_sitemap(self):
        sitemap = self.client.get(reverse("sitemap_xml")).content.decode("utf-8")
        self.assertIn("/services/kitchen-deep-cleaning-adelaide/", sitemap)
        self.assertIn("/services/standard-bathroom-cleaning-adelaide/", sitemap)

    def test_controlled_adelaide_local_page_has_unique_seo_metadata(self):
        resp = self.client.get("/local/adelaide/aberfoyle-park-5159/")
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode("utf-8")
        self.assertIn("Aberfoyle Park Cleaning Services | YD Commercial Cleaning", body)
        self.assertIn("Professional cleaning services in Aberfoyle Park, Adelaide", body)
        self.assertIn("Aberfoyle Park", body)

    def test_local_pages_use_editorial_design_and_complete_service_catalogue(self):
        response = self.client.get("/local/adelaide/norwood-5067/")
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")

        self.assertIn('class="local-editorial-body"', body)
        self.assertIn("css/pages/local-editorial.css", body)
        self.assertIn("local-services/", body)
        self.assertIn("fetchpriority=\"high\"", body)
        self.assertIn('class="adelaide-process-grid"', body)
        self.assertIn('class="adelaide-faq-item"', body)
        self.assertEqual(body.count("Norwood Cleaning FAQs"), 1)
        self.assertNotIn("Fully Insured Cleaning", body)
        self.assertIn(
            "/local/adelaide/norwood-5067/#quick-quote-suburb",
            body,
        )
        self.assertEqual(
            len(response.context["related_services"]),
            len(response.context["services"]),
        )

        commercial_service = next(
            service
            for service in response.context["related_services"]
            if service["slug"] == "commercial-cleaning-adelaide"
        )
        self.assertEqual(
            commercial_service["url"],
            reverse(
                "service_page",
                args=["commercial-cleaning-adelaide-norwood"],
            ),
        )

    def test_service_location_pages_use_local_hero_and_quote_anchor(self):
        response = self.client.get(
            "/services/commercial-cleaning-adelaide-norwood/"
        )
        self.assertEqual(response.status_code, 200)
        body = response.content.decode("utf-8")

        self.assertIn('class="local-editorial-body"', body)
        self.assertIn("css/pages/local-editorial.css", body)
        self.assertIn("local-services/", body)
        self.assertIn(
            "/services/commercial-cleaning-adelaide-norwood/#quick-quote-service",
            body,
        )
        self.assertEqual(
            body.count('class="yd-quick-quote__form"'),
            1,
        )

    def test_all_adelaide_metro_suburb_pages_are_indexable_and_in_sitemap(self):
        curated = self.client.get("/local/adelaide/aberfoyle-park-5159/")
        self.assertEqual(curated.status_code, 200)
        self.assertIn("index, follow", curated.content.decode("utf-8"))

        wayville = self.client.get("/local/adelaide/wayville-5034/")
        self.assertEqual(wayville.status_code, 200)
        wayville_body = wayville.content.decode("utf-8")
        self.assertIn('content="\nindex, follow\n"', wayville_body)
        self.assertNotIn("noindex", wayville_body)
        self.assertIn(
            f'<link rel="canonical" href="{settings.SITE_URL}/local/adelaide/wayville-5034/">',
            wayville_body,
        )

        metro_suburb = self.client.get("/local/adelaide/melrose-park-5039/")
        self.assertEqual(metro_suburb.status_code, 200)
        self.assertIn(
            "index, follow",
            metro_suburb.content.decode("utf-8"),
        )
        sitemap = self.client.get("/sitemap.xml").content.decode("utf-8")
        self.assertIn(
            f"{settings.SITE_URL}/local/adelaide/melrose-park-5039/",
            sitemap,
        )
        self.assertIn(
            f"{settings.SITE_URL}/local/adelaide/wayville-5034/",
            sitemap,
        )

        for unsupported_url in (
            "/local/adelaide/arkaroola-5732/",
            "/local/adelaide/bulloo-creek-5440/",
            "/local/adelaide/adelaide-5884/",
            "/local/adelaide/melrose-park-5000/",
            "/local/adelaide/not-a-real-location-5000/",
        ):
            with self.subTest(url=unsupported_url):
                self.assertEqual(self.client.get(unsupported_url).status_code, 404)

    def test_adelaide_directory_hub_uses_canonical_path(self):
        hub = self.client.get("/local/adelaide/")
        self.assertEqual(hub.status_code, 200)
        self.assertContains(
            hub,
            f'<link rel="canonical" href="{settings.SITE_URL}/local/adelaide/">',
        )

        legacy_hub = self.client.get("/local/index/adelaide/", follow=False)
        self.assertEqual(legacy_hub.status_code, 301)
        self.assertEqual(legacy_hub["Location"], "/local/adelaide/")

    def test_adelaide_directory_and_letter_pages_list_the_full_metro_inventory(self):
        from core.views import _get_adelaide_areas

        areas = _get_adelaide_areas()
        area_slugs = {area["slug"] for area in areas}
        hub = self.client.get(reverse("local_area_index_default"))

        self.assertEqual(hub.status_code, 200)
        self.assertContains(hub, "Professional Cleaning Services in Adelaide")
        self.assertEqual(
            {area["slug"] for area in hub.context["related_areas"]},
            area_slugs,
        )
        self.assertContains(hub, 'href="/local/adelaide/melrose-park-5039/"')
        self.assertContains(hub, 'href="/local/adelaide/mile-end-5031/"')
        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            url_name = (
                "local_area_index_default"
                if letter == "A"
                else "local_area_index"
            )
            kwargs = {} if letter == "A" else {"letter": letter.lower()}
            self.assertContains(
                hub,
                f'href="{reverse(url_name, kwargs=kwargs)}"',
            )

        for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            with self.subTest(letter=letter):
                url_name = (
                    "local_area_index_default"
                    if letter == "A"
                    else "local_area_index"
                )
                kwargs = {} if letter == "A" else {"letter": letter.lower()}
                letter_url = reverse(url_name, kwargs=kwargs)
                response = self.client.get(letter_url)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.context["current_letter"], letter)
                self.assertContains(response, f'href="{letter_url}"')

                anchors = AnchorCollector()
                anchors.feed(response.content.decode("utf-8"))
                active_letters = [
                    anchor
                    for anchor in anchors.anchors
                    if "active" in anchor["class"].split()
                    and anchor["aria_current"] == "page"
                ]
                self.assertEqual(len(active_letters), 1)
                self.assertEqual(active_letters[0]["text"], letter)

                expected_suburbs = {
                    area["slug"]
                    for area in areas
                    if letter == "A" or area["letter"] == letter
                }
                self.assertEqual(
                    {
                        urlsplit(anchor["href"]).path.rsplit("/", 2)[-2]
                        for anchor in anchors.anchors
                        if "adelaide-suburb-card" in anchor["class"].split()
                    },
                    expected_suburbs,
                )

    def test_suburb_pages_have_working_breadcrumbs_and_valid_nearby_links(self):
        from core.views import _get_adelaide_areas

        adelaide_slugs = {
            area["slug"] for area in _get_adelaide_areas()
        }
        for area_slug in ("aberfoyle-park-5159", "melrose-park-5039"):
            with self.subTest(suburb=area_slug):
                response = self.client.get(
                    reverse("local_suburb_detail", args=[area_slug])
                )
                self.assertEqual(response.status_code, 200)
                self.assertContains(
                    response,
                    f"Cleaning Services Available in "
                    f"{response.context['suburb_name']}",
                )

                anchors = AnchorCollector()
                anchors.feed(response.content.decode("utf-8"))
                breadcrumb_paths = {
                    urlsplit(anchor["href"]).path
                    for anchor in anchors.anchors
                    if anchor["breadcrumb"]
                }
                self.assertIn(reverse("local_area_index_default"), breadcrumb_paths)
                letter = response.context["suburb"]["letter"]
                letter_url = (
                    reverse("local_area_index_default")
                    if letter == "A"
                    else reverse("local_area_index", args=[letter.lower()])
                )
                self.assertIn(letter_url, breadcrumb_paths)
                self.assert_internal_links_resolve(
                    response,
                    class_names=(
                        "adelaide-card-link",
                    ),
                    include_breadcrumbs=True,
                )

                for nearby_area in response.context["nearby_area_links"]:
                    self.assertIn(nearby_area["slug"], adelaide_slugs)
                    self.assertEqual(
                        reverse(
                            "local_suburb_detail",
                            args=[nearby_area["slug"]],
                        ),
                        f"/local/adelaide/{nearby_area['slug']}/",
                    )

    def test_related_service_links_are_canonical_and_resolve(self):
        response = self.client.get(
            reverse("service_page", args=["commercial-cleaning-adelaide"])
        )
        self.assertEqual(response.status_code, 200)

        anchors = AnchorCollector()
        anchors.feed(response.content.decode("utf-8"))
        related_links = [
            anchor
            for anchor in anchors.anchors
            if "related-service-card" in anchor["class"].split()
        ]
        self.assertGreaterEqual(len(related_links), 3)
        self.assertLessEqual(len(related_links), 6)
        self.assertEqual(
            len({anchor["href"] for anchor in related_links}),
            len(related_links),
        )

        for anchor in related_links:
            with self.subTest(href=anchor["href"]):
                linked_page = self.client.get(anchor["href"])
                self.assertEqual(linked_page.status_code, 200)

    def test_adelaide_local_area_sitemap_contains_all_suburb_pages(self):
        from core.views import _get_adelaide_areas

        sitemap = self.client.get("/sitemap.xml").content.decode("utf-8")
        for area in _get_adelaide_areas():
            with self.subTest(suburb=area["slug"]):
                self.assertIn(
                    f"{settings.SITE_URL}/local/adelaide/{area['slug']}/",
                    sitemap,
                )

    def test_related_services_prefer_existing_adelaide_urls(self):
        from core.views import _normalize_related_services

        links = _normalize_related_services(["carpet-steam-cleaning"], "Adelaide")
        self.assertTrue(links)
        self.assertEqual(links[0]["slug"], "carpet-steam-cleaning-adelaide")

    def test_related_services_do_not_link_to_uncurated_location_pages(self):
        from core.views import _normalize_related_services

        links = _normalize_related_services(
            ["carpet-steam-cleaning"],
            "Hallett Cove",
            active_service_slugs={
                "carpet-steam-cleaning-adelaide-hallett-cove",
            },
        )

        self.assertEqual(
            links[0]["slug"],
            "carpet-steam-cleaning-adelaide",
        )

    def test_standard_bathroom_page_has_unique_indexable_metadata(self):
        bathroom = self.client.get(
            "/services/bathroom-cleaning-adelaide/"
        ).content.decode("utf-8")
        standard = self.client.get(
            "/services/standard-bathroom-cleaning-adelaide/"
        ).content.decode("utf-8")

        title_pattern = r"<title>\s*(.*?)\s*</title>"
        description_pattern = (
            r'<meta\s+name="description"\s+content="(.*?)"\s*/?>'
        )
        def metadata_value(pattern, content):
            match = re.search(
                pattern,
                content,
                re.IGNORECASE | re.DOTALL,
            )
            self.assertIsNotNone(match)
            return match.group(1).strip()

        bathroom_title = metadata_value(title_pattern, bathroom)
        standard_title = metadata_value(title_pattern, standard)
        bathroom_description = metadata_value(
            description_pattern,
            bathroom,
        )
        standard_description = metadata_value(
            description_pattern,
            standard,
        )

        self.assertNotEqual(standard_title, bathroom_title)
        self.assertNotEqual(standard_description, bathroom_description)
        self.assertIn("Standard Bathroom Cleaning Adelaide", standard_title)

    def test_header_links_directly_to_the_canonical_local_area_hub(self):
        response = self.client.get(reverse("home"))
        anchors = AnchorCollector()
        anchors.feed(response.content.decode("utf-8"))
        local_links = [
            anchor["href"]
            for anchor in anchors.anchors
            if anchor["href"].startswith("/local")
        ]

        self.assertGreaterEqual(
            local_links.count(reverse("local_area_index_default")),
            2,
        )
        self.assertNotIn("/local/", local_links)

    def test_canonical_url_uses_configured_preferred_domain(self):
        from core.templatetags.seo_tags import canonical_url
        from django.test import RequestFactory
        from django.conf import settings

        request = RequestFactory().get("/services/commercial-cleaning-adelaide/", HTTP_HOST="www.example.com")
        url = canonical_url({"request": request})
        self.assertEqual(url, f"{settings.SITE_URL}/services/commercial-cleaning-adelaide/")

    def test_service_page_accepts_adelaide_url_variants(self):
        resp = self.client.get("/services/commercial-cleaning-adelaide/")
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode("utf-8")
        self.assertIn("Commercial Cleaning", body)

    def test_base_service_urls_redirect_to_adelaide_canonical(self):
        service_slugs = (
            "bathroom-cleaning",
            "carpet-cleaning",
            "exit-cleaning",
            "window-cleaning",
            "inspection-cleaning",
            "house-cleaning",
        )
        for service_slug in service_slugs:
            with self.subTest(service_slug=service_slug):
                response = self.client.get(
                    f"/services/{service_slug}/",
                    follow=False,
                )
                self.assertEqual(response.status_code, 301)
                self.assertEqual(
                    response["Location"],
                    f"/services/{service_slug}-adelaide/",
                )

    def test_reported_legacy_public_urls_redirect_to_canonical_destinations(self):
        legacy_cases = [
            ("/privacy-policy/", "/privacy/", 301),
            (
                "/residential-cleaning-norwood/",
                "/services/house-cleaning-adelaide-norwood/",
                301,
            ),
        ]
        for source_url, destination_url, status_code in legacy_cases:
            with self.subTest(source_url=source_url):
                response = self.client.get(source_url, follow=False)
                self.assertEqual(response.status_code, status_code)
                self.assertEqual(response["Location"], destination_url)
                final_response = self.client.get(destination_url, follow=False)
                self.assertEqual(final_response.status_code, 200)

    def test_legacy_service_location_urls_redirect_to_adelaide_canonical(self):
        legacy_cases = [
            ("/services/carpet-steam-cleaning-glenelg/", "/services/carpet-steam-cleaning-adelaide-glenelg/"),
            ("/services/carpet-steam-cleaning-norwood/", "/services/carpet-steam-cleaning-adelaide-norwood/"),
            ("/services/carpet-steam-cleaning-prospect/", "/services/carpet-steam-cleaning-adelaide-prospect/"),
            ("/services/carpet-steam-cleaning-modbury/", "/services/carpet-steam-cleaning-adelaide-modbury/"),
            (
                "/services/end-of-lease-cleaning-north-adelaide/",
                "/services/end-of-lease-cleaning-adelaide-north-adelaide/",
            ),
            (
                "/services/bathroom-deep-cleaning-adelaide-north-adelaide/",
                "/services/standard-bathroom-cleaning-adelaide-north-adelaide/",
            ),
        ]

        for legacy_url, canonical_url in legacy_cases:
            with self.subTest(legacy_url=legacy_url):
                resp = self.client.get(legacy_url, follow=False)
                self.assertEqual(resp.status_code, 301)
                self.assertEqual(resp["Location"], canonical_url)

    def test_unknown_legacy_service_urls_return_404_instead_of_redirecting(self):
        response = self.client.get(
            "/not-a-real-cleaning-service/",
            follow=False,
        )
        self.assertEqual(response.status_code, 404)

    @override_settings(DEBUG=False)
    def test_unknown_url_uses_lightweight_noindex_404_page(self):
        response = self.client.get("/this-page-does-not-exist/")
        self.assertEqual(response.status_code, 404)
        body = response.content.decode("utf-8")
        self.assertIn("ERROR 404", body)
        self.assertIn('content="noindex, nofollow"', body)

    def test_canonical_service_urls_remain_200_and_self_referential(self):
        canonical_urls = [
            "/services/carpet-steam-cleaning-adelaide-glenelg/",
            "/services/carpet-steam-cleaning-adelaide-norwood/",
            "/services/carpet-steam-cleaning-adelaide-prospect/",
            "/services/carpet-steam-cleaning-adelaide-modbury/",
        ]

        for canonical_url in canonical_urls:
            with self.subTest(canonical_url=canonical_url):
                resp = self.client.get(canonical_url, follow=False)
                self.assertEqual(resp.status_code, 200)
                self.assertIn(
                    f'<link rel="canonical" href="{settings.SITE_URL}{canonical_url}">',
                    resp.content.decode("utf-8"),
                )

                redirected = self.client.get(canonical_url, follow=True)
                self.assertEqual(redirected.status_code, 200)
                self.assertEqual(redirected.redirect_chain, [])

    def test_service_location_metadata_is_unique_and_self_referential(self):
        glenelg = self.client.get(
            "/services/carpet-steam-cleaning-adelaide-glenelg/"
        )
        norwood = self.client.get(
            "/services/carpet-steam-cleaning-adelaide-norwood/"
        )

        self.assertEqual(glenelg.status_code, 200)
        self.assertEqual(norwood.status_code, 200)
        self.assertNotEqual(
            glenelg.context["service"]["meta_description"],
            norwood.context["service"]["meta_description"],
        )
        self.assertIn(
            "Carpet Steam Cleaning in Glenelg",
            glenelg.content.decode("utf-8"),
        )
        self.assertIn(
            "Carpet Steam Cleaning in Norwood",
            norwood.content.decode("utf-8"),
        )
        self.assertIn(
            f'<link rel="canonical" href="{settings.SITE_URL}/services/carpet-steam-cleaning-adelaide-glenelg/">',
            glenelg.content.decode("utf-8"),
        )

    def test_sitemap_uses_adelaide_prefixed_local_service_urls(self):
        sitemap = self.client.get("/sitemap.xml").content.decode("utf-8")
        self.assertIn("/services/carpet-steam-cleaning-adelaide-glenelg/", sitemap)
        self.assertNotIn("/services/carpet-steam-cleaning-glenelg/", sitemap)

    def test_sitemap_and_local_area_urls_use_canonical_routes(self):
        sitemap = self.client.get("/sitemap.xml").content.decode("utf-8")
        self.assertIn(
            f"<loc>{settings.SITE_URL}/local/adelaide/</loc>",
            sitemap,
        )
        self.assertNotIn(
            f"<loc>{settings.SITE_URL}/local/index/adelaide/</loc>",
            sitemap,
        )


class PublicBookingWorkflowTests(TestCase):
    def booking_data(self, workflow_key):
        return {
            "workflow_key": workflow_key,
            "name": "Booking Customer",
            "email": "booking.public@example.com",
            "phone": "0400000000",
            "service_type": "Office Cleaning",
            "booking_date": (timezone.localdate() + timedelta(days=5)).isoformat(),
            "booking_time": "10:00",
            "address": "1 King Street, Adelaide SA 5000",
            "notes": "Please call on arrival.",
        }

    def test_public_booking_page_renders_the_public_customer_fields(self):
        response = self.client.get(reverse("booking"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-analytics-form="booking"')
        self.assertTrue(response.context["form"].is_bound is False)
        for field in ("name", "email", "phone", "workflow_key"):
            self.assertIn(field, response.context["form"].fields)
        self.assertEqual(response.context["form"].fields["address"].label, "Full address")

    @patch("google_reviews.calendar_utils.create_or_update_booking_event")
    @patch("core.views.send_booking_request_email", return_value=True)
    def test_replaying_public_booking_does_not_duplicate_or_repeat_side_effects(
        self, send_email, calendar_sync
    ):
        form_page = self.client.get(reverse("booking"))
        workflow_key = form_page.context["form"]["workflow_key"].value()
        data = self.booking_data(workflow_key)

        mark_public_email_verified(self.client, data["email"])
        first = self.client.post(reverse("booking"), data, follow=True)
        mark_public_email_verified(self.client, data["email"])
        second = self.client.post(reverse("booking"), data, follow=True)

        self.assertRedirects(first, reverse("home"))
        self.assertRedirects(second, reverse("home"))
        self.assertContains(first, "analytics-booking-success")
        self.assertContains(second, "analytics-booking-success")
        self.assertEqual(Booking.objects.count(), 1)
        self.assertEqual(Customer.objects.count(), 1)
        self.assertEqual(Booking.objects.get().suburb_postcode, "")
        send_email.assert_called_once()
        calendar_sync.assert_called_once()

    @patch("core.views.create_booking", side_effect=RuntimeError("private failure"))
    def test_booking_failure_rolls_back_customer_and_hides_exception(self, _create_booking):
        form_page = self.client.get(reverse("booking"))
        data = self.booking_data(
            form_page.context["form"]["workflow_key"].value()
        )
        mark_public_email_verified(self.client, data["email"])

        response = self.client.post(reverse("booking"), data)

        self.assertEqual(response.status_code, 500)
        self.assertContains(response, "We couldn&#x27;t complete your booking request", status_code=500)
        self.assertNotContains(response, "private failure", status_code=500)
        self.assertEqual(Customer.objects.count(), 0)
        self.assertEqual(Booking.objects.count(), 0)
