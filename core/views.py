# ====================================================
# YD Commercial Cleaning Services
# File: core/views.py
# Purpose: Handles homepage, contact, services, SEO files
# ====================================================

import copy
import hashlib
import os
import logging
import secrets
import signal
import json
import time
from mimetypes import guess_type
from urllib.parse import urlsplit, urlunsplit

from django.conf import settings
from django.core import signing
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.http import JsonResponse
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.core.mail import EmailMultiAlternatives, send_mail
from django.conf import settings
from django.template import TemplateDoesNotExist
from django.template.loader import render_to_string
from django.utils.text import slugify
from .models import FAQQuestion, TeamMember
from employees.models import Employee
# Local app imports
from .faq_data import FAQ_PAGE_CONFIG
from .suburbs_data import ADELAIDE_SUBURBS
from .seo_data import (
    LOCATION_ALIASES,
    SERVICE_DEFINITIONS,
    SERVICE_SLUG_ALIASES,
    get_curated_service_location_slugs,
    get_location_definition,
)
from .forms import (
    FAQSubmissionForm,
    CareerApplicationForm,
)
from .models import FAQQuestion
from django.core.cache import cache
from django.shortcuts import render

# External app imports
from blog.models import BlogPost
from gallery.models import GalleryItem
from quotes.email_service import (
    send_admin_quote_email,
    send_customer_quote_email,
)
from quotes.forms import QuoteRequestForm, QuickQuoteForm
from quotes.services import create_quote_request
from quotes.models import QuoteImage, QuoteRequest
from quotes.upload_service import (
    MAX_QUOTE_IMAGES,
    QUOTE_IMAGE_BATCH_TTL,
    QUOTE_IMAGE_UPLOAD_SESSION_KEY,
    create_quote_image_batch,
    destroy_quote_image_assets,
    load_quote_image_batch,
    verify_quote_image_uploads,
)
from reviews.models import Review
from services.models import Service

from google_reviews.review_utils import (
    get_google_reviews_api,
    get_public_google_reviews,
    get_public_google_review_stats,
)

from .adelaide_local_areas import ADELAIDE_LOCAL_AREAS
from .adelaide_local_content import ADELAIDE_LOCAL_CONTENT
from .suburbs_data import ADELAIDE_SUBURBS

from bookings.forms import BookingForm, PublicBookingForm
from bookings.models import Booking
from bookings.services import create_booking
from customers.services import resolve_customer
from notifications.models import Notification
from notifications.utils import notify_admins
from .models import TestimonialVideo
from .why_choose_data import WHY_CHOOSE_PAGE_CONFIG
from .service_faq_data import get_service_faqs
from django.utils import timezone
from django.views.decorators.http import require_POST

from customers.forms import MarketingSignupForm
from customers.models import MarketingSubscriber

logger = logging.getLogger(__name__)
QUOTE_IMAGE_MAX_PENDING_BATCHES = 4
SERVICE_PROFILE_ALIASES = {
    "standard-bathroom-cleaning": "bathroom-cleaning",
}

SERVICE_GUIDE_LINKS = {
    "house-cleaning": ("residential-checklist",),
    "regular-house-cleaning": ("residential-checklist", "maintenance-schedule"),
    "deep-cleaning": ("residential-checklist",),
    "spring-cleaning": ("residential-checklist",),
    "move-in-cleaning": ("residential-checklist",),
    "move-out-cleaning": ("end-of-lease-checklist",),
    "end-of-lease-cleaning": ("end-of-lease-checklist",),
    "bond-cleaning": ("end-of-lease-checklist",),
    "exit-cleaning": ("end-of-lease-checklist",),
    "inspection-cleaning": ("end-of-lease-checklist",),
    "commercial-cleaning": ("office-checklist", "maintenance-schedule"),
    "office-cleaning": ("office-checklist", "maintenance-schedule"),
    "medical-cleaning": ("office-checklist",),
    "builders-cleaning": ("post-construction-checklist",),
    "post-construction-cleaning": ("post-construction-checklist",),
    "window-cleaning": ("window-glass-guide",),
}

SERVICE_BLOG_LINKS = {
    "oven-cleaning": ("oven-cleaning-adelaide-why-professional-oven-cleaning-is-worth-it",),
    "house-cleaning": (
        "how-often-should-you-have-your-house-professionally-cleaned-in-adelaide",
        "prepare-home-before-professional-cleaner-adelaide",
    ),
    "regular-house-cleaning": (
        "how-often-should-you-have-your-house-professionally-cleaned-in-adelaide",
        "prepare-home-before-professional-cleaner-adelaide",
    ),
    "spring-cleaning": ("spring-cleaning-checklist-adelaide",),
    "commercial-cleaning": ("commercial-cleaning-adelaide-benefits-professional-cleaners",),
    "office-cleaning": ("commercial-cleaning-adelaide-benefits-professional-cleaners",),
    "medical-cleaning": ("commercial-cleaning-adelaide-benefits-professional-cleaners",),
}

SERVICE_RELATED_FALLBACKS = {
    "regular-house-cleaning": ("deep-cleaning", "spring-cleaning"),
    "window-cleaning": ("commercial-cleaning", "house-cleaning"),
    "carpet-steam-cleaning": ("end-of-lease-cleaning", "house-cleaning"),
    "builders-cleaning": ("move-in-cleaning", "deep-cleaning"),
    "post-construction-cleaning": ("move-in-cleaning", "commercial-cleaning"),
    "pressure-washing": ("commercial-cleaning", "post-construction-cleaning"),
    "bathroom-cleaning": ("end-of-lease-cleaning", "house-cleaning"),
    "kitchen-cleaning": ("end-of-lease-cleaning",),
    "move-in-cleaning": ("house-cleaning",),
    "move-out-cleaning": ("carpet-cleaning",),
    "spring-cleaning": ("house-cleaning",),
    "oven-cleaning": ("kitchen-cleaning", "kitchen-deep-cleaning", "end-of-lease-cleaning"),
    "exit-cleaning": ("move-out-cleaning",),
    "carpet-cleaning": ("end-of-lease-cleaning", "house-cleaning"),
    "kitchen-deep-cleaning": ("kitchen-cleaning", "oven-cleaning", "end-of-lease-cleaning"),
    "standard-bathroom-cleaning": (
        "deep-cleaning",
        "end-of-lease-cleaning",
        "house-cleaning",
    ),
}
SERVICE_GUIDE_TITLES = {
    "end-of-lease-checklist": "End-of-lease cleaning checklist",
    "office-checklist": "Office cleaning checklist",
    "maintenance-schedule": "Cleaning maintenance schedule",
    "post-construction-checklist": "Post-construction cleaning checklist",
    "residential-checklist": "Residential cleaning checklist",
    "window-glass-guide": "Window and glass cleaning guide",
}


def _cleanup_unclaimed_quote_images(public_ids):
    public_ids = list(public_ids)
    linked_ids = set(
        QuoteImage.objects.filter(image__in=public_ids).values_list("image", flat=True)
    )
    destroy_quote_image_assets(
        [public_id for public_id in public_ids if public_id not in linked_ids]
    )


def _active_quote_image_batches(request, *, now=None):
    pending = request.session.get(QUOTE_IMAGE_UPLOAD_SESSION_KEY, {})
    now = now or int(time.time())
    active = {}
    for nonce, batch in pending.items():
        if batch.get("expires_at", 0) > now:
            active[nonce] = batch
        else:
            _cleanup_unclaimed_quote_images(batch.get("public_ids", []))
    if active != pending:
        request.session[QUOTE_IMAGE_UPLOAD_SESSION_KEY] = active
    return active


def _discard_quote_batch_for_existing_request(request, batch_token, workflow_key):
    if not batch_token:
        return
    try:
        nonce = load_quote_image_batch(batch_token, workflow_key)
    except ValueError:
        return
    pending = _active_quote_image_batches(request)
    batch = pending.get(nonce)
    if (
        not batch
        or batch.get("workflow_key") != workflow_key
        or not isinstance(batch.get("public_ids"), list)
    ):
        return
    _cleanup_unclaimed_quote_images(batch["public_ids"])
    pending.pop(nonce, None)
    request.session[QUOTE_IMAGE_UPLOAD_SESSION_KEY] = pending


def _new_quote_workflow_key():
    return signing.dumps(secrets.token_urlsafe(24), salt="public-quote-workflow")


def _quote_idempotency_key(signed_workflow_key):
    if not signed_workflow_key:
        return None
    try:
        token = signing.loads(
            signed_workflow_key,
            salt="public-quote-workflow",
            max_age=24 * 60 * 60,
        )
    except signing.BadSignature:
        return None
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@require_POST
def quote_image_upload(request):
    workflow_key = _quote_idempotency_key(request.POST.get("workflow_key"))
    if not workflow_key:
        return JsonResponse({"error": "Reload the quote form and try again."}, status=400)

    action = request.POST.get("upload_action")
    now = int(time.time())
    pending = _active_quote_image_batches(request, now=now)

    if action == "cancel":
        try:
            nonce = load_quote_image_batch(
                request.POST.get("batch_token", ""), workflow_key
            )
        except ValueError as exc:
            request.session[QUOTE_IMAGE_UPLOAD_SESSION_KEY] = pending
            return JsonResponse({"error": str(exc)}, status=400)

        batch = pending.get(nonce)
        if not batch or batch.get("workflow_key") != workflow_key:
            request.session[QUOTE_IMAGE_UPLOAD_SESSION_KEY] = pending
            return JsonResponse({"error": "The property photo batch is no longer available."}, status=400)
        destroy_quote_image_assets(batch["public_ids"])
        pending.pop(nonce, None)
        request.session[QUOTE_IMAGE_UPLOAD_SESSION_KEY] = pending
        return JsonResponse({"cancelled": True})

    if action != "sign":
        return JsonResponse({"error": "Unsupported property photo upload action."}, status=400)

    try:
        count = int(request.POST.get("count", "0"))
    except (TypeError, ValueError):
        count = 0
    if not 1 <= count <= MAX_QUOTE_IMAGES:
        request.session[QUOTE_IMAGE_UPLOAD_SESSION_KEY] = pending
        return JsonResponse(
            {"error": f"Choose between 1 and {MAX_QUOTE_IMAGES} property photos."},
            status=400,
        )
    if len(pending) >= QUOTE_IMAGE_MAX_PENDING_BATCHES:
        request.session[QUOTE_IMAGE_UPLOAD_SESSION_KEY] = pending
        return JsonResponse(
            {"error": "Cancel an earlier photo upload before starting another batch."},
            status=429,
        )

    batch = create_quote_image_batch(workflow_key, count)
    pending[batch["nonce"]] = {
        "workflow_key": workflow_key,
        "public_ids": batch["public_ids"],
        "expires_at": now + QUOTE_IMAGE_BATCH_TTL,
    }
    request.session[QUOTE_IMAGE_UPLOAD_SESSION_KEY] = pending
    return JsonResponse(
        {
            "cloud_name": settings.CLOUDINARY_STORAGE["CLOUD_NAME"],
            "batch_token": batch["batch_token"],
            "uploads": batch["uploads"],
        }
    )


def _new_booking_workflow_key():
    return signing.dumps(secrets.token_urlsafe(24), salt="public-booking-workflow")


def _booking_idempotency_key(signed_workflow_key):
    if not signed_workflow_key:
        return None
    try:
        token = signing.loads(
            signed_workflow_key,
            salt="public-booking-workflow",
            max_age=24 * 60 * 60,
        )
    except signing.BadSignature:
        return None
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _timeout_handler(signum, frame):
    """Handler for timeout signals."""
    raise TimeoutError("Operation timed out")


def _call_with_timeout(func, timeout_seconds, *args, **kwargs):
    """Execute func with a timeout. Returns the result or empty list on timeout."""
    try:
        # Note: signal.alarm() only works on Unix/Linux, not Windows/macOS
        # Use try-except to gracefully fall back to direct execution
        try:
            signal.signal(signal.SIGALRM, _timeout_handler)
            signal.alarm(timeout_seconds)
        except (AttributeError, ValueError):
            # signal.alarm not available; just call directly
            return func(*args, **kwargs)
        
        result = func(*args, **kwargs)
        signal.alarm(0)  # Cancel the alarm
        return result
    except (TimeoutError, Exception):
        try:
            signal.alarm(0)
        except (AttributeError, ValueError):
            pass
        return []


def _slugify_area(area):
    return slugify(f"{area['name']} {area['postcode']}")


def _get_adelaide_services():
    active_services = list(Service.objects.filter(is_active=True).order_by("name", "slug"))
    active_base_slugs = {
        service.slug.removesuffix("-adelaide")
        for service in active_services
    }

    services = [
        {
            "slug": service.slug,
            "name": service.name,
            "description": service.description,
            "hero_image": service.hero_image,
            "url": reverse(
                "service_page",
                kwargs={"service_slug": service.slug},
            ),
        }
        for service in active_services
    ]
    for service_slug, definition in SERVICE_DEFINITIONS.items():
        if service_slug in active_base_slugs:
            continue

        canonical_slug = f"{service_slug}-adelaide"
        services.append({
            "slug": canonical_slug,
            "name": definition.get("title") or definition.get("service_name", service_slug),
            "description": definition.get("description", "").format(
                location="Adelaide",
                suburb="Adelaide",
            ),
            "hero_image": None,
            "hero_image_path": definition.get(
                "hero_image",
                _get_service_hero_image_path(service_slug),
            ),
            "url": reverse("service_page", kwargs={"service_slug": canonical_slug}),
        })

    for service in services:
        photo = _local_service_photo(service["slug"])
        service["card_image"] = photo["url"]
        service["card_image_srcset"] = photo["srcset"]
        service["card_image_width"] = photo["width"]
        service["card_image_height"] = photo["height"]
        service["card_image_alt"] = photo["alt"]

    return sorted(services, key=lambda service: service["name"].casefold())


def _local_photo(filename, alt, width, height):
    photo_name = filename.removesuffix(".jpg")
    return {
        "url": f"/static/images/local-services/{photo_name}-large.webp",
        "srcset": (
            f"/static/images/local-services/{photo_name}-small.webp 640w, "
            f"/static/images/local-services/{photo_name}-large.webp "
            f"{width}w"
        ),
        "alt": alt,
        "width": width,
        "height": height,
    }


def _local_service_photo(service_slug):
    base_slug = _service_base_slug(service_slug)
    if "window" in base_slug:
        filename, description, dimensions = (
            "window-cleaning.jpg",
            "Professional window cleaning",
            (1200, 802),
        )
    elif "carpet" in base_slug:
        filename, description, dimensions = (
            "carpet-cleaning.jpg",
            "Carpet care with a vacuum cleaner",
            (1200, 1600),
        )
    elif "kitchen" in base_slug or "oven" in base_slug or "bathroom" in base_slug:
        filename, description, dimensions = (
            "kitchen-cleaning.jpg",
            "Cleaning a kitchen surface",
            (1200, 801),
        )
    elif any(term in base_slug for term in ("house", "bond", "lease", "move", "deep", "spring")):
        filename, description, dimensions = (
            "home-cleaning.jpg",
            "Residential cleaning in a living room",
            (1280, 854),
        )
    elif any(term in base_slug for term in ("office", "commercial", "medical", "builder", "construction")):
        filename, description, dimensions = (
            "cleaner-at-work.jpg",
            "A cleaner at work indoors",
            (1280, 1920),
        )
    else:
        filename, description, dimensions = (
            "commercial-cleaning.jpg",
            "A cleaner with professional equipment",
            (1280, 854),
        )

    width, height = dimensions
    return _local_photo(
        filename,
        f"{description}, stock photograph",
        width,
        height,
    )


def _local_area_hero_photo(area_name):
    photos = (
        ("cleaner-at-work.jpg", "A cleaner vacuuming a bright interior", (1280, 1920)),
        ("home-cleaning.jpg", "Two cleaners working in a living room", (1280, 854)),
        ("commercial-cleaning.jpg", "A cleaner with professional equipment", (1280, 854)),
        ("housekeeping.jpg", "A housekeeper preparing a bed", (1200, 1800)),
    )
    photo_index = sum(ord(character) for character in area_name.casefold()) % len(photos)
    filename, description, dimensions = photos[photo_index]
    width, height = dimensions
    return _local_photo(
        filename,
        f"{description}, stock photograph",
        width,
        height,
    )


def _get_letter_areas(letter):
    current_letter = str(letter or "").upper()
    return [
        area
        for area in _get_adelaide_areas()
        if area["letter"] == current_letter
    ]


def _get_suburb_by_slug(area_slug):
    for areas in ADELAIDE_SUBURBS.values():
        for area in areas:
            if _slugify_area(area) == area_slug:
                return area
    return None


def _get_adelaide_areas():
    adelaide_areas = {}
    for areas in ADELAIDE_SUBURBS.values():
        for area in areas:
            postcode = str(area.get("postcode", ""))
            if not postcode.isdigit() or not 5000 <= int(postcode) <= 5199:
                continue
            area_slug = _slugify_area(area)
            adelaide_areas[area_slug] = {
                "name": area["name"],
                "postcode": postcode,
                "slug": area_slug,
                "letter": area["name"][0].upper(),
            }

    for registry in (ADELAIDE_LOCAL_AREAS, ADELAIDE_LOCAL_CONTENT):
        for area_slug, content in registry.items():
            dataset_area = _get_suburb_by_slug(area_slug)
            name = content.get("name") or (
                dataset_area.get("name") if dataset_area else ""
            )
            if not name:
                continue
            postcode = content.get("postcode") or (
                dataset_area.get("postcode", "") if dataset_area else ""
            )
            if not str(postcode).isdigit() or not 5000 <= int(postcode) <= 5199:
                continue

            adelaide_areas[area_slug] = {
                "name": name,
                "postcode": str(postcode),
                "slug": area_slug,
                "letter": content.get("letter") or name[0].upper(),
            }

    return sorted(
        adelaide_areas.values(),
        key=lambda area: (area["name"].casefold(), area["postcode"]),
    )


def _quick_quote_context(request, *, allow_unmarked_post=False):
    """Validate and save short quote submissions on their current page."""
    is_quick_quote_post = (
        request.method == "POST"
        and (
            request.POST.get("quick_quote_submit") == "1"
            or allow_unmarked_post
        )
    )
    form = QuickQuoteForm(
        request.POST if is_quick_quote_post else None,
        request=request,
        initial={"workflow_key": _new_quote_workflow_key()},
    )
    page_id = request.path.strip("/").replace("/", "_").replace("-", "_") or "home"
    form.auto_id = f"id_quick_quote_{page_id}_%s"
    feedback = ""
    feedback_status = ""

    if is_quick_quote_post:
        if form.is_valid():
            workflow_key = _quote_idempotency_key(
                form.cleaned_data.get("workflow_key")
            )
            if not workflow_key:
                form.add_error(None, "This quote form expired. Reload the page and try again.")
                feedback = "This quote form expired. Reload the page and try again."
                feedback_status = "error"
            else:
                try:
                    quote, created = create_quote_request(
                        form=form,
                        workflow_key=workflow_key,
                    )
                    if created:
                        service_name = dict(form.fields["service"].choices).get(
                            form.cleaned_data["service"], "Cleaning service"
                        )
                        source_page = request.build_absolute_uri(request.path)
                        submitted_at = timezone.localtime(timezone.now())
                        customer_email_sent = send_customer_quote_email(
                            quote,
                            service_name=service_name,
                            source_page=source_page,
                            submitted_at=submitted_at,
                        )
                        admin_email_sent = send_admin_quote_email(
                            quote,
                            service_name=service_name,
                            source_page=source_page,
                            submitted_at=submitted_at,
                        )
                        if not customer_email_sent:
                            logger.error(
                                "Quick quote customer email was not sent for QuoteRequest %s.",
                                quote.id,
                            )
                        if not admin_email_sent:
                            logger.error(
                                "Quick quote company email was not sent for QuoteRequest %s.",
                                quote.id,
                            )

                        feedback_parts = [
                            "Thanks, your quote request has been received.",
                            (
                                "Confirmation email sent to your email address."
                                if customer_email_sent
                                else "We couldn't send a confirmation email; our team will follow up."
                            ),
                            (
                                "Your request has been received by our team."
                                if admin_email_sent
                                else "Our team notification could not be sent automatically; please call 0430 049 865."
                            ),
                        ]
                        feedback = " ".join(feedback_parts)
                    else:
                        feedback = "Your quote request has already been received. Our team will be in touch."
                    feedback_status = "success"
                    form = QuickQuoteForm(
                        request=request,
                        initial={"workflow_key": _new_quote_workflow_key()},
                    )
                except Exception:
                    logger.exception("Quick quote submission failed on %s.", request.path)
                    feedback = (
                        "We couldn't complete your request right now. "
                        "Please try again or contact us directly."
                    )
                    feedback_status = "error"
        else:
            feedback = "Please check the highlighted fields and try again."
            feedback_status = "error"

    return {
        "quick_quote_form": form,
        "quick_quote_message": feedback,
        "quick_quote_message_status": feedback_status,
        "quick_quote_source_page": request.build_absolute_uri(request.path),
        "quick_quote_submitted": is_quick_quote_post,
        "quick_quote_response_status": (
            200 if feedback_status in ("", "success") else
            400 if form.errors else 500
        ),
    }


def _format_faq_value(value, **format_kwargs):
    if isinstance(value, str):
        return value.format(**format_kwargs)
    if isinstance(value, list):
        return [_format_faq_value(item, **format_kwargs) for item in value]
    if isinstance(value, dict):
        return {key: _format_faq_value(item, **format_kwargs) for key, item in value.items()}
    return value


def _get_faq_section(faq_key="generic", **format_kwargs):
    config = FAQ_PAGE_CONFIG.get(faq_key, FAQ_PAGE_CONFIG["generic"])
    section = _format_faq_value(copy.deepcopy(config), **format_kwargs)
    # expose the key so templates can set the submission page_key
    try:
        section["page_key"] = faq_key
    except Exception:
        pass

    return section


def _get_faq_submissions(faq_key="generic"):
    try:
        return FAQQuestion.objects.filter(page_key=faq_key).order_by("-created_at")
    except Exception:
        return FAQQuestion.objects.none()


# ====================================================
# Homepage View
# ====================================================
def home(request):
    _active_quote_image_batches(request)
    quote_image_batch_token = (
        request.POST.get("quote_image_batch_token", "")
        if request.method == "POST"
        else ""
    )
    quote_image_uploads = (
        request.POST.get("quote_image_uploads", "")
        if request.method == "POST"
        else ""
    )
    gallery_items = cache.get("homepage_gallery_items")

    if gallery_items is None:
        gallery_items = list(
            GalleryItem.objects
            .filter(featured=True)
            .order_by("-created_at")[:6]
        )
        cache.set("homepage_gallery_items", gallery_items, 3600)

    featured_reviews = cache.get("homepage_featured_reviews")

    if featured_reviews is None:
        featured_reviews = list(
            Review.objects
            .filter(featured=True)
            .order_by("-created_at")[:3]
        )
        cache.set("homepage_featured_reviews", featured_reviews, 3600)

    featured_services = cache.get("homepage_featured_services")

    if featured_services is None:
        featured_services = list(
            Service.objects
            .filter(is_active=True)
            .order_by("name")[:6]
        )
        cache.set("homepage_featured_services", featured_services, 3600)
    google_reviews = cache.get("homepage_google_reviews")

    if not google_reviews:
        google_reviews = get_public_google_reviews(limit=6)
        if google_reviews:
            cache.set("homepage_google_reviews", google_reviews, 3600)

    # Keep the homepage fast: avoid making live external API calls inside the
    # request lifecycle when the database-backed public review cache is empty.
    # We still fall back to the featured reviews already loaded for the page.
    if not google_reviews:
        google_reviews = [
            {
                "reviewer_name": review.customer_name,
                "comment": review.review_text,
                "rating": review.stars(),
                "suburb": review.suburb,
                "created_at": review.created_at,
            }
            for review in featured_reviews
        ]

    google_review_stats = get_public_google_review_stats()
    average_rating = google_review_stats["average_rating"]
    google_review_count = google_review_stats["review_count"]

    if request.method == "POST" and request.POST.get("quick_quote_submit") != "1":
        form = QuoteRequestForm(request.POST, request.FILES, request=request)

        if form.is_valid():

            uploaded_images = form.cleaned_data.get("property_images", [])
            workflow_key = _quote_idempotency_key(
                form.cleaned_data.get("workflow_key")
            )

            if not workflow_key:
                form.add_error(None, "This quote form expired. Reload the page and try again.")
                messages.error(request, "❌ Please check the form and try again.")
            else:
                batch = None
                batch_nonce = None
                try:
                    existing_quote = QuoteRequest.objects.filter(
                        idempotency_key=workflow_key
                    ).first()
                    if existing_quote:
                        quote, created = existing_quote, False
                        _discard_quote_batch_for_existing_request(
                            request, quote_image_batch_token, workflow_key
                        )
                        quote_image_batch_token = ""
                        quote_image_uploads = ""
                    else:
                        direct_image_ids = []
                        if quote_image_batch_token or quote_image_uploads:
                            if not quote_image_batch_token:
                                raise ValueError(
                                    "The property photo upload batch is incomplete."
                                )
                            batch_nonce = load_quote_image_batch(
                                quote_image_batch_token, workflow_key
                            )
                            pending = request.session.get(
                                QUOTE_IMAGE_UPLOAD_SESSION_KEY, {}
                            )
                            batch = pending.get(batch_nonce)
                            if (
                                not batch
                                or batch.get("workflow_key") != workflow_key
                                or not isinstance(batch.get("public_ids"), list)
                                or any(
                                    not isinstance(public_id, str)
                                    or not public_id.startswith(
                                        f"quote_images/{workflow_key[:24]}/"
                                    )
                                    for public_id in batch.get("public_ids", [])
                                )
                            ):
                                raise ValueError(
                                    "The property photo batch is no longer available."
                                )
                            if not quote_image_uploads:
                                raise ValueError(
                                    "The property photo upload batch is incomplete."
                                )
                            if uploaded_images:
                                raise ValueError(
                                    "Do not submit uploaded files and photo receipts together."
                                )
                            if len(quote_image_uploads) > 8192:
                                raise ValueError(
                                    "The property photo upload receipt is too large."
                                )
                            supplied_uploads = json.loads(quote_image_uploads)
                            direct_image_ids = [
                                item["public_id"]
                                for item in verify_quote_image_uploads(
                                    supplied_uploads, batch["public_ids"]
                                )
                            ]

                        quote, created = create_quote_request(
                            form=form,
                            images=uploaded_images,
                            workflow_key=workflow_key,
                            uploaded_image_ids=direct_image_ids,
                        )

                    if batch is not None:
                        pending = request.session.get(
                            QUOTE_IMAGE_UPLOAD_SESSION_KEY, {}
                        )
                        pending.pop(batch_nonce, None)
                        request.session[QUOTE_IMAGE_UPLOAD_SESSION_KEY] = pending
                        if not created:
                            _cleanup_unclaimed_quote_images(batch["public_ids"])
                        quote_image_batch_token = ""
                        quote_image_uploads = ""

                    if created:
                        customer_email_sent = send_customer_quote_email(quote)
                        admin_email_sent = send_admin_quote_email(quote)

                        if not customer_email_sent:
                            print("WARNING: Customer quote email was not sent.")

                        if not admin_email_sent:
                            print("WARNING: Admin quote email was not sent.")

                    messages.success(
                        request,
                        f"✅ Thank you! Your quote request has been submitted successfully. Estimated price: ${quote.estimated_price}. Our team will confirm the final price shortly.",
                    )

                    return redirect("/#quote")

                except Exception as exc:
                    logger.exception("Quote submission failed")
                    if batch is not None:
                        _cleanup_unclaimed_quote_images(batch.get("public_ids", []))
                        pending = request.session.get(
                            QUOTE_IMAGE_UPLOAD_SESSION_KEY, {}
                        )
                        pending.pop(batch_nonce, None)
                        request.session[QUOTE_IMAGE_UPLOAD_SESSION_KEY] = pending
                        quote_image_batch_token = ""
                        quote_image_uploads = ""
                    form.add_error(
                        "property_images",
                        str(exc)
                        if isinstance(exc, ValueError)
                        else "One or more uploaded images could not be processed. Please try again with a valid image file.",
                    )

        messages.error(request, "❌ Please check the form and try again.")

    else:
        form = QuoteRequestForm(
            request=request,
            initial={"workflow_key": _new_quote_workflow_key()},
        )

    quick_quote_context = _quick_quote_context(request)

    if quick_quote_context["quick_quote_submitted"] and request.headers.get(
        "x-requested-with"
    ) == "XMLHttpRequest":
        return JsonResponse(
            {
                "success": quick_quote_context["quick_quote_message_status"] == "success",
                "message": quick_quote_context["quick_quote_message"],
                "errors": quick_quote_context["quick_quote_form"].errors.get_json_data(),
                "workflow_key": quick_quote_context["quick_quote_form"][
                    "workflow_key"
                ].value(),
            },
            status=quick_quote_context["quick_quote_response_status"],
        )

    return render(
        request,
        "home.html",
        {
            "form": form,
            "quote_image_batch_token": quote_image_batch_token,
            "quote_image_uploads": quote_image_uploads,
            **quick_quote_context,
            "marketing_form": MarketingSignupForm(),
            "gallery_items": gallery_items,
            "services": featured_services,
            "reviews": featured_reviews,
            "google_reviews": google_reviews,
            "average_rating": average_rating,
            "google_review_count": google_review_count,
            "faq_section": _get_faq_section("home"),
            "why_choose_section": _get_page_why_choose("home"),
        },
    )


# ====================================================
# Contact Page View
# ====================================================


def contact(request):
    context = _quick_quote_context(request, allow_unmarked_post=True)
    if context["quick_quote_submitted"] and request.headers.get(
        "x-requested-with"
    ) == "XMLHttpRequest":
        return JsonResponse(
            {
                "success": context["quick_quote_message_status"] == "success",
                "message": context["quick_quote_message"],
                "errors": context["quick_quote_form"].errors.get_json_data(),
                "workflow_key": context["quick_quote_form"]["workflow_key"].value(),
            },
            status=context["quick_quote_response_status"],
        )
    return render(request, "contact.html", context)


# ====================================================
# Services List Page View
# ====================================================


def services_list(request):
    services = _get_adelaide_services()

    db_reviews = Review.objects.filter(featured=True).order_by("-created_at")[:3]
    google_reviews = []
    for r in db_reviews:
        google_reviews.append({
            "reviewer_name": r.customer_name,
            "review_text": r.review_text,
            "rating": r.rating,
        })
        
    context = {
        "services": services,
        "google_reviews": google_reviews,
        "page_description": "Professional cleaning services for homes, offices and commercial properties across Adelaide.",
    }
    return render(request, "services/services_list.html", context)


def resources(request):
    resources_list = [
        {
            "title": "Local Services",
            "description": "Find Adelaide suburbs, service areas and local cleaning options.",
            "url": "/local/",
            "icon": "🧭",
        },
        {
            "title": "Cleaning Guides",
            "description": "Free PDF guides, checklists and expert cleaning tips.",
            "url": "/guides/",
            "icon": "📘",
        },
        {
            "title": "Blog & Tips",
            "description": "Practical cleaning advice, seasonal tips and professional insights.",
            "url": "/blog/",
            "icon": "📝",
        },
        {
            "title": "Case Studies",
            "description": "Real Adelaide results from our commercial and residential cleaning work.",
            "url": "/case-studies/",
            "icon": "📊",
        },
        {
            "title": "Testimonials",
            "description": "Read trusted client reviews and evidence of our premium Adelaide cleaning service.",
            "url": "/testimonials/",
            "icon": "🌟",
        },
        {
            "title": "FAQ",
            "description": "Answers to common questions about booking, pricing and services.",
            "url": "/faq/",
            "icon": "❓",
        },
        {
            "title": "Insurance & Guarantees",
            "description": "Learn about our coverage, guarantees and risk-free service promise.",
            "url": "/insurance/",
            "icon": "🛡️",
        },
        {
            "title": "Corporate Partnerships",
            "description": "Cleaning solutions for businesses, property managers and commercial partners.",
            "url": "/corporate/",
            "icon": "🤝",
        },
        {
            "title": "Eco-Friendly Cleaning",
            "description": "Sustainable cleaning practices that are safe for people and the planet.",
            "url": "/eco-friendly-cleaning/",
            "icon": "🌿",
        },
        {
            "title": "Emergency Cleaning",
            "description": "Fast response cleaning for urgent jobs, events and unexpected messes.",
            "url": "/emergency-cleaning/",
            "icon": "🚨",
        },
    ]
    return render(request, "pages/resources.html", {"resources_list": resources_list})

def testimonials(request):
    """
    Testimonials page.

    Google reviews stored in the database are used as the
    primary public source. The live Google API is used as
    a fallback when no database reviews are available.
    """

    # ---------------------------------------------------------
    # GOOGLE REVIEWS
    # ---------------------------------------------------------

    google_reviews = get_public_google_reviews(limit=100)

    # If there are no stored reviews, try the live Google API.
    if not google_reviews:
        google_reviews = get_google_reviews_api()

    # ---------------------------------------------------------
    # FEATURED TESTIMONIALS
    # ---------------------------------------------------------

    featured_reviews = (
        Review.objects
        .filter(featured=True)
        .order_by("-created_at")
    )

    testimonials = [
        {
            "reviewer_name": review.customer_name,
            "review_text": review.review_text,
            "rating": review.stars(),
            "suburb": review.suburb,
        }
        for review in featured_reviews
    ]

    # ---------------------------------------------------------
    # TESTIMONIAL VIDEOS
    # ---------------------------------------------------------

    testimonial_videos = (
        TestimonialVideo.objects
        .filter(active=True)
        .order_by("-created_at")
    )
    for video in testimonial_videos:
        video.video_thumbnail_url = _video_thumbnail_url(
            video.video.url,
            video.thumbnail.url if video.thumbnail else None,
        )

    # ---------------------------------------------------------
    # GOOGLE RATING CALCULATION
    # ---------------------------------------------------------

    rating_values = []

    for review in google_reviews:
        rating = review.get("rating", "")

        if isinstance(rating, str):
            numeric_rating = (
                rating.count("⭐")
                or rating.count("★")
            )

            if numeric_rating:
                rating_values.append(numeric_rating)

        elif isinstance(rating, (int, float)):
            rating_values.append(float(rating))

    average_rating = (
        round(
            sum(rating_values) / len(rating_values),
            1
        )
        if rating_values
        else 5.0
    )

    google_review_count = len(google_reviews)

    # ---------------------------------------------------------
    # RENDER PAGE
    # ---------------------------------------------------------

    return render(
        request,
        "pages/testimonials.html",
        {
            "testimonials": testimonials,
            "google_reviews": google_reviews,
            "google_review_count": google_review_count,
            "average_rating": average_rating,
            "testimonial_videos": testimonial_videos,
        },
    )


def guides(request):
    return render(request, "pages/guides.html")


def guide_detail(request, guide_slug):
    template_name = f"pages/guides/{guide_slug}.html"
    try:
        return render(request, template_name)
    except TemplateDoesNotExist:
        raise Http404("Guide not found")


def case_studies(request):
    return render(request, "pages/case-studies.html")


from .forms import FAQSubmissionForm


def faq(request):
    faq_section = _get_faq_section("faq")
    customer_submissions = _get_faq_submissions("faq")

    if request.method == "POST":
        form = FAQSubmissionForm(request.POST)
        if form.is_valid():
            faq_q = form.save(commit=False)
            faq_q.save()

            # notify admin/staff users
            from django.contrib.auth import get_user_model

            User = get_user_model()
            staff_users = User.objects.filter(is_staff=True, is_active=True)
            for u in staff_users:
                Notification.objects.create(
                    user=u,
                    title="New FAQ submission",
                    message=f"New question submitted: {faq_q.question[:140]}",
                    notification_type="system",
                    link=f"/dashboard/faq-questions/",
                )

            messages.success(request, "✅ Thank you! Your question has been submitted.")
            return redirect("/faq/#community")
        else:
            messages.error(request, "❌ Please check the FAQ form and try again.")
    else:
        form = FAQSubmissionForm(initial={"page_key": "faq"})

    return render(
        request,
        "pages/faq.html",
        {
            "faq_section": faq_section,
            "form": form,
            "customer_submissions": customer_submissions,
        },
    )


def blog(request):
    posts = BlogPost.objects.filter(published=True).order_by("-published_at")
    return render(request, "pages/blog.html", {"posts": posts})


def about(request):
    return render(
        request,
        "pages/about.html",
        {
            "faq_section": _get_faq_section("about"),
            "why_choose_section": _get_page_why_choose("about"),
        },
    )

def pricing(request):
    context = _quick_quote_context(request, allow_unmarked_post=True)
    if context["quick_quote_submitted"] and request.headers.get(
        "x-requested-with"
    ) == "XMLHttpRequest":
        return JsonResponse(
            {
                "success": context["quick_quote_message_status"] == "success",
                "message": context["quick_quote_message"],
                "errors": context["quick_quote_form"].errors.get_json_data(),
                "workflow_key": context["quick_quote_form"]["workflow_key"].value(),
            },
            status=context["quick_quote_response_status"],
        )
    return render(request, "pages/pricing.html", context)

def team(request):
    """
    Public Team page.

    Active Employee records are automatically displayed on the
    public Team page. Existing TeamMember records are also retained.
    """

    employees = (
        Employee.objects
        .filter(active=True)
        .order_by("full_name")
    )

    existing_team_members = (
        TeamMember.objects
        .filter(is_active=True)
        .order_by("display_order", "name")
    )

    team_members = []

    # Existing manually managed TeamMember records
    for member in existing_team_members:
        team_members.append({
            "name": member.name,
            "role": member.role,
            "short_bio": member.short_bio,
            "bio": getattr(member, "bio", ""),
            "image": member.image,
            "email": member.email,
            "phone": member.phone,
        })

    # Employees automatically displayed on the public Team page
    for employee in employees:
        team_members.append({
            "name": employee.full_name,
            "role": employee.get_role_display(),
            "short_bio": employee.notes,
            "bio": "",
            "image": employee.image,
            "email": employee.email,
            "phone": employee.phone,
        })

    return render(
        request,
        "pages/team.html",
        {
            "team_members": team_members,
        },
    )




def insurance(request):
    return render(
        request,
        "pages/insurance.html",
        {
            "faq_section": _get_faq_section("insurance"),
            "why_choose_section": _get_page_why_choose("insurance"),
        },
    )

def referral_program(request):
    return render(
        request,
        "pages/referral_program.html",
        {
            "faq_section": _get_faq_section("referral_program"),
            "why_choose_section": _get_page_why_choose("referral"),
        },
    )

def eco_friendly_cleaning(request):
    context = {
        "faq_section": _get_faq_section("eco_friendly_cleaning"),
        "why_choose_section": _get_page_why_choose("eco-friendly"),
        "quick_quote_preset_service": "eco-friendly-cleaning",
    }
    quote_context = _quick_quote_context(request)
    context.update(quote_context)
    if quote_context["quick_quote_submitted"] and request.headers.get(
        "x-requested-with"
    ) == "XMLHttpRequest":
        return JsonResponse(
            {
                "success": quote_context["quick_quote_message_status"] == "success",
                "message": quote_context["quick_quote_message"],
                "errors": quote_context["quick_quote_form"].errors.get_json_data(),
                "workflow_key": quote_context["quick_quote_form"]["workflow_key"].value(),
            },
            status=quote_context["quick_quote_response_status"],
        )
    return render(request, "pages/eco_friendly_cleaning.html", context)

def emergency_cleaning(request):
    context = {
        "faq_section": _get_faq_section("emergency_cleaning"),
        "why_choose_section": _get_page_why_choose("emergency"),
        "quick_quote_preset_service": "emergency-cleaning",
    }
    quote_context = _quick_quote_context(request)
    context.update(quote_context)
    if quote_context["quick_quote_submitted"] and request.headers.get(
        "x-requested-with"
    ) == "XMLHttpRequest":
        return JsonResponse(
            {
                "success": quote_context["quick_quote_message_status"] == "success",
                "message": quote_context["quick_quote_message"],
                "errors": quote_context["quick_quote_form"].errors.get_json_data(),
                "workflow_key": quote_context["quick_quote_form"]["workflow_key"].value(),
            },
            status=quote_context["quick_quote_response_status"],
        )
    return render(request, "pages/emergency_cleaning.html", context)

def rss_xml(request):
    posts = BlogPost.objects.filter(published=True).order_by("-published_at")[:20]
    feed_items = []
    for post in posts:
        url = request.build_absolute_uri(f"/blog/{post.slug}/")
        feed_items.append(
            f"""
            <item>
                <title>{post.title}</title>
                <link>{url}</link>
                <description>{post.excerpt}</description>
                <pubDate>{post.published_at.strftime('%a, %d %b %Y %H:%M:%S %z') if post.published_at else ''}</pubDate>
                <guid>{url}</guid>
            </item>
            """
        )

    rss_content = f"""<?xml version=\"1.0\" encoding=\"UTF-8\"?>
    <rss version=\"2.0\">
        <channel>
            <title>YD Commercial Cleaning Blog</title>
            <link>{request.build_absolute_uri('/blog/')}</link>
            <description>Latest blog posts and cleaning advice from YD Commercial Cleaning.</description>
            {''.join(feed_items)}
        </channel>
    </rss>
    """

    return HttpResponse(rss_content, content_type="application/rss+xml")


def local_services(request):
    return redirect("local_area_index_default")


def local_area_index(request, letter="a"):
    location_name = "Adelaide"
    letters = [chr(code) for code in range(ord("A"), ord("Z") + 1)]
    current_letter = letter.upper()
    matching_areas = _get_letter_areas(current_letter)

    services = _get_adelaide_services()

    matching_areas_by_letter = {
        area_letter: _get_letter_areas(area_letter)
        for area_letter in letters
    }

    # The no-letter URL is the main Adelaide local SEO hub.
    is_adelaide_hub = (
        getattr(request.resolver_match, "url_name", None)
        == "local_area_index_default"
    )
    related_areas = (
        _get_adelaide_areas() if is_adelaide_hub else matching_areas
    )

    if is_adelaide_hub:
        page_title = "Professional Cleaning Services Adelaide | YD Commercial Cleaning"
        page_description = (
            "Professional cleaning services in Adelaide, SA for homes, offices "
            "and commercial properties. Explore Adelaide suburbs, cleaning "
            "services and request a free quote from YD Commercial Cleaning."
        )
    else:
        page_title = (
            f"Adelaide Cleaning Areas Starting With {current_letter} | "
            "YD Commercial Cleaning"
        )
        page_description = (
            f"Explore Adelaide suburbs and professional cleaning services for "
            f"areas starting with {current_letter}. Get a free quote from "
            "YD Commercial Cleaning."
        )

    context = {
        "location_name": location_name,
        "page_title": page_title,
        "page_description": page_description,
        "letters": letters,
        "current_letter": current_letter,
        "matching_areas": matching_areas,
        "related_areas": related_areas,
        "services": services,
        "related_services": _select_adelaide_service_links(services),
        "matching_areas_by_letter": matching_areas_by_letter,
        "is_adelaide_hub": is_adelaide_hub,
    }

    return render(request, "services/location_index.html", context)

def local_suburb_detail(request, area_slug):
    location_name = "Adelaide"

    suburb_data = ADELAIDE_LOCAL_AREAS.get(area_slug)
    if not suburb_data:
        unique_content = ADELAIDE_LOCAL_CONTENT.get(area_slug)
        if unique_content:
            suburb = _get_suburb_by_slug(area_slug)
            if not suburb:
                raise Http404("Adelaide service area not found")
            suburb_data = {
                "name": suburb["name"],
                "postcode": suburb["postcode"],
                **unique_content,
            }

    if not suburb_data:
        suburb = _get_suburb_by_slug(area_slug)
        if not suburb:
            raise Http404("Adelaide service area not found")

        try:
            postcode = int(suburb["postcode"])
        except (KeyError, TypeError, ValueError):
            raise Http404("Adelaide service area not found") from None

        if not 5000 <= postcode <= 5199:
            raise Http404("Adelaide service area not found")

        suburb_data = {
            "name": suburb["name"],
            "postcode": suburb["postcode"],
            "letter": area_slug[:1].upper(),
        }

    suburb_name = suburb_data["name"]
    suburb_data = {
        **suburb_data,
        "letter": suburb_data.get("letter") or suburb_name[0].upper(),
    }
    postcode = suburb_data.get("postcode", "")

    # Apply unique content when a suburb has a dedicated content record.
    unique_content = ADELAIDE_LOCAL_CONTENT.get(area_slug)

    if unique_content:
        suburb_data = {
            **suburb_data,
            **unique_content,
        }

    # ---------------------------------------------------------
    # 4. Existing Adelaide services
    # ---------------------------------------------------------
    services = _get_adelaide_services()

    # ---------------------------------------------------------
    # 5. Existing featured reviews
    # ---------------------------------------------------------
    db_reviews = Review.objects.filter(
        featured=True
    ).order_by("-created_at")[:3]

    google_reviews = [
        {
            "reviewer_name": r.customer_name,
            "review_text": r.review_text,
            "rating": r.rating,
            "rating_stars": r.stars(),
        }
        for r in db_reviews
    ]

    # ---------------------------------------------------------
    # 6. SEO title / description
    #
    #    Controlled pages use their custom SEO data.
    #    Fallback pages get safe generated metadata.
    # ---------------------------------------------------------
    page_title = suburb_data.get(
        "seo_title",
        f"{suburb_name} Cleaning Services | YD Commercial Cleaning",
    )

    page_description = suburb_data.get(
        "meta_description",
        (
            f"Professional cleaning services in {suburb_name}, "
            f"Adelaide for homes, offices, rental properties and businesses. "
            f"Request a free quote from YD Commercial Cleaning."
        ),
    )

    # ---------------------------------------------------------
    # 7. FAQ section
    # ---------------------------------------------------------
    faq_section = _get_faq_section(
        "suburb_detail",
        suburb_name=suburb_name,
        location_name=location_name,
    )

    # ---------------------------------------------------------
    # 8. Nearby areas
    #
    #    Only controlled nearby pages become clickable.
    #    This preserves the safe behaviour already implemented.
    # ---------------------------------------------------------
    controlled_areas_by_name = {
        area["name"].casefold(): area
        for area in _get_adelaide_areas()
    }
    nearby_area_links = []
    seen_nearby_slugs = set()

    for nearby_name in suburb_data.get("nearby_areas", []):
        nearby_area = controlled_areas_by_name.get(nearby_name.casefold())
        if (
            nearby_area
            and nearby_area["slug"] != area_slug
            and nearby_area["slug"] not in seen_nearby_slugs
        ):
            nearby_area_links.append(nearby_area)
            seen_nearby_slugs.add(nearby_area["slug"])

    # ---------------------------------------------------------
    # 9. Fallback content for suburbs that don't yet have a
    #    dedicated controlled content record.
    #
    #    Aberfoyle Park and future controlled pages keep their
    #    unique content unchanged.
    # ---------------------------------------------------------
    local_intro = suburb_data.get("intro")

    if not local_intro:
        local_intro = (
            f"YD Commercial Cleaning provides professional cleaning "
            f"services for homes, rental properties, offices and businesses "
            f"in {suburb_name}, Adelaide. Whether you need regular cleaning, "
            f"a one-off clean, end-of-lease cleaning or commercial cleaning, "
            f"we can tailor the service to your property's requirements."
        )

    local_overview = suburb_data.get("local_overview")

    if not local_overview:
        local_overview = (
            f"Cleaning requirements depend on the space, its condition and "
            f"how it is used. We can discuss the scope for your {suburb_name} "
            f"property before preparing a quote."
        )

    residential_content = suburb_data.get("residential_content")

    if not residential_content:
        residential_content = (
            f"Residential options in {suburb_name} include house cleaning, "
            f"regular house cleaning, deep cleaning and end-of-lease "
            f"cleaning. Tell us which areas need attention and your preferred "
            f"schedule so we can discuss a suitable scope."
        )

    commercial_content = suburb_data.get("commercial_content")

    if not commercial_content:
        commercial_content = (
            f"Commercial and office cleaning in {suburb_name} can be planned "
            f"around your workplace, required cleaning tasks and preferred "
            f"schedule. Share these details when requesting a quote."
        )

    why_local = suburb_data.get("why_local")

    if not why_local:
        why_local = (
            f"Include your {suburb_name} location, property type and cleaning "
            f"priorities in your enquiry. This helps us understand the work "
            f"you would like quoted."
        )

    # ---------------------------------------------------------
    # 10. Fallback nearby-area display.
    #
    #     Keep the template compatible with the existing design.
    # ---------------------------------------------------------
    nearby_areas = suburb_data.get("nearby_areas", [])

    # ---------------------------------------------------------
    # 11. Build ONE canonical FAQ section
    #
    #     The shared FAQ component uses faq_section.
    #     Keep local_faqs available for backward compatibility,
    #     but do not create a second FAQ section from it.
    # ---------------------------------------------------------
    local_faqs = suburb_data.get("faqs")

    if not local_faqs:
        local_faqs = [
            {
                "question": (
                    f"Do you provide cleaning services in {suburb_name}?"
                ),
                "answer": (
                    f"Yes. YD Commercial Cleaning Services provides "
                    f"residential and commercial cleaning services in "
                    f"{suburb_name} and surrounding Adelaide areas."
                ),
            },
            {
                "question": (
                    f"What cleaning services are available in {suburb_name}?"
                ),
                "answer": (
                    "Depending on your property and requirements, services "
                    "can include house cleaning, office cleaning, commercial "
                    "cleaning, end-of-lease cleaning and window cleaning."
                ),
            },
            {
                "question": (
                    f"Can I request a cleaning quote for my "
                    f"{suburb_name} property?"
                ),
                "answer": (
                    f"Yes. Contact YD Commercial Cleaning Services with your "
                    f"property type, location and cleaning requirements and "
                    f"we can provide a tailored quote."
                ),
            },
        ]

    # ---------------------------------------------------------
    # IMPORTANT:
    # Use the suburb-specific FAQs as the ONE public FAQ section.
    # This prevents the template from needing a separate
    # local_faqs FAQ component.
    # ---------------------------------------------------------
    faq_section = {
        "page_key": f"suburb:{area_slug}",
        "section_class": "section faq-section suburb-faq-section",
        "title": f"{suburb_name} Cleaning FAQs",
        "description": (
            f"Common questions about cleaning services in "
            f"{suburb_name}, Adelaide, including residential, "
            f"commercial and end-of-lease cleaning."
        ),
        "entries": local_faqs,
    }


    # ---------------------------------------------------------
    # 12. Render the SAME new Adelaide suburb template
    # ---------------------------------------------------------
    context = {
        "location_name": location_name,
        "suburb_name": suburb_name,
        "suburb": suburb_data,
        "postcode": postcode,

        "page_title": page_title,
        "page_description": page_description,

        "services": services,
        "related_services": _select_adelaide_service_links(
            services,
            limit=len(services),
            location_slug=slugify(suburb_name),
        ),
        "google_reviews": google_reviews,
        "gallery_items": list(
            GalleryItem.objects.filter(
                featured=True,
                before_image__gt="",
                after_image__gt="",
            )
            .filter(Q(suburb__iexact=suburb_name) | Q(suburb=""))
            .order_by("-created_at")[:3]
        ),
        "local_hero_photo": _local_area_hero_photo(suburb_name),

        # ONE canonical FAQ section
        "faq_section": faq_section,

        "local_intro": local_intro,
        "local_overview": local_overview,
        "residential_content": residential_content,
        "commercial_content": commercial_content,
        "why_local": why_local,

        "nearby_areas": nearby_areas,
        "nearby_area_links": nearby_area_links,

        "quick_quote_preset_location": f"{suburb_name} {postcode}".strip(),
        "local_quote_anchor": "#quick-quote-suburb",
    }
    context["page_image"] = (
        f"{settings.SITE_URL.rstrip('/')}{context['local_hero_photo']['url']}"
    )

    quote_context = _quick_quote_context(request)
    context.update(quote_context)
    if quote_context["quick_quote_submitted"] and request.headers.get(
        "x-requested-with"
    ) == "XMLHttpRequest":
        return JsonResponse(
            {
                "success": quote_context["quick_quote_message_status"] == "success",
                "message": quote_context["quick_quote_message"],
                "errors": quote_context["quick_quote_form"].errors.get_json_data(),
                "workflow_key": quote_context["quick_quote_form"]["workflow_key"].value(),
            },
            status=quote_context["quick_quote_response_status"],
        )

    return render(
        request,
        "services/suburb_detail.html",
        context,
    )


# ====================================================
# SEO Service Page View
# ====================================================

def _get_canonical_service_redirect_path(service_slug):
    """
    Redirect legacy service URL variants to the canonical
    /services/<service>-adelaide-<location>/ form.

    Existing URLs are preserved through permanent redirects; no route is
    removed by this helper.
    """
    slug = (service_slug or "").lower().strip("-")
    if not slug:
        return None

    if slug == "residential-cleaning-norwood":
        return "/services/house-cleaning-adelaide-norwood/"

    # Legacy base-service aliases such as:
    # commercial-office-cleaning-adelaide -> commercial-cleaning-adelaide
    # bathroom-deep-cleaning-adelaide -> bathroom-cleaning-adelaide
    alias_target = SERVICE_SLUG_ALIASES.get(slug)
    if alias_target and alias_target != slug:
        canonical_base = alias_target
        if not canonical_base.endswith("-adelaide"):
            canonical_base = f"{canonical_base}-adelaide"
        return f"/services/{canonical_base}/"

    # Base service URLs are duplicates of the canonical Adelaide service URL.
    # Redirect them before they can compete with the -adelaide URL in search.
    if slug in SERVICE_DEFINITIONS:
        return f"/services/{slug}-adelaide/"

    # Preserve the historical duplicated Adelaide CBD form while
    # redirecting it to the cleaner canonical URL.
    if slug.endswith("-adelaide-adelaide-cbd"):
        base_slug = slug[:-len("-adelaide-cbd")]
        return f"/services/{base_slug}-adelaide-cbd/"

    # Canonical location URLs use:
    # <service>-adelaide-<location>
    # Resolve legacy service-family aliases before accepting the URL.
    for location_slug in sorted(LOCATION_ALIASES, key=len, reverse=True):
        suffix = f"-adelaide-{location_slug}"
        if slug.endswith(suffix):
            base_slug = slug[:-len(suffix)]

            # Legacy alias keys may include the Adelaide suffix.
            legacy_base = f"{base_slug}-adelaide"
            alias_target = SERVICE_SLUG_ALIASES.get(
                legacy_base,
                SERVICE_SLUG_ALIASES.get(base_slug),
            )

            if alias_target:
                canonical_base = alias_target.removesuffix("-adelaide")
                canonical_slug = (
                    f"{canonical_base}-adelaide-{location_slug}"
                )
                if canonical_slug != slug:
                    return f"/services/{canonical_slug}/"

            return None


    # Legacy location URLs use:
    # <service>-<location>
    # Convert them to:
    # <service>-adelaide-<location>
    for location_slug in sorted(LOCATION_ALIASES, key=len, reverse=True):
        suffix = f"-{location_slug}"
        if slug.endswith(suffix) and not slug.endswith(f"-adelaide-{location_slug}"):
            if location_slug == "adelaide":
                return None

            base_slug = slug[: -len(suffix)]

            # Resolve a legacy service-family alias before building the
            # canonical location URL.
            base_slug = SERVICE_SLUG_ALIASES.get(base_slug, base_slug)

            canonical_slug = f"{base_slug}-adelaide-{location_slug}"
            if canonical_slug:
                return f"/services/{canonical_slug}/"

    return None




def _normalize_service_slug(service_slug):
    """Resolve a service/location URL to its canonical base service slug."""
    slug = (service_slug or "").lower().strip("-")

    location_slugs = set(LOCATION_ALIASES.keys())
    for areas in ADELAIDE_SUBURBS.values():
        for area in areas:
            location_slugs.add(_slugify_area(area))

    # Remove the longest matching location suffix.
    for location_slug in sorted(location_slugs, key=len, reverse=True):
        suffix = f"-{location_slug}"
        if slug.endswith(suffix):
            slug = slug[:-len(suffix)]
            break

    # Resolve legacy aliases before stripping the Adelaide suffix.
    alias_target = SERVICE_SLUG_ALIASES.get(slug)
    if alias_target:
        return alias_target

    # Remove Adelaide suffix for standard service slugs.
    if slug.endswith("-adelaide"):
        slug = slug[:-len("-adelaide")]

    # Resolve aliases exposed by suffix removal.
    slug = SERVICE_SLUG_ALIASES.get(slug, slug)

    # Prefer an existing canonical SEO definition.
    if slug in SERVICE_DEFINITIONS:
        return slug

    # Fall back to an existing database service record.
    if Service.objects.filter(slug=slug).exists():
        return slug

    adelaide_slug = f"{slug}-adelaide"
    if Service.objects.filter(slug=adelaide_slug).exists():
        return slug

    return slug




def _get_location_from_slug(slug):
    """
    Extract suburb/location from SEO URL slug.

    Example:
    carpet-steam-cleaning-north-adelaide
    -> North Adelaide
    """

    slug = slug.lower().strip("-")


    # 1. Check SEO aliases first
    for location_slug, location_name in sorted(
        LOCATION_ALIASES.items(),
        key=lambda x: len(x[0]),
        reverse=True
    ):
        if slug.endswith(location_slug):
            return location_name


    # 2. Fallback: check ADELAIDE_SUBURBS database
    for areas in ADELAIDE_SUBURBS.values():

        for area in areas:

            suburb_slug = _slugify_area(area)

            if slug.endswith(suburb_slug):
                return area["name"]


    # 3. Remove Adelaide suffix
    if slug.endswith("-adelaide"):
        return "Adelaide"


    return "Adelaide"


def _service_base_slug(service_slug):
    slug = str(service_slug or "").strip().strip("/").lower()
    for location_slug in sorted(LOCATION_ALIASES, key=len, reverse=True):
        suffixes = (f"-adelaide-{location_slug}", f"-{location_slug}")
        matched_suffix = next((suffix for suffix in suffixes if slug.endswith(suffix)), None)
        if matched_suffix:
            slug = slug[: -len(matched_suffix)]
            break
    if slug.endswith("-adelaide"):
        slug = slug.removesuffix("-adelaide")
    alias_target = SERVICE_SLUG_ALIASES.get(slug)
    if alias_target:
        slug = alias_target.removesuffix("-adelaide")
    return slug


def _normalize_related_services(
    related_services,
    location_name="Adelaide",
    *,
    active_service_slugs=None,
    active_service_names=None,
):
    if active_service_slugs is None:
        active_service_rows = list(
            Service.objects.filter(is_active=True).values_list("slug", "name")
        )
        active_service_names = dict(active_service_rows)
        active_service_slugs = set(active_service_names)
    else:
        active_service_names = active_service_names or {}

    active_slugs_by_base = {
        _service_base_slug(slug): slug
        for slug in active_service_slugs
    }
    active_base_slugs = set(active_slugs_by_base)
    valid_base_slugs = set(SERVICE_DEFINITIONS) | active_base_slugs
    location_slug = slugify(location_name) if location_name else ""
    normalized = []
    seen = set()

    for item in related_services or []:
        if isinstance(item, dict):
            raw_slug = item.get("slug") or item.get("service_slug") or item.get("name") or ""
            explicit_label = item.get("label") or item.get("title") or item.get("name")
        else:
            raw_slug = str(item).strip()
            explicit_label = ""

        if not raw_slug:
            continue

        base_slug = _service_base_slug(raw_slug)
        if base_slug not in valid_base_slugs:
            continue

        curated_locations = get_curated_service_location_slugs(base_slug)
        candidates = (
            [f"{base_slug}-adelaide-{location_slug}"]
            if location_slug
            and location_slug != "adelaide"
            and location_slug in curated_locations
            else []
        )
        candidates.extend((f"{base_slug}-adelaide", base_slug))
        target_slug = next(
            (candidate for candidate in candidates if candidate in active_service_slugs),
            None,
        )
        if not target_slug and base_slug in SERVICE_DEFINITIONS:
            target_slug = f"{base_slug}-adelaide"
        if not target_slug:
            active_base_slug = active_slugs_by_base.get(base_slug)
            if active_base_slug in {base_slug, f"{base_slug}-adelaide"}:
                target_slug = active_base_slug
        if not target_slug or target_slug in seen:
            continue

        seen.add(target_slug)
        definition = SERVICE_DEFINITIONS.get(base_slug, {})
        label = (
            explicit_label
            or active_service_names.get(target_slug)
            or definition.get("title")
            or definition.get("service_name")
            or base_slug.replace("-", " ").title()
        )
        normalized.append({"slug": target_slug, "label": label})

    return normalized


def _build_related_service_links(service_slug, service_obj=None, location_name="Adelaide"):
    base_slug = _service_base_slug(service_slug)
    profile_slug = SERVICE_PROFILE_ALIASES.get(base_slug, base_slug)
    definition = SERVICE_DEFINITIONS.get(profile_slug, {})
    direct = getattr(service_obj, "related_services", None) or definition.get(
        "related_services", []
    )
    candidates = []
    seen_bases = {base_slug, profile_slug}

    def add_candidate(value):
        if isinstance(value, dict):
            value = value.get("slug") or value.get("service_slug") or value.get("name")
        related_base = _service_base_slug(value)
        if related_base and related_base not in seen_bases:
            seen_bases.add(related_base)
            candidates.append(related_base)

    for value in direct or []:
        add_candidate(value)

    for other_slug, other_definition in SERVICE_DEFINITIONS.items():
        other_related = other_definition.get("related_services", [])
        if any(_service_base_slug(value) == profile_slug for value in other_related):
            add_candidate(other_slug)

    for fallback_slug in SERVICE_RELATED_FALLBACKS.get(base_slug, ()):
        add_candidate(fallback_slug)

    active_records = list(
        Service.objects.filter(is_active=True)
        .only("slug", "name")
        .order_by("name", "slug")
    )
    active_service_slugs = {record.slug for record in active_records}
    active_service_names = {record.slug: record.name for record in active_records}

    normalized = _normalize_related_services(
        candidates,
        location_name,
        active_service_slugs=active_service_slugs,
        active_service_names=active_service_names,
    )

    return normalized[:6]


def _select_adelaide_service_links(services, limit=6, location_slug=None):
    preferred_order = (
        "house-cleaning",
        "commercial-cleaning",
        "office-cleaning",
        "end-of-lease-cleaning",
        "carpet-cleaning",
        "window-cleaning",
        "deep-cleaning",
        "bond-cleaning",
    )
    by_base_slug = {}
    for service in services:
        by_base_slug.setdefault(_service_base_slug(service.get("slug")), service)

    selected = []
    seen = set()
    for service_slug in preferred_order:
        service = by_base_slug.get(service_slug)
        if service and service_slug not in seen:
            selected.append(service)
            seen.add(service_slug)
        if limit is not None and len(selected) >= limit:
            break

    if limit is None or len(selected) < limit:
        for service in services:
            base_slug = _service_base_slug(service.get("slug"))
            if base_slug and base_slug not in seen:
                selected.append(service)
                seen.add(base_slug)
            if limit is not None and len(selected) >= limit:
                break

    links = []
    for service in selected:
        service_link = dict(service)
        base_slug = _service_base_slug(service.get("slug"))
        if (
            location_slug
            and location_slug in get_curated_service_location_slugs(base_slug)
        ):
            service_link["url"] = reverse(
                "service_page",
                kwargs={
                    "service_slug": f"{base_slug}-adelaide-{location_slug}",
                },
            )
        links.append(service_link)

    return links


def _get_service_hero_image_path(service_slug):
    if not service_slug:
        return "/static/images/logo.jpeg"

    static_dir = os.path.join(settings.BASE_DIR, "static", "images", "services")
    candidates = [
        f"{service_slug}.webp",
        f"{service_slug}.jpg",
        f"{service_slug}.svg",
        f"{service_slug}-adelaide.webp",
        f"{service_slug}-adelaide.jpg",
        f"{service_slug}-adelaide.svg",
    ]

    for fname in candidates:
        if os.path.exists(os.path.join(static_dir, fname)):
            return f"/static/images/services/{fname}"

    return "/static/images/logo.jpeg"


def _usable_service_packages(packages):
    return [
        {
            **package,
            "name": package["name"].strip(),
            "description": package["description"].strip(),
            "price": str(package.get("price") or "").strip(),
        }
        for package in packages or []
        if isinstance(package, dict)
        and isinstance(package.get("name"), str)
        and package["name"].strip()
        and isinstance(package.get("description"), str)
        and package["description"].strip()
    ]


def _merge_service_faqs(database_faqs, service_slug):
    profile_slug = SERVICE_PROFILE_ALIASES.get(
        _service_base_slug(service_slug),
        _service_base_slug(service_slug),
    )
    merged = []
    seen_questions = set()

    for source in (database_faqs or [], get_service_faqs(profile_slug)):
        for item in source:
            if not isinstance(item, dict):
                continue
            question = item.get("question") or item.get("q") or item.get("title")
            answer = item.get("answer") or item.get("a") or item.get("description")
            if not question or not answer:
                continue

            normalized_question = " ".join(str(question).casefold().split())
            if normalized_question in seen_questions:
                continue
            seen_questions.add(normalized_question)
            merged.append({"question": str(question), "answer": str(answer)})
        if len(merged) >= 5:
            break
    return merged


def _service_context_from_model(service_obj):
    slug = getattr(service_obj, "slug", "")
    profile_slug = _normalize_service_slug(slug)
    profile_slug = SERVICE_PROFILE_ALIASES.get(profile_slug, profile_slug)
    definition = _service_context_from_definition(profile_slug) or {}
    hero_image = getattr(service_obj, "hero_image", None)
    hero_url = hero_image.url if hero_image else None
    if not hero_url:
        hero_url = definition.get("hero_image") or _get_service_hero_image_path(slug)

    description = service_obj.description or definition.get("description", "")
    packages = _usable_service_packages(service_obj.packages)
    if not packages:
        packages = _usable_service_packages(definition.get("packages"))

    return {
        "slug": slug,
        "title": service_obj.name or definition.get("title", "Cleaning Service"),
        "meta_title": getattr(service_obj, "meta_title", "") or definition.get("meta_title", ""),
        "meta_description": (
            getattr(service_obj, "meta_description", "")
            or definition.get("meta_description")
            or description
        ),
        "heading": definition.get("heading") if not service_obj.name else service_obj.name,
        "description": description,
        "overview": service_obj.overview or definition.get("overview", ""),
        "introduction": service_obj.introduction or definition.get("introduction", ""),
        "included": service_obj.included or definition.get("included", []),
        "packages": packages,
        "hero_image": hero_url,
        "image_alt": definition.get("image_alt", f"{service_obj.name} in Adelaide"),
        "gallery": definition.get("gallery", []),
        "problems": service_obj.problems or definition.get("problems", []),
        "process": service_obj.process or definition.get("process", []),
        "benefits": definition.get("benefits", []),
        "ideal_for": service_obj.ideal_for or definition.get("ideal_for", []),
        "industries": service_obj.industries or definition.get("industries", []),
        "faqs": _merge_service_faqs(service_obj.faqs, slug),
        "related_services": definition.get("related_services", []),
        "locations": definition.get("locations", ["Adelaide"]),
        "location_content": definition.get("location_content", ""),
    }


def _service_context_from_definition(service_slug, location_name="Adelaide"):
    definition = SERVICE_DEFINITIONS.get(service_slug)
    if not definition:
        return None
    hero_path = _get_service_hero_image_path(service_slug)

    # Build a rich context merging available definition fields and sensible defaults
    return {
        "slug": service_slug,
        "title": definition.get("title", definition.get("service_name", "Cleaning Service")),
        "meta_title": definition.get("meta_title", ""),
        "location_content": definition.get("location_content", {}).get(
            location_name.lower().replace(" ", "-"),
            ""
        ),
        "heading": definition.get("heading", definition.get("service_name", "Cleaning Service")),
        "description": definition.get("description", definition.get("overview", "")).format(location=location_name, suburb=location_name) if definition.get("description") else "",
        "overview": definition.get("overview", "").format(location=location_name) if definition.get("overview") else "",
        "meta_description": definition.get("meta_description", definition.get("description", "")).format(location=location_name) if definition.get("meta_description") or definition.get("description") else "",
        "introduction": definition.get("introduction", definition.get("overview", "")).format(location=location_name) if definition.get("introduction") or definition.get("overview") else "",
        "included": definition.get("included", []),
        "packages": _usable_service_packages(definition.get("packages")),
        "hero_image": definition.get("hero_image", hero_path),
        "image_alt": definition.get("image_alt", f"{definition.get('title', definition.get('service_name', 'Cleaning Service'))} in {location_name}, Adelaide"),
        "gallery": definition.get("gallery", []),
        "problems": definition.get("problems", []),
        "process": definition.get("process", []),
        "benefits": definition.get("benefits", []),
        "ideal_for": definition.get("ideal_for", []),
        "industries": definition.get("industries", []),
        "faqs": (
            definition.get("faqs")
            or get_service_faqs(service_slug)
            or []
        ),
        "related_services": definition.get("related_services", []),
        "locations": definition.get("locations", [location_name]),
    }


def _get_service_google_reviews(limit=6):
    google_reviews = get_public_google_reviews(limit=limit)

    if not google_reviews:
        try:
            google_reviews = get_google_reviews_api()
        except Exception as exc:
            logger.warning(
                "Unable to fetch live Google reviews for service page: %s",
                exc,
            )
            google_reviews = []

    if not google_reviews:
        recent_reviews = Review.objects.order_by("-created_at")[:limit]
        google_reviews = [
            {
                "reviewer_name": review.customer_name,
                "review_text": review.review_text,
                "rating": getattr(review, "stars", lambda: None)(),
            }
            for review in recent_reviews
        ]

    return google_reviews

def _build_service_resource_links(service_slug, location):
    profile_slug = _service_base_slug(service_slug)
    profile_slug = SERVICE_PROFILE_ALIASES.get(profile_slug, profile_slug)
    guide_links = [
        {
            "label": SERVICE_GUIDE_TITLES[guide_slug],
            "url": reverse("guide_detail", kwargs={"guide_slug": guide_slug}),
        }
        for guide_slug in SERVICE_GUIDE_LINKS.get(profile_slug, ())
        if guide_slug in SERVICE_GUIDE_TITLES
    ]

    blog_slugs = SERVICE_BLOG_LINKS.get(profile_slug, ())
    blog_titles = dict(
        BlogPost.objects.filter(published=True, slug__in=blog_slugs).values_list(
            "slug", "title"
        )
    )
    blog_links = [
        {
            "label": blog_titles[blog_slug],
            "url": reverse("blog_detail", kwargs={"blog_slug": blog_slug}),
        }
        for blog_slug in blog_slugs
        if blog_slug in blog_titles
    ]

    local_area_link = None
    if location:
        local_area = next(
            (
                area
                for area in _get_adelaide_areas()
                if area["name"].casefold() == location.casefold()
            ),
            None,
        )
        if local_area:
            local_area_link = {
                "label": f"Cleaning services in {local_area['name']}",
                "url": reverse(
                    "local_suburb_detail",
                    kwargs={"area_slug": local_area["slug"]},
                ),
            }

    return {
        "guides": guide_links,
        "articles": blog_links,
        "local_area": local_area_link,
        "directory_url": reverse("local_area_index_default"),
    }

def legacy_service_redirect(request, service_slug):
    canonical_path = _get_canonical_service_redirect_path(service_slug)
    if canonical_path:
        return redirect(canonical_path, permanent=True)

    normalized_slug = _normalize_service_slug(service_slug)
    if normalized_slug not in SERVICE_DEFINITIONS and not Service.objects.filter(
        is_active=True,
        slug__in=(normalized_slug, f"{normalized_slug}-adelaide"),
    ).exists():
        raise Http404("Service not found")

    return redirect(
        f"/services/{service_slug}/",
        permanent=True
    )


def _get_why_choose_context(
    request,
    service=None,
    location=None,
    suburb_name=None,
):
    """
    Build page-specific Why Choose Us content.

    Priority:
    1. Exact service profile
    2. Location/suburb profile
    3. Existing page-specific fallback
    4. Generic fallback
    """

    path = request.path.lower()

    # ========================================================
    # SERVICE-SPECIFIC CONTENT
    # ========================================================

    if service:

        service_slug = (
            service.get("slug")
            or service.get("service_slug")
            or ""
        )

        service_slug = _service_base_slug(service_slug)
        service_slug = SERVICE_PROFILE_ALIASES.get(service_slug, service_slug)

        service_key = f"service:{service_slug}"

        service_config = WHY_CHOOSE_PAGE_CONFIG.get(service_key)

        if service_config:
            return copy.deepcopy(service_config)

        # ----------------------------------------------------
        # Safe service fallback
        # ----------------------------------------------------

        service_title = (
            service.get("title")
            or service.get("heading")
            or service_slug.replace("-", " ").title()
        )

        service_name = (
            service_title
            .replace(" Adelaide", "")
            .strip()
        )

        service_location = location or "Adelaide"

        return {
            "heading": (
                f"Why Choose YD for "
                f"{service_name} in {service_location}?"
            ),
            "intro": (
                f"Professional {service_name.lower()} in "
                f"{service_location}, with a practical approach "
                f"to quality, communication and reliable service."
            ),
            "cards": [
                {
                    "icon": "🧼",
                    "title": "Service-Focused Cleaning",
                    "text": (
                        f"Cleaning planned around the specific "
                        f"requirements of {service_name.lower()}."
                    ),
                },
                {
                    "icon": "🔎",
                    "title": "Attention to Detail",
                    "text": (
                        "Important areas are considered according "
                        "to the condition and requested cleaning scope."
                    ),
                },
                {
                    "icon": "📋",
                    "title": "Clear Cleaning Scope",
                    "text": (
                        "We discuss the property and requested "
                        "service requirements before cleaning begins."
                    ),
                },
                {
                    "icon": "📅",
                    "title": "Flexible Scheduling",
                    "text": (
                        f"Arrange {service_name.lower()} around "
                        "your preferred timing and property access."
                    ),
                },
                {
                    "icon": "💬",
                    "title": "Clear Communication",
                    "text": (
                        "Straightforward communication helps "
                        "customers understand the service arrangement."
                    ),
                },
                {
                    "icon": "📍",
                    "title": f"Local {service_location} Service",
                    "text": (
                        f"Professional cleaning support for "
                        f"{service_location} and surrounding areas."
                    ),
                },
            ],
        }

    # ========================================================
    # SUBURB / LOCATION CONTENT
    # ========================================================

    if suburb_name:

        return {
            "heading": (
                f"Why Choose YD Cleaning in {suburb_name}?"
            ),
            "intro": (
                f"Local cleaning services for homes, rentals and "
                f"businesses in {suburb_name}, with flexible "
                f"bookings and professional service."
            ),
            "cards": [
                {
                    "icon": "📍",
                    "title": f"Local {suburb_name} Service",
                    "text": (
                        f"We provide cleaning support for properties "
                        f"in {suburb_name} and surrounding Adelaide areas."
                    ),
                },
                {
                    "icon": "🏠",
                    "title": "Residential Cleaning",
                    "text": (
                        "Cleaning options are available for homes, "
                        "rental properties and moving-related cleaning."
                    ),
                },
                {
                    "icon": "🏢",
                    "title": "Commercial Cleaning",
                    "text": (
                        "Businesses can arrange cleaning around "
                        "their workplace requirements and schedules."
                    ),
                },
                {
                    "icon": "📅",
                    "title": "Flexible Scheduling",
                    "text": (
                        "Discuss suitable dates, times and cleaning "
                        "frequency for your property."
                    ),
                },
                {
                    "icon": "💬",
                    "title": "Clear Communication",
                    "text": (
                        "We keep service requirements and booking "
                        "details straightforward."
                    ),
                },
                {
                    "icon": "✅",
                    "title": "Quality-Focused Results",
                    "text": (
                        "Our cleaning approach focuses on practical, "
                        "thorough and presentable results."
                    ),
                },
            ],
        }

    # ========================================================
    # PAGE-SPECIFIC STATIC CONTENT
    # ========================================================

    page_map = {
        "/": "home",
        "/about/": "about",
        "/corporate-cleaning/": "corporate",
        "/insurance/": "insurance",
        "/referral-program/": "referral",
        "/eco-friendly-cleaning/": "eco-friendly",
        "/emergency-cleaning/": "emergency",
        "/careers/": "careers",
        "/contact/": "contact",
        "/privacy-policy/": "privacy",
        "/terms/": "terms",
        "/booking-terms/": "booking-terms",
    }

    normalized_path = path.rstrip("/") + "/"

    page_key = page_map.get(normalized_path)

    if page_key:
        config = WHY_CHOOSE_PAGE_CONFIG.get(page_key)

        if config:
            return copy.deepcopy(config)

    # ========================================================
    # GLOBAL FALLBACK
    # ========================================================

    return {
        "heading": "Why Choose YD Commercial Cleaning?",
        "intro": (
            "Professional cleaning services across Adelaide "
            "with reliable communication, flexible scheduling "
            "and quality-focused cleaning."
        ),
        "cards": [
            {
                "icon": "⭐",
                "title": "Professional Service",
                "text": (
                    "A professional approach to every cleaning "
                    "requirement."
                ),
            },
            {
                "icon": "🧼",
                "title": "Quality-Focused Cleaning",
                "text": (
                    "Structured cleaning designed around the "
                    "requirements of your property."
                ),
            },
            {
                "icon": "📅",
                "title": "Flexible Scheduling",
                "text": (
                    "Cleaning arrangements can be planned "
                    "around your preferred timing."
                ),
            },
            {
                "icon": "💬",
                "title": "Clear Communication",
                "text": (
                    "Straightforward communication before, "
                    "during and after service."
                ),
            },
            {
                "icon": "📍",
                "title": "Adelaide Service",
                "text": (
                    "Cleaning support available across Adelaide "
                    "and surrounding areas."
                ),
            },
            {
                "icon": "🤝",
                "title": "Customer-Focused Approach",
                "text": (
                    "Cleaning requirements are considered around "
                    "your property and requested outcome."
                ),
            },
        ],
    }


def _build_service_faq_section(service, service_slug, location):
    """
    Build a service-specific FAQ section.

    Existing service FAQs are used first.
    A small fallback is provided for older services
    that do not yet have FAQ data.
    """

    service_title = service.get("title", "Cleaning Service")
    service_name = service.get("service_name", service_title)

    raw_faqs = service.get("faqs") or []

    entries = []

    for item in raw_faqs:

        if not isinstance(item, dict):
            continue

        question = (
            item.get("question")
            or item.get("q")
            or item.get("title")
        )

        answer = (
            item.get("answer")
            or item.get("a")
            or item.get("description")
        )

        if question and answer:

            try:
                answer = str(answer).format(
                    location=location,
                    location_name=location,
                    service_title=service_title,
                    service_name=service_name,
                )
            except (KeyError, ValueError):
                answer = str(answer)

            entries.append(
                {
                    "question": str(question),
                    "answer": answer,
                }
            )

    if entries:

        return {
            "page_key": f"service:{service_slug}",
            "section_class": (
                "section faq-section service-faq-section"
            ),
            "title": f"{service_title} FAQs",
            "description": (
                f"Common questions about "
                f"{service_title.lower()} in {location}, "
                f"including preparation, inclusions and "
                f"what to expect from the cleaning process."
            ),
            "entries": entries,
        }

    return {
        "page_key": f"service:{service_slug}",
        "section_class": (
            "section faq-section service-faq-section"
        ),
        "title": f"{service_title} FAQs",
        "description": (
            f"Useful answers about {service_title.lower()} "
            f"for customers across {location}."
        ),
        "entries": [
            {
                "question": (
                    f"What is included in "
                    f"{service_title.lower()}?"
                ),
                "answer": (
                    f"Our {service_title.lower()} service "
                    f"is tailored to the property and scope "
                    f"of work. The cleaning team focuses on "
                    f"the areas most relevant to the service "
                    f"and confirms the requested scope before "
                    f"work begins."
                ),
            },
            {
                "question": (
                    f"Who is {service_title.lower()} "
                    f"suitable for?"
                ),
                "answer": (
                    f"{service_title} can be arranged for "
                    f"suitable residential and commercial "
                    f"properties depending on the service "
                    f"requirements. We can discuss your "
                    f"property and recommend the appropriate "
                    f"cleaning scope."
                ),
            },
            {
                "question": (
                    f"Can I request "
                    f"{service_title.lower()} in {location}?"
                ),
                "answer": (
                    f"Yes. YD Commercial Cleaning Services "
                    f"provides {service_title.lower()} across "
                    f"{location} and surrounding Adelaide "
                    f"areas, subject to availability."
                ),
            },
            {
                "question": (
                    f"How do I get a quote for "
                    f"{service_title.lower()}?"
                ),
                "answer": (
                    f"Send us the property details and the "
                    f"type of {service_title.lower()} you "
                    f"require. We can then review the scope "
                    f"and provide a tailored quote."
                ),
            },
        ],
    }


def _build_why_choose_section(why_choose):
    """
    Normalise Why Choose Us data for the shared template.
    """

    if not why_choose:
        return None

    cards = why_choose.get("cards") or why_choose.get("items") or []

    items = []

    for card in cards:
        if not isinstance(card, dict):
            continue

        title = card.get("title") or ""
        description = (
            card.get("description")
            or card.get("text")
            or ""
        )

        if not title and not description:
            continue

        items.append(
            {
                "icon": card.get("icon", ""),
                "title": title,
                "description": description,
                "featured": card.get("featured", False),
            }
        )

    if not items:
        return None

    return {
        "title": (
            why_choose.get("title")
            or why_choose.get("heading")
            or "Why Choose YD Commercial Cleaning?"
        ),
        "description": (
            why_choose.get("description")
            or why_choose.get("intro")
            or ""
        ),
        "items": items,
    }


def _get_page_why_choose(page_key):
    """
    Return page-specific Why Choose Us content.
    """

    config = WHY_CHOOSE_PAGE_CONFIG.get(page_key)

    if not config:
        return None

    return _build_why_choose_section(copy.deepcopy(config))


def service_page(request, service_slug):

    canonical_redirect = _get_canonical_service_redirect_path(service_slug)
    if canonical_redirect and request.path.rstrip("/") != canonical_redirect.rstrip("/"):
        return redirect(canonical_redirect, permanent=True)

    normalized_slug = _normalize_service_slug(service_slug)
    path_slug = service_slug.lower().strip("-")
    location = _get_location_from_slug(path_slug)
    location_slug = None

    for slug, name in sorted(
        LOCATION_ALIASES.items(),
        key=lambda x: len(x[0]),
        reverse=True
    ):
        if path_slug.endswith(slug):
            location_slug = slug
            break

    location_definition = (
        get_location_definition(location_slug)
        if location_slug
        else get_location_definition("adelaide")
    )

    slug_candidates = [normalized_slug]
    if path_slug != normalized_slug:
        slug_candidates.append(path_slug)
    if not normalized_slug.endswith("-adelaide"):
        slug_candidates.append(f"{normalized_slug}-adelaide")

    service_obj = Service.objects.filter(
        slug__in=slug_candidates
    ).first()

    if service_obj:
        service = _service_context_from_model(service_obj)
        # Prefer the curated SEO fields from seo_data.py when available.
        definition = _service_context_from_definition(normalized_slug)
        if definition:
            service["meta_title"] = definition.get("meta_title") or service.get("meta_title", "")
            service["meta_description"] = definition.get("meta_description") or service.get("meta_description", "")
    else:
        service = _service_context_from_definition(normalized_slug)

    if not service:
        raise Http404("Service not found")

    if normalized_slug == "standard-bathroom-cleaning":
        service["meta_title"] = (
            "Standard Bathroom Cleaning Adelaide | YD Commercial Cleaning"
        )
        service["meta_description"] = (
            "Standard bathroom cleaning in Adelaide for homes and rental "
            "properties, tailored to the surfaces and fixtures you need cleaned."
        )

    # All supported service/location combinations are included in the sitemap.
    service["indexable"] = (
        not location
        or location.casefold() == "adelaide"
        or location_slug in LOCATION_ALIASES
    )

    if location and location.casefold() != "adelaide":
        service_title = str(service.get("title") or "Cleaning Service")
        service_title = service_title.removesuffix(" Adelaide").strip()
        description = (
            service.get("meta_description")
            or service.get("description")
            or "Cleaning planned around your property requirements."
        )
        localized_description = (
            f"{service_title} in {location}, Adelaide. {description}"
        )
        if len(localized_description) > 160:
            localized_description = localized_description[:160].rsplit(" ", 1)[0]
        service["meta_description"] = localized_description

    service["related_services"] = _build_related_service_links(
        normalized_slug,
        service_obj=service_obj,
        location_name=location or "Adelaide",
    )

    service_url = f"{settings.SITE_URL.rstrip('/')}{request.path}"
    google_reviews = _get_service_google_reviews(limit=6)

    rating_values = []
    for review in google_reviews:
        rating = review.get("rating")
        if isinstance(rating, int):
            rating_values.append(rating)
        elif isinstance(rating, str):
            rating_values.append(rating.count("★") or rating.count("⭐"))

    service_review_count = len(google_reviews)
    service_average_rating = (
        round(sum(rating_values) / len(rating_values), 1)
        if rating_values
        else None
    )

    quick_quote_preset_service = normalized_slug.removesuffix("-adelaide")
    quick_quote_preset_service = {
        "bathroom-cleaning": "standard-bathroom-cleaning",
    }.get(quick_quote_preset_service, quick_quote_preset_service)
    service_choices = dict(QuickQuoteForm.base_fields["service"].choices)
    if quick_quote_preset_service not in service_choices:
        quick_quote_preset_service = "other"

    quote_context = _quick_quote_context(request)
    if quote_context["quick_quote_submitted"] and request.headers.get(
        "x-requested-with"
    ) == "XMLHttpRequest":
        return JsonResponse(
            {
                "success": quote_context["quick_quote_message_status"] == "success",
                "message": quote_context["quick_quote_message"],
                "errors": quote_context["quick_quote_form"].errors.get_json_data(),
                "workflow_key": quote_context["quick_quote_form"]["workflow_key"].value(),
            },
            status=quote_context["quick_quote_response_status"],
        )

    return render(
        request,
        "services/service_detail.html",
        {
            "service": service,
            "service_resource_links": _build_service_resource_links(
                normalized_slug,
                location or "Adelaide",
            ),
            **quote_context,
            "quick_quote_preset_service": quick_quote_preset_service,
            "quick_quote_preset_location": location or "Adelaide",
            "service_url": service_url,
            "home_url": f"{settings.SITE_URL.rstrip('/')}{reverse('home')}",
            "services_url": f"{settings.SITE_URL.rstrip('/')}{reverse('services_home')}",
            "location": location,
            "location_definition": location_definition,
            "local_hero_photo": (
                _local_area_hero_photo(location)
                if location and location.casefold() != "adelaide"
                else None
            ),
            "page_image": (
                f"{settings.SITE_URL.rstrip('/')}"
                f"{_local_area_hero_photo(location)['url']}"
                if location and location.casefold() != "adelaide"
                else None
            ),
            "local_quote_anchor": (
                "#quick-quote-service"
                if location and location.casefold() != "adelaide"
                else None
            ),
            "why_choose_section": _build_why_choose_section(
                _get_why_choose_context(
                    request,
                    service=service,
                    location=location,
                )
            ),

            "google_reviews": google_reviews,
            "service_review_count": service_review_count,
            "service_average_rating": service_average_rating,
            "hide_default_faq": True,
            "faq_section": _build_service_faq_section(
            service=service,
            service_slug=normalized_slug,
            location=location,
        ),
        }
    )

# ====================================================
# robots.txt
# Tells search engines what they can crawl
# ====================================================


def custom_404(request, exception):
    """Render the static 404 page without running global DB-backed context processors."""
    try:
        content = render_to_string("404.html")
    except Exception:
        logger.exception("Unable to render the custom 404 page.")
        content = (
            "<!doctype html><html lang=\"en\"><head>"
            "<meta charset=\"utf-8\"><meta name=\"robots\" "
            "content=\"noindex, nofollow\"><title>Page not found</title>"
            "</head><body><main><h1>Page not found</h1>"
            "<p>The requested page could not be found.</p>"
            "<a href=\"/\">Return to YD Commercial Cleaning</a>"
            "</main></body></html>"
        )
    return HttpResponse(
        content,
        status=404,
        content_type="text/html; charset=utf-8",
    )


def robots_txt(request):
    content = render_to_string("robots.txt", {"site_url": settings.SITE_URL})
    return HttpResponse(content, content_type="text/plain; charset=utf-8")

# ====================================================
# Careers page & application handler
# ====================================================


def careers(request):
    """Render careers page and accept applications."""
    if request.method == "POST":
        # Translate incoming public form fields to match the internal ModelForm
        post = request.POST.copy()

        pos_map = {
            "residential-cleaner": "residential_cleaner",
            "commercial-cleaner": "commercial_cleaner",
            "specialist-cleaner": "specialist_cleaner",
            "cleaning-team-leader": "team_leader",
            "other": "general_application",
        }
        if "position" in post:
            post["position"] = pos_map.get(post.get("position", ""), post.get("position", ""))

        emp_map = {"part-time": "part_time", "full-time": "full_time", "contract": "contractor"}
        if "employment_type" in post:
            post["employment_type"] = emp_map.get(post.get("employment_type", ""), post.get("employment_type", ""))

        exp_map = {"none": "0", "less-than-1": "0", "1-2": "1", "3-5": "3", "5-plus": "5"}
        if "experience_years" in post:
            post["years_cleaning_experience"] = exp_map.get(post.get("experience_years", ""), "")

        if "availability" in post:
            post["availability_days"] = post.get("availability", "")
        if "preferred_hours" in post:
            post["availability_hours"] = post.get("preferred_hours", "")

        working_days = request.POST.getlist("working_days")
        if working_days:
            existing = post.get("availability_days", "")
            joined = ", ".join(working_days)
            post["availability_days"] = (existing + ", " + joined).strip(", ") if existing else joined

        dl = post.get("drivers_license") or post.get("drivers_license", "")
        if dl:
            post["has_drivers_license"] = "yes" == dl
        veh = post.get("vehicle") or post.get("vehicle", "")
        if veh:
            post["has_vehicle"] = "yes" == veh

        wr_map = {"permanent-resident": "permanent_resident", "visa": "visa_holder"}
        if "work_rights" in post:
            post["work_rights"] = wr_map.get(post.get("work_rights", ""), post.get("work_rights", ""))

        if "experience" in post:
            post["previous_cleaning_experience"] = post.get("experience")

        form = CareerApplicationForm(post, request.FILES)
        if form.is_valid():
            application = form.save()

            notify_admins(
                title=f"New career application: {application.full_name}",
                message=f"Applicant {application.full_name} submitted an application.",
                notification_type="system",
                link=reverse("careers_list"),
            )

            # Send templated confirmation email
            try:
                subject = "YD Commercial Cleaning — Application Received"
                context = {"application": application}
                text = render_to_string("emails/application_received.txt", context)
                html = render_to_string("emails/application_received.html", context)

                logger.info(
                    "Career email configuration: backend=%s host=%s port=%s tls=%s ssl=%s user=%s from=%s timeout=%s",
                    settings.EMAIL_BACKEND,
                    settings.EMAIL_HOST,
                    settings.EMAIL_PORT,
                    settings.EMAIL_USE_TLS,
                    settings.EMAIL_USE_SSL,
                    settings.EMAIL_HOST_USER,
                    settings.DEFAULT_FROM_EMAIL,
                    getattr(settings, "EMAIL_TIMEOUT", None),
                )

                # Send confirmation email to the applicant
                send_mail(
                    subject,
                    text,
                    settings.DEFAULT_FROM_EMAIL,
                    [application.email],
                    html_message=html,
                    fail_silently=False,
                )

                # Send notification email to the company
                admin_email = getattr(settings, "ADMIN_EMAIL", "").strip()

                if admin_email:
                    send_mail(
                        f"New Career Application — {application.full_name}",
                        text,
                        settings.DEFAULT_FROM_EMAIL,
                        [admin_email],
                        html_message=html,
                        fail_silently=False,
                    )
                else:
                    logger.warning(
                        "ADMIN_EMAIL is not configured; career application %s was not emailed to admin.",
                        application.id,
                    )
            except Exception:
                logger.exception(
                    "Failed to send career application confirmation email for application %s",
                    application.id,
                )

            messages.success(request, "✅ Thank you — your application has been received.")
            return redirect("/careers/#applied")
        else:
            # surface validation errors to the user via messages (template already shows messages)
            try:
                err_items = []
                for k, v in form.errors.items():
                    err_items.append(f"{k}: {', '.join(v)}")
                messages.error(request, "There were errors with your submission: " + "; ".join(err_items))
            except Exception:
                messages.error(request, "There were errors with your submission. Please check the form fields.")
            # fall through to re-render form with posted data (form contains errors)
    else:
        form = CareerApplicationForm()

    return render(
        request,
        "pages/careers.html",
        {
            "form": form,
            "faq_section": _get_faq_section("careers"),
            "why_choose_section": _get_page_why_choose("careers"),
        },
    )

def terms(request):
    return render(
        request,
        "pages/terms.html",
        {
            "faq_section": _get_faq_section("terms"),
            "why_choose_section": _get_page_why_choose("terms"),
        },
    )

def privacy(request):
    return render(
        request,
        "pages/privacy.html",
        {
            "faq_section": _get_faq_section("privacy"),
            "why_choose_section": _get_page_why_choose("privacy"),
        },
    )

def legal(request):
    return render(request, "pages/legal.html")


def booking_terms(request):
    return render(
        request,
        "pages/booking_terms.html",
        {
            "faq_section": _get_faq_section("booking_terms"),
            "why_choose_section": _get_page_why_choose("booking-terms"),
        },
    )


def send_booking_request_email(request, booking):
    """
    Send the customer a professional confirmation that their
    booking request has been received.
    """
    customer = booking.customer

    if not customer.email:
        logger.warning(
            "Booking %s has no customer email address.",
            booking.id,
        )
        return False

    portal_url = request.build_absolute_uri("/portal/")

    context = {
        "customer": customer,
        "booking": booking,
        "portal_url": portal_url,
    }

    subject = (
        f"Booking request received — "
        f"YD-B-{booking.id:05d}"
    )

    text_body = render_to_string(
        "emails/bookings/confirmation.txt",
        context,
    )

    html_body = render_to_string(
        "emails/bookings/confirmation.html",
        context,
    )

    email = EmailMultiAlternatives(
        subject=subject,
        body=text_body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[customer.email],
    )

    email.attach_alternative(
        html_body,
        "text/html",
    )

    email.send(fail_silently=False)

    logger.info(
        "Booking request email sent for booking %s to %s.",
        booking.id,
        customer.email,
    )

    return True



def booking(request):
    page_description = (
        "Request residential or commercial cleaning in Adelaide. Choose a "
        "service and preferred date, then our team will follow up to confirm "
        "availability."
    )
    if request.method == "POST":
        workflow_key = _booking_idempotency_key(
            request.POST.get("workflow_key")
        )
        if workflow_key and Booking.objects.filter(
            idempotency_key=workflow_key
        ).exists():
            messages.success(
                request,
                "Your booking request has already been submitted successfully.",
                extra_tags="analytics-booking-success",
            )
            return redirect("home")
        form = PublicBookingForm(
            request.POST,
            idempotency_key=workflow_key,
        )

        if form.is_valid():
            if not workflow_key:
                form.add_error(None, "This booking form expired. Reload the page and try again.")
            else:
                try:
                    with transaction.atomic():
                        customer, _ = resolve_customer(
                            email=form.cleaned_data["email"],
                            name=form.cleaned_data["name"],
                            phone=form.cleaned_data["phone"],
                            address=form.cleaned_data["address"],
                            suburb_postcode=form.cleaned_data.get(
                                "suburb_postcode", ""
                            ),
                            create=True,
                        )
                        booking, created = create_booking(
                            customer=customer,
                            service_type=form.cleaned_data["service_type"],
                            booking_date=form.cleaned_data["booking_date"],
                            booking_time=form.cleaned_data["booking_time"],
                            address=form.cleaned_data["address"],
                            suburb_postcode=form.cleaned_data.get(
                                "suburb_postcode", ""
                            ),
                            notes=form.cleaned_data.get("notes", ""),
                            workflow_key=workflow_key,
                        )
                except Exception:
                    logger.exception("Public booking submission failed.")
                    form.add_error(
                        None,
                        "We couldn't complete your booking request. Please try again or contact us.",
                    )
                    return render(
                        request,
                        "bookings/public_booking.html",
                        {
                            "form": form,
                            "page_description": page_description,
                        },
                        status=500,
                    )

                if created:
                    try:
                        send_booking_request_email(request, booking)
                    except Exception:
                        logger.exception(
                            "Failed to send booking request email for booking %s.",
                            booking.id,
                        )

                    try:
                        from google_reviews.calendar_utils import create_or_update_booking_event

                        create_or_update_booking_event(booking)

                    except Exception:
                        logger.exception(
                            "Google Calendar sync failed for public booking %s.",
                            booking.id,
                        )
                        messages.warning(
                            request,
                            "Booking submitted, but the calendar could not be updated automatically.",
                        )

                messages.success(
                    request,
                    "Your booking request has been submitted successfully.",
                    extra_tags="analytics-booking-success",
                )

                return redirect("home")

    else:
        form = PublicBookingForm(
            initial={"workflow_key": _new_booking_workflow_key()}
        )

    return render(
        request,
        "bookings/public_booking.html",
        {
            "form": form,
            "page_description": page_description,
        }
    )

def cleaning_services_video(request):
    return render(
        request,
        "videos/cleaning_services_adelaide.html"
    )


def _video_thumbnail_url(video_url, uploaded_thumbnail=None):
    """Return an uploaded thumbnail or a stable first-frame Cloudinary image."""
    if uploaded_thumbnail:
        if uploaded_thumbnail.startswith(("https://", "http://")):
            return uploaded_thumbnail
        return f"{settings.SITE_URL.rstrip('/')}{uploaded_thumbnail}"

    parsed_url = urlsplit(str(video_url))
    marker = "/video/upload/"
    if marker in parsed_url.path and parsed_url.hostname:
        prefix, resource_path = parsed_url.path.split(marker, 1)
        resource_path = resource_path.rsplit(".", 1)[0] + ".jpg"
        thumbnail_path = f"{prefix}{marker}so_0/{resource_path}"
        return urlunsplit(
            (parsed_url.scheme, parsed_url.netloc, thumbnail_path, "", "")
        )

    return f"{settings.SITE_URL.rstrip('/')}/static/images/hero-cleaning-poster.webp"


def _video_watch_context(request, *, title, description, video_url,
                         thumbnail_url, upload_date):
    canonical = f"{settings.SITE_URL.rstrip('/')}{request.path}"
    schema = {
        "@context": "https://schema.org",
        "@type": "VideoObject",
        "@id": f"{canonical}#video",
        "name": title,
        "description": description,
        "thumbnailUrl": [thumbnail_url],
        "uploadDate": upload_date,
        "contentUrl": video_url,
        "embedUrl": canonical,
        "publisher": {
            "@type": "Organization",
            "@id": f"{settings.SITE_URL.rstrip('/')}/#organization",
            "name": "YD Commercial Cleaning Services",
            "url": f"{settings.SITE_URL.rstrip('/')}/",
            "logo": {
                "@type": "ImageObject",
                "url": f"{settings.SITE_URL.rstrip('/')}/static/images/company/logoo.webp",
            },
        },
    }
    # Escape characters that could terminate the JSON-LD script element.
    schema_json = json.dumps(schema).replace("<", "\\u003c")
    return {
        "video_title": title,
        "video_description": description,
        "video_file_url": video_url,
        "video_mime_type": guess_type(urlsplit(video_url).path)[0] or "video/mp4",
        "video_thumbnail_url": thumbnail_url,
        "video_schema": schema_json,
    }


def customer_testimonial_video(request):
    """Dedicated watch page for the customer testimonial used on the homepage."""
    video_url = (
        "https://res.cloudinary.com/yd-commercial-cleaning/video/upload/"
        "v1787021334/testimonial-videos/fujal5mx7vdtoew5jgr2.mp4"
    )
    title = "Customer Testimonial | YD Commercial Cleaning Services"
    description = (
        "Watch a customer testimonial about YD Commercial Cleaning Services "
        "and our cleaning services in Adelaide."
    )
    context = _video_watch_context(
        request,
        title=title,
        description=description,
        video_url=video_url,
        thumbnail_url=_video_thumbnail_url(video_url),
        upload_date="2026-08-17T00:00:00+09:30",
    )
    return render(request, "videos/watch_page.html", context)


def testimonial_video_watch_page(request, video_id):
    video = get_object_or_404(TestimonialVideo, pk=video_id, active=True)
    video_url = video.video.url
    thumbnail_url = _video_thumbnail_url(
        video_url,
        video.thumbnail.url if video.thumbnail else None,
    )
    description = video.description.strip() or (
        f"Watch {video.title}, a customer video from YD Commercial Cleaning "
        "Services in Adelaide."
    )
    context = _video_watch_context(
        request,
        title=video.title,
        description=description,
        video_url=video_url,
        thumbnail_url=thumbnail_url,
        upload_date=video.created_at.isoformat(),
    )
    return render(request, "videos/watch_page.html", context)


@require_POST
def marketing_signup(request):
    form = MarketingSignupForm(request.POST)

    if not form.is_valid():
        messages.error(
            request,
            "Please enter a valid email address and confirm that you agree to receive promotional emails.",
        )
        return redirect("/#newsletter-signup")

    email = form.cleaned_data["email"]

    subscriber, created = MarketingSubscriber.objects.get_or_create(
        email=email,
        defaults={
            "consent_given": True,
            "consented_at": timezone.now(),
            "source": "homepage_clean20",
            "is_active": True,
        },
    )

    if not created:
        subscriber.consent_given = True
        subscriber.consented_at = timezone.now()
        subscriber.is_active = True
        subscriber.save(
            update_fields=[
                "consent_given",
                "consented_at",
                "is_active",
                "updated_at",
            ]
        )

    customer_subject = "Welcome to YD Commercial Cleaning Services"

    customer_message = f"""Hello,

Thank you for subscribing to the YD Commercial Cleaning Services mailing list.

You are now subscribed to receive our latest cleaning offers, helpful tips, updates and promotions.

As a new subscriber, you are also eligible for our 10% off your first cleaning promotion.

Thank you,
YD Commercial Cleaning Services
"""

    company_subject = "New Newsletter Subscriber"

    company_message = f"""A new newsletter subscriber has joined through the YD Commercial Cleaning website.

Email: {email}
Source: Homepage CLEAN10 Newsletter
Status: Active
"""

    email_error = False

    try:
        send_mail(
            customer_subject,
            customer_message,
            settings.DEFAULT_FROM_EMAIL,
            [email],
            fail_silently=False,
        )
    except Exception:
        email_error = True
        logging.exception(
            "Homepage newsletter customer email failed for %s",
            email,
        )

    admin_email = getattr(settings, "ADMIN_EMAIL", "").strip()

    if admin_email:
        try:
            send_mail(
                company_subject,
                company_message,
                settings.DEFAULT_FROM_EMAIL,
                [admin_email],
                fail_silently=False,
            )
        except Exception:
            email_error = True
            logging.exception(
                "Homepage newsletter company notification failed for %s",
                email,
            )

    if email_error:
        messages.warning(
            request,
            "You are subscribed successfully, but one or more email notifications could not be sent.",
        )
    else:
        messages.success(
            request,
            "Thanks! You’re now subscribed to YD Commercial Cleaning Services. Your confirmation email has been sent.",
        )

    return redirect("/#newsletter-signup")
