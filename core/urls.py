# ====================================================
# YD Commercial Cleaning Services
# File: core/urls.py
# Purpose: Main website URL routing
# ====================================================
from django.http import HttpResponse
from django.urls import path
from django.views.generic import RedirectView
from django.core.cache import cache
from django.conf import settings
from django.db import DatabaseError
import logging
from pathlib import Path
import xml.etree.ElementTree as ElementTree


from .views import (
    about,
    booking_terms,
    blog,
    cleaning_services_video,
    customer_testimonial_video,
    careers,
    case_studies,
    contact,
    
    eco_friendly_cleaning,
    emergency_cleaning,
    faq,
    guide_detail,
    guides,
    home,
    insurance,
    local_area_index,
    local_services,
    pricing,
    quote_image_upload,
    referral_program,
    resources,
    testimonials,
    testimonial_video_watch_page,
    robots_txt,
    rss_xml,
    service_page,
    services_list,
    team,
    terms,
    privacy,
    legal,
    local_suburb_detail,
    booking,
    legacy_service_redirect,
    marketing_signup,
    

)
from .views_append import blog_detail
from .search import search_results, search_suggestions



from django.contrib.sitemaps.views import sitemap as django_sitemap
from .sitemaps import sitemaps


logger = logging.getLogger(__name__)
SITEMAP_CACHE_KEY = "sitemap:response:v6"
SITEMAP_CACHE_TIMEOUT = 24 * 60 * 60
FALLBACK_SITEMAP_GROUPS = (
    "static",
    "services_index",
    "adelaide_local_areas",
    "adelaide_local_index",
    "adelaide_local_letters",
    "guides",
)


def _fallback_sitemap_locations():
    locations = set()
    for group in FALLBACK_SITEMAP_GROUPS:
        sitemap = sitemaps[group]()
        locations.update(
            f"{settings.SITE_URL}{sitemap.location(item)}"
            for item in sitemap.items()
        )
    return sorted(locations)


def _static_sitemap_fallback():
    namespace = "http://www.sitemaps.org/schemas/sitemap/0.9"
    ElementTree.register_namespace("", namespace)
    root = ElementTree.Element(f"{{{namespace}}}urlset")
    for location in _fallback_sitemap_locations():
        url = ElementTree.SubElement(root, f"{{{namespace}}}url")
        ElementTree.SubElement(url, f"{{{namespace}}}loc").text = location
    return ElementTree.tostring(
        root,
        encoding="utf-8",
        xml_declaration=True,
    )


def _include_public_sitemap_urls(content):
    namespace = "http://www.sitemaps.org/schemas/sitemap/0.9"
    ElementTree.register_namespace("", namespace)
    root = ElementTree.fromstring(content)
    existing_urls = {
        node.text
        for node in root.findall(f"{{{namespace}}}url/{{{namespace}}}loc")
    }
    for location in _fallback_sitemap_locations():
        if location in existing_urls:
            continue
        url = ElementTree.SubElement(root, f"{{{namespace}}}url")
        ElementTree.SubElement(url, f"{{{namespace}}}loc").text = location
    return ElementTree.tostring(
        root,
        encoding="utf-8",
        xml_declaration=True,
    )


def _cached_or_proposed_sitemap():
    try:
        cached_content = cache.get(SITEMAP_CACHE_KEY)
    except Exception:
        logger.exception("Unable to read cached sitemap")
        cached_content = None
    if isinstance(cached_content, bytes):
        return cached_content
    if isinstance(cached_content, str):
        return cached_content.encode("utf-8")

    proposed_path = Path(settings.BASE_DIR) / "proposed_recovered_sitemap.xml"
    if proposed_path.is_file():
        proposed_content = proposed_path.read_bytes()
        try:
            ElementTree.fromstring(proposed_content)
            return _include_public_sitemap_urls(proposed_content)
        except ElementTree.ParseError:
            logger.error("Invalid proposed sitemap fallback: %s", proposed_path)

    return _static_sitemap_fallback()


def _prepare_sitemap_response(response):
    response.headers.pop("X-Robots-Tag", None)
    response["Content-Type"] = "application/xml"
    return response


def sitemap_view(request):
    try:
        response = django_sitemap(
            request,
            sitemaps=sitemaps,
        )
    except DatabaseError:
        logger.exception("Database unavailable while generating sitemap")
        fallback = _cached_or_proposed_sitemap()
        response = HttpResponse(fallback, content_type="application/xml")
    else:
        if hasattr(response, "render"):
            response.render()
        try:
            cache.set(
                SITEMAP_CACHE_KEY,
                response.content,
                timeout=SITEMAP_CACHE_TIMEOUT,
            )
        except Exception:
            logger.exception("Unable to cache generated sitemap")
    return _prepare_sitemap_response(response)


urlpatterns = [
    # Login redirect for convenience
    path("login/", RedirectView.as_view(url="/dashboard/login/", permanent=False), name="login_redirect"),
    
    # Main pages
    path("", home, name="home"),
    path(
        "quote/images/upload/",
        quote_image_upload,
        name="quote_image_upload",
    ),
    path(
        "newsletter/subscribe/",
        marketing_signup,
        name="marketing_signup",
    ),
    path("about/", about, name="about"),
    path("pricing/", pricing, name="pricing"),
    path("team/", team, name="team"),
    path("contact/", contact, name="contact"),
    path("careers/", careers, name="careers"),
    path("terms/", terms, name="terms"),
    path("privacy/", privacy, name="privacy"),
    path(
        "privacy-policy/",
        RedirectView.as_view(url="/privacy/", permanent=True),
        name="privacy_policy_redirect",
    ),
    path("booking-terms/", booking_terms, name="booking_terms"),
    path("legal/", legal, name="legal"),
    path("resources/", resources, name="resources"),
    path("testimonials/", testimonials, name="testimonials"),
    path("guides/", guides, name="guides"),
    path("guides/<slug:guide_slug>/", guide_detail, name="guide_detail"),
    path("case-studies/", case_studies, name="case_studies"),
    path("faq/", faq, name="faq"),
    path("blog/", blog, name="blog"),
    path("blog/<slug:blog_slug>/", blog_detail, name="blog_detail"),

    path("insurance/", insurance, name="insurance"),
    path("referral-program/", referral_program, name="referral_program"),
    path("eco-friendly-cleaning/", eco_friendly_cleaning, name="eco_friendly_cleaning"),
    path("emergency-cleaning/", emergency_cleaning, name="emergency_cleaning"),
    path("rss.xml", rss_xml, name="rss_xml"),
    path("booking/", booking, name="booking"),

    # SEO files
    path("robots.txt", robots_txt, name="robots_txt"),
    path("sitemap.xml", sitemap_view, name="sitemap_xml"),
    path("services/", services_list, name="services_home"),
    path(
        "search/suggestions/",
        search_suggestions,
        name="site_search_suggestions",
    ),
    path("search/", search_results, name="site_search"),
    path("local/", local_services, name="local_services"),
    path(
        "local/adelaide/",
        local_area_index,
        {"letter": "a"},
        name="local_area_index_default",
    ),
    path(
        "local/index/adelaide/",
        RedirectView.as_view(
            pattern_name="local_area_index_default",
            permanent=True,
        ),
    ),
    path(
        "local/index/adelaide/<slug:letter>/",
        local_area_index,
        name="local_area_index",
    ),
    path(
        "local/adelaide/<slug:area_slug>/",
        local_suburb_detail,
        name="local_suburb_detail",
    ),
    # SEO service pages
    path(
        "services/<slug:service_slug>/",
        service_page,
        name="service_page"
    ),

    # Redirect old service URLs to canonical /services/ URLs
    path(
        "<slug:service_slug>/",
        legacy_service_redirect,
        name="legacy_service_redirect"
    ),
    path(
        "videos/cleaning-services-adelaide/",
        cleaning_services_video,
        name="cleaning_services_video",
    ),
    path(
        "videos/customer-testimonial/",
        customer_testimonial_video,
        name="customer_testimonial_video",
    ),
    path(
        "videos/testimonial/<int:video_id>/",
        testimonial_video_watch_page,
        name="testimonial_video_watch",
    ),
]
