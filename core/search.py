import re
import time
import unicodedata
from difflib import get_close_matches
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from threading import RLock

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET

from gallery.models import GalleryItem
from reviews.models import Review
from services.models import Service

from .faq_data import FAQ_PAGE_CONFIG
from .models import TeamMember
from .seo_data import SERVICE_DEFINITIONS


SEARCH_INDEX_TTL_SECONDS = 180
_search_index_lock = RLock()
_search_index_cache = None

STATIC_PAGE_INFO = {
    "home": ("Home", "home.html"),
    "about": ("About YD Commercial Cleaning", "pages/about.html"),
    "pricing": ("Cleaning Service Pricing", "pages/pricing.html"),
    "team": ("Meet the Cleaning Team", "pages/team.html"),
    "contact": ("Contact YD Commercial Cleaning", "contact.html"),
    "careers": ("Cleaning Careers", "pages/careers.html"),
    "resources": ("Cleaning Resources", "pages/resources.html"),
    "terms": ("Terms and Conditions", "pages/terms.html"),
    "privacy": ("Privacy Policy", "pages/privacy.html"),
    "booking_terms": ("Booking Terms", "pages/booking_terms.html"),
    "legal": ("Legal Information", "pages/legal.html"),
    "referral_program": ("Referral Program", "pages/referral_program.html"),
    "testimonials": ("Customer Testimonials", "pages/testimonials.html"),
    "guides": ("Cleaning Guides", "pages/guides.html"),
    "case_studies": ("Cleaning Case Studies", "pages/case-studies.html"),
    "faq": ("Frequently Asked Questions", "pages/faq.html"),
    "insurance": ("Cleaning Insurance Information", "pages/insurance.html"),
    "eco_friendly_cleaning": (
        "Eco-Friendly Cleaning",
        "pages/eco_friendly_cleaning.html",
    ),
    "emergency_cleaning": (
        "Emergency Cleaning",
        "pages/emergency_cleaning.html",
    ),
    "blog": ("Cleaning Blog and Tips", "pages/blog.html"),
    "cleaning_services_video": ("Cleaning Services Video", ""),
    "customer_testimonial_video": ("Customer Testimonial Videos", ""),
    "booking": ("Book a Cleaning Service", ""),
    "reviews": ("Customer Reviews", ""),
    "google_reviews": ("Google Reviews", ""),
    "gallery": ("Cleaning Gallery", "gallery/gallery.html"),
    "corporate:home": (
        "Corporate Cleaning Services",
        "pages/corporate/corporate.html",
    ),
    "corporate:proposal": (
        "Corporate Cleaning Proposal",
        "pages/corporate/proposal.html",
    ),
    "corporate:team_contact": (
        "Corporate Team Contact",
        "pages/corporate/team_contact.html",
    ),
    "corporate:multi_site": (
        "Multi-Site Cleaning Services",
        "pages/corporate/multi_site.html",
    ),
}

TOKEN_RE = re.compile(r"[a-z0-9]+")
TEMPLATE_TAG_RE = re.compile(r"\{%.*?%\}|\{\{.*?\}\}|\{#.*?#\}", re.DOTALL)
SCRIPT_STYLE_RE = re.compile(
    r"<(script|style|noscript)\b[^>]*>.*?</\1\s*>",
    re.IGNORECASE | re.DOTALL,
)
STOP_WORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from",
    "in", "is", "it", "of", "on", "or", "the", "to", "with",
}


class _VisibleTextParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript"}:
            self.hidden_depth += 1
            return
        if self.hidden_depth:
            return
        for name, value in attrs:
            if name in {"alt", "aria-label", "placeholder", "title"} and value:
                self.parts.append(value)

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript"} and self.hidden_depth:
            self.hidden_depth -= 1

    def handle_data(self, data):
        if not self.hidden_depth and data.strip():
            self.parts.append(data)


def _visible_html_text(value):
    parser = _VisibleTextParser()
    parser.feed(str(value or ""))
    return " ".join(" ".join(parser.parts).split())


@lru_cache(maxsize=64)
def _template_text(template_name):
    if not template_name:
        return ""
    template_path = Path(settings.BASE_DIR) / "templates" / template_name
    if not template_path.is_file():
        return ""
    source = template_path.read_text(encoding="utf-8")
    source = SCRIPT_STYLE_RE.sub(" ", source)
    source = TEMPLATE_TAG_RE.sub(" ", source)
    parser = _VisibleTextParser()
    parser.feed(source)
    return " ".join(" ".join(parser.parts).split())


def _flatten_search_text(value):
    if isinstance(value, dict):
        return " ".join(
            _flatten_search_text(item)
            for item in value.values()
        )
    if isinstance(value, (list, tuple, set)):
        return " ".join(_flatten_search_text(item) for item in value)
    if value is None or isinstance(value, bool):
        return ""
    return str(value)


def _add_document(documents, title, url, category, content=""):
    if title and url:
        documents.append(
            {
                "title": str(title),
                "url": str(url),
                "category": str(category),
                "content": str(content or ""),
            }
        )


def _build_public_search_documents():
    from .sitemaps import (
        AdelaideLocalLetterSitemap,
        BlogPostSitemap,
        GuideSitemap,
        LocalServiceSitemap,
        ServicesIndexSitemap,
        StaticViewSitemap,
        TestimonialVideoSitemap,
        _base_service_slug_for_local_page,
    )
    from .views import (
        ADELAIDE_LOCAL_AREAS,
        ADELAIDE_LOCAL_CONTENT,
        _get_adelaide_areas,
    )

    documents = []

    for page_name in StaticViewSitemap().items():
        title, template_name = STATIC_PAGE_INFO.get(
            page_name,
            (page_name.split(":")[-1].replace("_", " ").title(), ""),
        )
        _add_document(
            documents,
            title,
            reverse(page_name),
            "Page",
            _template_text(template_name),
        )

    services = {}
    for service in Service.objects.filter(is_active=True).order_by("name", "slug"):
        service_slug = service.slug.removesuffix("-adelaide")
        content = _flatten_search_text(
            {
                "description": service.description,
                "overview": service.overview,
                "introduction": service.introduction,
                "ideal_for": service.ideal_for,
                "industries": service.industries,
                "process": service.process,
                "faqs": service.faqs,
                "problems": service.problems,
                "included": service.included,
                "packages": service.packages,
            }
        )
        services[service_slug] = (service.name, content)
        _add_document(
            documents,
            service.name,
            service.get_absolute_url(),
            "Cleaning service",
            f"{service.slug} {content}",
        )

    for service_slug, definition in SERVICE_DEFINITIONS.items():
        if service_slug in services:
            continue
        title = (
            definition.get("title")
            or definition.get("service_name")
            or service_slug.replace("-", " ").title()
        )
        content = _flatten_search_text(definition)
        services[service_slug] = (title, content)
        _add_document(
            documents,
            title,
            reverse(
                "service_page",
                kwargs={"service_slug": f"{service_slug}-adelaide"},
            ),
            "Cleaning service",
            f"{service_slug} {content}",
        )

    service_base_slugs = sorted(
        services,
        key=len,
        reverse=True,
    )

    for service_page_slug in LocalServiceSitemap().items():
        base_slug = _base_service_slug_for_local_page(service_page_slug)
        base_slug = base_slug.removesuffix("-adelaide")
        service = services.get(base_slug)
        if not service:
            service_slug = next(
                (
                    candidate
                    for candidate in service_base_slugs
                    if service_page_slug.startswith(
                        f"{candidate}-adelaide-"
                    )
                ),
                "",
            )
            service = services.get(service_slug)
            if service:
                base_slug = service_slug
        if not service:
            continue
        title, content = service
        location_slug = service_page_slug.removeprefix(
            f"{base_slug}-adelaide-"
        )
        location_name = location_slug.replace("-", " ").title()
        _add_document(
            documents,
            f"{title} in {location_name}",
            reverse(
                "service_page",
                kwargs={"service_slug": service_page_slug},
            ),
            "Local cleaning service",
            f"{service_page_slug} {location_name} {content}",
        )

    area_content = {**ADELAIDE_LOCAL_AREAS, **ADELAIDE_LOCAL_CONTENT}
    for area in _get_adelaide_areas():
        details = area_content.get(area["slug"], {})
        _add_document(
            documents,
            f"Cleaning Services in {area['name']}",
            reverse(
                "local_suburb_detail",
                kwargs={"area_slug": area["slug"]},
            ),
            "Adelaide suburb",
            f"{area['name']} {area['postcode']} {_flatten_search_text(details)}",
        )

    local_index_template = _template_text("services/location_index.html")
    _add_document(
        documents,
        "Adelaide Cleaning Service Areas",
        reverse("local_area_index_default"),
        "Service areas",
        local_index_template,
    )
    for letter in AdelaideLocalLetterSitemap().items():
        _add_document(
            documents,
            f"Adelaide Suburbs Starting With {letter.upper()}",
            reverse("local_area_index", kwargs={"letter": letter}),
            "Service areas",
            f"{letter} {local_index_template}",
        )

    for item in ServicesIndexSitemap().items():
        _add_document(
            documents,
            "All Cleaning Services",
            reverse("services_home"),
            "Cleaning services",
            _template_text("services/services_list.html"),
        )

    for post in BlogPostSitemap().items():
        _add_document(
            documents,
            post.title,
            reverse("blog_detail", kwargs={"blog_slug": post.slug}),
            "Blog article",
            f"{post.slug} {post.category} {post.excerpt} "
            f"{_visible_html_text(post.content)}",
        )

    for guide_slug in GuideSitemap().items():
        guide_template = f"pages/guides/{guide_slug}.html"
        _add_document(
            documents,
            guide_slug.replace("-", " ").title(),
            reverse("guide_detail", kwargs={"guide_slug": guide_slug}),
            "Cleaning guide",
            f"{guide_slug} {_template_text(guide_template)}",
        )

    faq_text = _flatten_search_text(FAQ_PAGE_CONFIG)
    faq_document = next(
        (document for document in documents if document["url"] == reverse("faq")),
        None,
    )
    if faq_document:
        faq_document["content"] = f"{faq_document['content']} {faq_text}"

    for video in TestimonialVideoSitemap().items():
        _add_document(
            documents,
            video.title,
            reverse(
                "testimonial_video_watch",
                kwargs={"video_id": video.pk},
            ),
            "Customer testimonial",
            f"{video.description} {video.title}",
        )

    for member in TeamMember.objects.filter(is_active=True):
        _add_document(
            documents,
            member.name,
            reverse("team"),
            "Team member",
            f"{member.role} {member.short_bio}",
        )

    for item in GalleryItem.objects.filter(featured=True):
        _add_document(
            documents,
            item.title,
            reverse("gallery"),
            "Gallery",
            f"{item.service_type} {item.suburb} {item.description}",
        )

    for review in Review.objects.filter(featured=True):
        _add_document(
            documents,
            f"Customer review from {review.customer_name}",
            reverse("testimonials"),
            "Customer review",
            f"{review.suburb} {review.review_text}",
        )

    return documents


def _normalized_words(value):
    normalized = unicodedata.normalize("NFKD", str(value))
    normalized = "".join(
        character
        for character in normalized
        if not unicodedata.combining(character)
    ).casefold()
    words = []
    for word in TOKEN_RE.findall(normalized):
        for suffix in ("ing", "ers", "er", "ed", "es", "s"):
            if len(word) > len(suffix) + 2 and word.endswith(suffix):
                word = word[:-len(suffix)]
                break
        if word:
            words.append(word)
    return words


def clear_public_search_index_cache():
    global _search_index_cache
    with _search_index_lock:
        _search_index_cache = None


def _get_public_search_index():
    global _search_index_cache
    now = time.monotonic()
    if _search_index_cache and now < _search_index_cache[0]:
        return _search_index_cache[1], _search_index_cache[2]

    with _search_index_lock:
        now = time.monotonic()
        if _search_index_cache and now < _search_index_cache[0]:
            return _search_index_cache[1], _search_index_cache[2]

        documents = _build_public_search_documents()
        vocabulary = set()
        for document in documents:
            title_tokens = tuple(_normalized_words(document["title"]))
            content_tokens = tuple(_normalized_words(document["content"]))
            title_words = frozenset(title_tokens)
            content_words = frozenset(content_tokens)
            title_prefixes = frozenset(
                word[:length]
                for word in title_words
                for length in range(3, len(word) + 1)
            )
            content_prefixes = frozenset(
                word[:length]
                for word in content_words
                for length in range(3, len(word) + 1)
            )
            document["_title_tokens"] = title_tokens
            document["_content_tokens"] = content_tokens
            document["_title_words"] = title_words
            document["_content_words"] = content_words
            document["_title_prefixes"] = title_prefixes
            document["_content_prefixes"] = content_prefixes
            document["_title_text"] = " ".join(title_tokens)
            document["_content_text"] = " ".join(content_tokens)
            vocabulary.update(
                word for word in title_words | content_words if len(word) >= 3
            )

        _search_index_cache = (
            time.monotonic() + SEARCH_INDEX_TTL_SECONDS,
            documents,
            vocabulary,
        )
        return documents, vocabulary


def _make_snippet(content, query_tokens):
    content = " ".join(content.split())
    if not content:
        return ""
    lowered_content = content.casefold()
    positions = [
        lowered_content.find(token)
        for token in query_tokens
        if lowered_content.find(token) >= 0
    ]
    start = max(min(positions, default=0) - 70, 0)
    end = min(start + 220, len(content))
    snippet = content[start:end].strip()
    if start:
        snippet = f"...{snippet}"
    if end < len(content):
        snippet = f"{snippet}..."
    return snippet


def search_public_content(query, *, limit=50, offset=0):
    query = str(query or "").strip()[:120]
    query_tokens = [
        token
        for token in dict.fromkeys(_normalized_words(query))
        if token not in STOP_WORDS and len(token) > 1
    ][:8]
    if not query_tokens:
        return [], 0

    documents, vocabulary = _get_public_search_index()
    token_candidates = {}
    for token in query_tokens:
        candidates = {token}
        if len(token) >= 4:
            candidates.update(
                get_close_matches(
                    token,
                    vocabulary,
                    n=4,
                    cutoff=0.78,
                )
            )
        token_candidates[token] = candidates

    normalized_phrase = " ".join(query_tokens)
    complete_matches = []
    partial_matches = []
    minimum_matches = (
        len(query_tokens)
        if len(query_tokens) <= 2
        else len(query_tokens) - 1
    )
    for document in documents:
        title_words = document["_title_words"]
        content_words = document["_content_words"]
        score = 0
        matched_count = 0

        for token in query_tokens:
            candidates = token_candidates[token]
            title_match = (
                bool(title_words.intersection(candidates))
                or token in document["_title_prefixes"]
            )
            content_match = (
                bool(content_words.intersection(candidates))
                or token in document["_content_prefixes"]
            )
            if title_match or content_match:
                matched_count += 1
                score += 25 if title_match else 7

        if matched_count < minimum_matches:
            continue

        if normalized_phrase in document["_title_text"]:
            score += 40
        elif normalized_phrase in document["_content_text"]:
            score += 18
        if matched_count == len(query_tokens):
            score += 15
        else:
            score -= (len(query_tokens) - matched_count) * 4

        match = (
            score,
            {
                "title": document["title"],
                "url": document["url"],
                "category": document["category"],
                "snippet": _make_snippet(
                    document["content"],
                    query_tokens,
                ),
            },
        )
        if matched_count == len(query_tokens):
            complete_matches.append(match)
        else:
            partial_matches.append(match)

    matches = complete_matches or partial_matches
    matches.sort(key=lambda result: (-result[0], result[1]["title"].casefold()))
    result_limit = max(1, min(int(limit), 100))
    result_offset = max(0, min(int(offset), 5000))
    results = [
        result
        for _, result in matches[result_offset:result_offset + result_limit]
    ]
    return results, len(matches)


@require_GET
def search_suggestions(request):
    query = request.GET.get("q", "").strip()[:120]
    results, total = search_public_content(query, limit=8)
    response = JsonResponse(
        {
            "success": True,
            "query": query,
            "total": total,
            "results": results,
        }
    )
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


@require_GET
def search_results(request):
    query = request.GET.get("q", "").strip()[:120]
    try:
        page = max(1, min(int(request.GET.get("page", "1")), 101))
    except (TypeError, ValueError):
        page = 1
    page_size = 50
    offset = (page - 1) * page_size
    results, total = search_public_content(
        query,
        limit=page_size,
        offset=offset,
    )
    return render(
        request,
        "pages/search_results.html",
        {
            "query": query,
            "results": results,
            "result_count": total,
            "has_results": bool(results),
            "has_previous": page > 1 and offset < total,
            "has_next": page < 101 and offset + len(results) < total,
            "previous_page": page - 1,
            "next_page": page + 1,
            "page": page,
        },
    )
