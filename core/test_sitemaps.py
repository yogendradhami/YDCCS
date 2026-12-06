from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.test import TestCase
from django.utils import timezone

from blog.models import BlogPost
from core.sitemaps import (
    AdelaideLocalAreaSitemap,
    AdelaideLocalIndexSitemap,
    AdelaideLocalLetterSitemap,
    BlogPostSitemap,
    GuideSitemap,
    LocalServiceSitemap,
    ServiceDetailSitemap,
    ServicesIndexSitemap,
    StaticViewSitemap,
    _base_service_slug_for_local_page,
    service_page_slugs,
)
from services.models import Service
from core.seo_data import (
    LOCATION_ALIASES,
    SERVICE_DEFINITIONS,
    get_curated_service_location_slugs,
)


class CuratedServiceLocationIndexingTests(TestCase):
    def test_static_sitemap_contains_the_explicit_public_page_inventory(self):
        self.assertSetEqual(
            set(StaticViewSitemap().items()),
            {
                "home",
                "about",
                "pricing",
                "team",
                "contact",
                "careers",
                "resources",
                "terms",
                "privacy",
                "booking_terms",
                "legal",
                "referral_program",
                "testimonials",
                "guides",
                "case_studies",
                "faq",
                "insurance",
                "eco_friendly_cleaning",
                "emergency_cleaning",
                "blog",
                "cleaning_services_video",
                "customer_testimonial_video",
                "booking",
                "reviews",
                "google_reviews",
                "gallery",
                "cleaning_game:challenge",
                "corporate:home",
                "corporate:proposal",
                "corporate:team_contact",
                "corporate:multi_site",
            },
        )
        for item in StaticViewSitemap().items():
            with self.subTest(item=item):
                self.assertTrue(StaticViewSitemap().location(item).startswith("/"))

    def test_service_locations_follow_the_curated_profile(self):
        locations = get_curated_service_location_slugs("bathroom-cleaning")

        self.assertIn("glenelg", locations)
        self.assertIn("prospect", locations)
        self.assertNotIn("aldgate", locations)

    def test_standard_bathroom_uses_curated_bathroom_locations(self):
        locations = get_curated_service_location_slugs("standard-bathroom-cleaning")

        self.assertIn("glenelg", locations)
        self.assertIn("prospect", locations)
        self.assertNotIn("aldgate", locations)

    def test_generated_sitemap_uses_only_curated_service_locations(self):
        class ServiceRows:
            def values_list(self, *args, **kwargs):
                return [
                    f"{service_slug}-adelaide"
                    for service_slug in SERVICE_DEFINITIONS
                ] + ["standard-bathroom-cleaning-adelaide"]

        service_page_slugs.cache_clear()
        try:
            with patch("core.sitemaps.Service.objects.filter", return_value=ServiceRows()):
                slugs = set(service_page_slugs())
        finally:
            service_page_slugs.cache_clear()

        expected_slugs = {
            f"{service_slug}-{location_slug}"
            for service_slug in (
                f"{service_slug}-adelaide"
                for service_slug in SERVICE_DEFINITIONS
            )
            for location_slug in get_curated_service_location_slugs(
                service_slug.removesuffix("-adelaide")
            )
        }
        expected_slugs.update(
            f"standard-bathroom-cleaning-adelaide-{location_slug}"
            for location_slug in get_curated_service_location_slugs(
                "standard-bathroom-cleaning"
            )
        )
        self.assertSetEqual(slugs, expected_slugs)
        self.assertEqual(len(slugs), 242)
        self.assertIn("carpet-steam-cleaning-adelaide-glenelg", slugs)
        self.assertNotIn("carpet-steam-cleaning-adelaide-aldgate", slugs)
        self.assertIn("standard-bathroom-cleaning-adelaide-glenelg", slugs)
        self.assertNotIn("standard-bathroom-cleaning-adelaide-aldgate", slugs)


class LocalServiceSitemapPerformanceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.updated_at = timezone.now()
        cls.service = Service.objects.create(
            slug="carpet-steam-cleaning-adelaide",
            name="Carpet Steam Cleaning",
            description="Professional carpet steam cleaning.",
            overview="Professional carpet steam cleaning in Adelaide.",
            hero_image="services/carpet-steam-cleaning.jpg",
            is_active=True,
        )
        Service.objects.filter(pk=cls.service.pk).update(
            updated_at=cls.updated_at
        )
        cls.service.refresh_from_db()

    def setUp(self):
        self.service_slugs_patcher = patch(
            "core.sitemaps.service_page_slugs",
            return_value=[
                "carpet-steam-cleaning-adelaide-glenelg",
                "carpet-steam-cleaning-adelaide-norwood",
            ],
        )
        self.service_slugs_patcher.start()

    def tearDown(self):
        self.service_slugs_patcher.stop()

    def test_local_page_slug_removes_only_the_final_area_suffix(self):
        self.assertEqual(
            _base_service_slug_for_local_page(
                "carpet-steam-cleaning-adelaide-glenelg"
            ),
            "carpet-steam-cleaning-adelaide",
        )
        self.assertEqual(
            _base_service_slug_for_local_page(
                "carpet-steam-cleaning-adelaide-adelaide-cbd"
            ),
            "carpet-steam-cleaning-adelaide",
        )

    def test_items_load_service_lastmod_values_with_one_query(self):
        sitemap = LocalServiceSitemap()

        with self.assertNumQueries(1):
            items = sitemap.items()

        self.assertTrue(items)
        self.assertEqual(
            sitemap.lastmod("carpet-steam-cleaning-adelaide-glenelg"),
            self.updated_at,
        )
        self.assertEqual(
            ServiceDetailSitemap().lastmod(self.service),
            self.updated_at,
        )
        self.assertIsNone(
            ServiceDetailSitemap().lastmod("generated-static-service-adelaide")
        )

    def test_base_service_record_uses_adelaide_canonical_sitemap_url(self):
        base_service = Service(
            slug="house-cleaning",
            name="House Cleaning",
            description="Professional house cleaning.",
            overview="Professional house cleaning in Adelaide.",
            hero_image="services/house-cleaning.jpg",
            is_active=True,
        )
        self.assertEqual(
            ServiceDetailSitemap().location(base_service),
            "/services/house-cleaning-adelaide/",
        )

    def test_lastmod_does_not_query_database_for_each_local_url(self):
        sitemap = LocalServiceSitemap()
        sitemap.items()

        sample_items = [
            "carpet-steam-cleaning-adelaide-glenelg",
            "carpet-steam-cleaning-adelaide-norwood",
            "carpet-steam-cleaning-adelaide-prospect",
            "carpet-steam-cleaning-adelaide-adelaide-cbd",
        ]

        with self.assertNumQueries(0):
            dates = [sitemap.lastmod(item) for item in sample_items]

        self.assertTrue(all(date == self.updated_at for date in dates))

    def test_unknown_service_has_no_fabricated_lastmod(self):
        sitemap = LocalServiceSitemap()
        sitemap.items()

        with self.assertNumQueries(0):
            lastmod = sitemap.lastmod("unknown-service-glenelg")

        self.assertIsNone(lastmod)


class PublicContentSitemapTests(TestCase):
    def test_adelaide_local_area_sitemap_covers_the_metro_suburb_inventory(self):
        from core.views import _get_adelaide_areas

        areas = _get_adelaide_areas()
        sitemap = AdelaideLocalAreaSitemap()
        items = sitemap.items()

        self.assertEqual(items, [area["slug"] for area in areas])
        self.assertGreater(len(items), 500)
        self.assertEqual(
            sitemap.location("melrose-park-5039"),
            "/local/adelaide/melrose-park-5039/",
        )

    def test_sitemaps_use_the_configured_canonical_domain(self):
        sitemap = StaticViewSitemap()
        self.assertEqual(sitemap.get_domain(), settings.SITE_URL.split("://", 1)[1])
        self.assertIn("booking", sitemap.items())
        self.assertEqual(sitemap.location("booking"), "/booking/")
        self.assertEqual(sitemap.priority("booking"), 0.8)

    def test_service_sitemap_paths_are_not_redirect_sources(self):
        from core.views import _get_canonical_service_redirect_path

        for sitemap in (ServiceDetailSitemap(), LocalServiceSitemap()):
            for item in sitemap.items():
                path = sitemap.location(item)
                service_slug = path.rstrip("/").rsplit("/", 1)[-1]
                canonical_path = _get_canonical_service_redirect_path(
                    service_slug
                )
                with self.subTest(path=path):
                    self.assertIn(
                        canonical_path,
                        (None, path),
                    )

    def test_static_sitemaps_do_not_fabricate_lastmod_values(self):
        for sitemap in (
            StaticViewSitemap(),
            ServicesIndexSitemap(),
            AdelaideLocalAreaSitemap(),
            AdelaideLocalIndexSitemap(),
            AdelaideLocalLetterSitemap(),
            GuideSitemap(),
        ):
            with self.subTest(sitemap=type(sitemap).__name__):
                self.assertFalse(hasattr(sitemap, "lastmod"))

        service_sitemap = ServiceDetailSitemap()
        self.assertIsNone(
            service_sitemap.lastmod("static-service-definition-adelaide")
        )

    def test_database_backed_sitemaps_use_real_updated_at(self):
        updated_at = timezone.now() - timedelta(days=30)
        post = BlogPost.objects.create(
            title="Recently updated cleaning guide",
            slug="recently-updated-cleaning-guide",
            content="Published content.",
            published=True,
        )
        BlogPost.objects.filter(pk=post.pk).update(updated_at=updated_at)
        post.refresh_from_db()

        self.assertEqual(BlogPostSitemap().lastmod(post), updated_at)

    def test_guides_sitemap_contains_only_existing_public_guides(self):
        sitemap = GuideSitemap()
        self.assertEqual(
            set(sitemap.items()),
            {
                "end-of-lease-checklist",
                "office-checklist",
                "maintenance-schedule",
                "post-construction-checklist",
                "residential-checklist",
                "window-glass-guide",
            },
        )
        self.assertTrue(
            all(
                sitemap.location(item).startswith("/guides/")
                for item in sitemap.items()
            )
        )

    def test_blog_sitemap_excludes_unpublished_posts(self):
        published = BlogPost.objects.create(
            title="Published cleaning guide",
            slug="published-cleaning-guide",
            content="Published content.",
            published=True,
        )
        BlogPost.objects.create(
            title="Draft cleaning guide",
            slug="draft-cleaning-guide",
            content="Draft content.",
            published=False,
        )

        sitemap = BlogPostSitemap()
        self.assertEqual(list(sitemap.items()), [published])
        self.assertEqual(
            sitemap.location(published),
            "/blog/published-cleaning-guide/",
        )
