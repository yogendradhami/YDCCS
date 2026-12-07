from django.test import TestCase
from django.urls import reverse

from blog.models import BlogPost
from core.search import clear_public_search_index_cache
from services.models import Service


class PublicSiteSearchTests(TestCase):
    def setUp(self):
        clear_public_search_index_cache()

    def test_search_suggestions_response_is_not_indexable(self):
        response = self.client.get(reverse("site_search_suggestions"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertEqual(
            response["X-Robots-Tag"],
            "noindex, nofollow",
        )

    def test_search_finds_published_article_body_not_only_its_title(self):
        article = BlogPost.objects.create(
            title="Practical Cleaning Notes",
            slug="practical-cleaning-notes",
            excerpt="Advice for maintaining a clean property.",
            content=(
                "<p>Zirconium grout restoration needs a careful "
                "surface treatment.</p>"
            ),
            published=True,
        )
        BlogPost.objects.create(
            title="Private Draft",
            slug="private-draft",
            content="Zirconium grout restoration is mentioned here.",
            published=False,
        )

        response = self.client.get(
            reverse("site_search_suggestions"),
            {"q": "zirconium gruot"},
        )

        self.assertEqual(response.status_code, 200)
        results = response.json()["results"]
        article_result = next(
            result
            for result in results
            if result["url"] == reverse(
                "blog_detail",
                kwargs={"blog_slug": article.slug},
            )
        )
        self.assertEqual(article_result["title"], article.title)
        self.assertNotIn("<p>", article_result["snippet"])
        self.assertNotIn(
            reverse("blog_detail", kwargs={"blog_slug": "private-draft"}),
            [result["url"] for result in results],
        )

    def test_search_matches_service_overview_content(self):
        service = Service.objects.create(
            slug="specialist-floor-care",
            name="Specialist Floor Care",
            description="Cleaning for resilient commercial floors.",
            overview="Polymer encapsulation protects high-traffic surfaces.",
            hero_image="",
        )

        response = self.client.get(
            reverse("site_search_suggestions"),
            {"q": "polymer encapsulation"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(
            service.get_absolute_url(),
            [result["url"] for result in response.json()["results"]],
        )

    def test_search_results_page_renders_full_text_matches(self):
        BlogPost.objects.create(
            title="Cleaning Journal",
            slug="cleaning-journal",
            content="Microfibre encapsulation improves fine-dust removal.",
            published=True,
        )

        response = self.client.get(
            reverse("site_search"),
            {"q": "microfibre encapsulation"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Cleaning Journal")
        self.assertContains(response, "noindex, follow")
