import csv
import hashlib
import json
import re
import uuid
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from django.contrib.admin.views.decorators import staff_member_required
from django.conf import settings
from django.db import transaction
from django.db.models import Count, F, Max, Q, Sum
from django.db.models.functions import TruncDate
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .acquisition import build_acquisition_reports
from .local_seo import build_local_seo_report
from .google_marketing import (
    fetch_google_ads_report,
    fetch_search_console_report,
)
from .intelligence import generate_insights
from .models import (
    ActivityEvent,
    SearchEvent,
    Visitor,
    VisitorSession,
    WebsiteIntelligenceReport,
)
from services.models import Service

ADELAIDE_TZ = ZoneInfo("Australia/Adelaide")
INTERNAL_PATH_PREFIXES = ("/analytics", "/admin", "/dashboard")
SAFE_METADATA_KEYS = {
    "title",
    "form_type",
    "form_id",
    "action",
    "href",
    "depth",
    "query",
}
SENSITIVE_METADATA_KEY = re.compile(
    r"password|passwd|secret|token|payment|card|cvv|cvc|"
    r"account|bank|email|phone|address|customer|name|message",
    re.IGNORECASE,
)
SENSITIVE_SEARCH_QUERY = re.compile(
    r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b"
)


# ==========================================================
# VISITOR / SESSION HELPERS
# ==========================================================

def get_or_create_visitor(request, data=None):
    """
    Get the anonymous visitor from the cookie.

    The cookie stores Visitor.visitor_id, which is a UUID.
    """

    data = data or {}
    visitor_cookie = request.COOKIES.get("yd_visitor_id")

    try:
        visitor_uuid = uuid.UUID(visitor_cookie) if visitor_cookie else None
    except (ValueError, AttributeError, TypeError):
        visitor_uuid = None

    visitor = None

    if visitor_uuid is None:
        try:
            visitor_uuid = uuid.UUID(str(data.get("visitor_id") or ""))
        except (ValueError, AttributeError, TypeError):
            visitor_uuid = None

    if visitor_uuid:
        visitor, _ = Visitor.objects.get_or_create(
            visitor_id=visitor_uuid,
            defaults={
                "device_type": get_device_type(request),
                "browser": get_browser(request),
                "operating_system": get_operating_system(request),
            },
        )

    if visitor is None:
        visitor = Visitor.objects.create(
            device_type=get_device_type(request),
            browser=get_browser(request),
            operating_system=get_operating_system(request),
        )
    else:
        # --------------------------------------------------
        # Populate missing technology information for
        # existing visitors when they return to the site.
        # --------------------------------------------------

        changed_fields = []

        if not visitor.device_type:
            visitor.device_type = get_device_type(request)
            changed_fields.append("device_type")

        if not visitor.browser:
            visitor.browser = get_browser(request)
            changed_fields.append("browser")

        if not visitor.operating_system:
            visitor.operating_system = get_operating_system(request)
            changed_fields.append("operating_system")

        if changed_fields:
            visitor.save(update_fields=changed_fields)

    return visitor


def sanitize_page_url(value):
    """Keep the request path while dropping query and fragment data."""
    try:
        parsed = urlsplit(str(value or "").strip())
    except ValueError:
        return ""

    if parsed.scheme and parsed.scheme.lower() not in {"http", "https"}:
        return ""

    path = (parsed.path or "/").replace("\\", "/")
    if not path.startswith("/"):
        path = "/" + path
    return path[:1000]


def sanitize_metadata(value):
    """Persist only known, non-sensitive analytics metadata."""
    if not isinstance(value, dict):
        return {}

    safe = {}
    for key, item in value.items():
        key = str(key).strip().lower()
        if key not in SAFE_METADATA_KEYS or SENSITIVE_METADATA_KEY.search(key):
            continue

        if key == "depth":
            try:
                depth = int(item)
            except (TypeError, ValueError):
                continue
            if 0 <= depth <= 100:
                safe[key] = depth
            continue

        if not isinstance(item, (str, int, float, bool)):
            continue

        text = str(item).strip()
        if is_sensitive_search_query(text):
            continue
        if key in {"href", "action"}:
            text = sanitize_page_url(text)
        safe[key] = text[:300]

    return safe


def get_idempotency_digest(value):
    """Accept generated event IDs and opaque conversion workflow keys only."""
    value = str(value or "").strip()
    if not value:
        return None
    if len(value) > 1000 or not (
        re.fullmatch(r"[0-9a-fA-F-]{36}", value)
        or value.startswith(("quote:", "booking:"))
    ):
        return False
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def is_internal_page(page_url):
    try:
        path = urlsplit(page_url or "").path.lower().rstrip("/") or "/"
    except ValueError:
        return True

    return any(
        path == prefix or path.startswith(prefix + "/")
        for prefix in INTERNAL_PATH_PREFIXES
    )


def should_ignore_tracking_request(request, page_url):
    user = getattr(request, "user", None)
    if user and user.is_authenticated and (user.is_staff or user.is_superuser):
        return True
    return is_internal_page(page_url)


def clean_referrer(value, request):
    """Keep an external origin only; discard same-site URLs and query data."""
    try:
        parsed = urlsplit(str(value or "").strip())
        host = (parsed.hostname or "").lower().rstrip(".")
        if parsed.scheme.lower() not in {"http", "https"} or not host:
            return ""
        port = parsed.port
    except (TypeError, ValueError):
        return ""

    own_hosts = set()
    for candidate in (
        urlsplit(getattr(settings, "SITE_URL", "")).hostname,
        urlsplit("//" + request.get_host()).hostname,
    ):
        if candidate:
            normalized = candidate.lower().rstrip(".").removeprefix("www.")
            own_hosts.add(normalized)

    def is_own_host(candidate):
        normalized = candidate.removeprefix("www.")
        return any(
            normalized == own or normalized.endswith("." + own)
            for own in own_hosts
        )

    if is_own_host(host):
        return ""

    netloc = f"[{host}]" if ":" in host else host
    if port:
        netloc = f"{netloc}:{port}"
    return urlunsplit((parsed.scheme.lower(), netloc, "/", "", ""))[:1000]


def classify_traffic(request):
    user_agent = request.META.get("HTTP_USER_AGENT", "").lower()
    if any(token in user_agent for token in (
        "headless", "selenium", "webdriver", "phantomjs", "playwright",
        "puppeteer",
    )):
        return "suspicious"
    if any(token in user_agent for token in (
        "bot", "crawler", "spider", "slurp", "preview",
    )):
        return "automated"
    return "human"


def is_sensitive_search_query(value):
    value = str(value or "").strip()
    if SENSITIVE_SEARCH_QUERY.search(value):
        return True

    digits = re.sub(r"\D", "", value)
    return len(digits) >= 13 or (
        len(digits) >= 8
        and len(digits) / max(len(value), 1) >= 0.4
    )


def get_session_timeout_minutes():
    timeout_minutes = int(
        getattr(settings, "ANALYTICS_SESSION_TIMEOUT_MINUTES", 30)
    )
    if timeout_minutes < 1:
        raise ValueError("ANALYTICS_SESSION_TIMEOUT_MINUTES must be at least 1.")
    return timeout_minutes


def get_or_create_session(request, visitor, data=None):
    """
    Reuse sessions within the configured inactivity window.

    Locking the visitor row serializes session creation on databases that
    support row locks. The frontend queue also orders requests in one tab.
    """

    data = data or {}
    now = timezone.now()
    timeout_minutes = get_session_timeout_minutes()
    expired_before = now - timedelta(minutes=timeout_minutes)
    session_cookie = request.COOKIES.get("yd_session_id")

    try:
        session_uuid = uuid.UUID(session_cookie) if session_cookie else None
    except (ValueError, AttributeError, TypeError):
        session_uuid = None

    page_url = sanitize_page_url(data.get("page_url"))
    referrer = clean_referrer(data.get("referrer"), request)
    traffic_quality = classify_traffic(request)

    with transaction.atomic():
        locked_visitor = Visitor.objects.select_for_update().get(pk=visitor.pk)
        session = None

        if session_uuid:
            session = VisitorSession.objects.select_for_update().filter(
                session_id=session_uuid,
                visitor=locked_visitor,
            ).first()

        if session and (
            not session.is_active or session.last_activity <= expired_before
        ):
            if session.is_active:
                session.is_active = False
                session.save(update_fields=["is_active"])
            session = None

        if session is None:
            VisitorSession.objects.filter(
                visitor=locked_visitor,
                is_active=True,
                last_activity__lte=expired_before,
            ).update(is_active=False)

            # Reuse a session created by a concurrent request when the
            # incoming cookie is missing or still references an expired one.
            session = VisitorSession.objects.select_for_update().filter(
                visitor=locked_visitor,
                is_active=True,
                last_activity__gt=expired_before,
            ).order_by("-last_activity").first()

        if session is None:
            landing_page = page_url[:500]
            session = VisitorSession.objects.create(
                visitor=locked_visitor,
                landing_page=landing_page,
                exit_page=page_url[:500],
                referrer=referrer,
                utm_source=str(data.get("utm_source", "")).strip()[:255],
                utm_medium=str(data.get("utm_medium", "")).strip()[:255],
                utm_campaign=str(data.get("utm_campaign", "")).strip()[:255],
                traffic_quality=traffic_quality,
            )
            Visitor.objects.filter(pk=locked_visitor.pk).update(
                total_sessions=F("total_sessions") + 1,
                is_returning=locked_visitor.is_returning
                or locked_visitor.total_sessions > 0,
                last_seen=now,
            )
        else:
            session.last_activity = now
            session.exit_page = page_url[:500]
            session.save(update_fields=["last_activity", "exit_page"])
            VisitorSession.objects.filter(
                visitor=locked_visitor,
                is_active=True,
            ).exclude(pk=session.pk).update(is_active=False)
            Visitor.objects.filter(pk=locked_visitor.pk).update(last_seen=now)

    return session


# ==========================================================
# DEVICE / BROWSER DETECTION
# ==========================================================

def get_device_type(request):
    user_agent = request.META.get(
        "HTTP_USER_AGENT",
        "",
    ).lower()

    if "tablet" in user_agent or "ipad" in user_agent:
        return "Tablet"

    if "mobile" in user_agent or "iphone" in user_agent:
        return "Mobile"

    return "Desktop"


def get_browser(request):
    user_agent = request.META.get(
        "HTTP_USER_AGENT",
        "",
    ).lower()

    if "edg/" in user_agent:
        return "Edge"

    if "firefox" in user_agent:
        return "Firefox"

    if "chrome" in user_agent:
        return "Chrome"

    if "safari" in user_agent:
        return "Safari"

    return "Other"


def get_operating_system(request):
    user_agent = request.META.get(
        "HTTP_USER_AGENT",
        "",
    ).lower()

    if "iphone" in user_agent or "ipad" in user_agent:
        return "iOS"

    if "android" in user_agent:
        return "Android"

    if "windows" in user_agent:
        return "Windows"

    if "mac os" in user_agent or "macintosh" in user_agent:
        return "macOS"

    if "linux" in user_agent:
        return "Linux"

    return "Other"


# ==========================================================
# REQUEST DATA HELPER
# ==========================================================

def get_json_data(request):
    """
    Safely read JSON request data.
    """

    try:
        data = json.loads(request.body or "{}")
    except (json.JSONDecodeError, TypeError, ValueError):
        return None

    if not isinstance(data, dict):
        return None

    return data


# ==========================================================
# TRACK EVENT
# ==========================================================

@csrf_exempt
@require_POST
def track_event(request):
    """
    Receive analytics events from the website.

    Internal analytics and Django admin pages are never tracked.
    """

    data = get_json_data(request)

    if data is None:
        return JsonResponse(
            {
                "success": False,
                "error": "Invalid JSON.",
            },
            status=400,
        )

    page_url = sanitize_page_url(data.get("page_url") or request.path)
    if should_ignore_tracking_request(request, page_url):
        return JsonResponse(
            {
                "success": True,
                "ignored": True,
            }
        )

    event_type = str(
        data.get(
            "event_type",
            "PAGE_VIEW",
        )
    ).strip()

    element = str(data.get("element", "")).strip()
    if is_sensitive_search_query(element):
        element = ""
    metadata = sanitize_metadata(data.get("metadata", {}))
    idempotency_key = get_idempotency_digest(
        data.get("idempotency_key")
    )
    if idempotency_key is False:
        return JsonResponse(
            {
                "success": False,
                "error": "Invalid event identifier.",
            },
            status=400,
        )

    # ------------------------------------------------------
    # Validate event type
    # ------------------------------------------------------

    allowed_events = {
        choice[0]
        for choice in ActivityEvent.EVENT_TYPES
    }

    if event_type not in allowed_events:
        return JsonResponse(
            {
                "success": False,
                "error": "Invalid event type.",
            },
            status=400,
        )

    with transaction.atomic():
        if idempotency_key:
            existing_event = (
                ActivityEvent.objects
                .select_related("visitor", "session")
                .filter(idempotency_key=idempotency_key)
                .first()
            )
            if existing_event:
                return tracking_response(
                    existing_event.visitor,
                    existing_event.session,
                    duplicate=True,
                )

        visitor = get_or_create_visitor(request, data)
        session = get_or_create_session(request, visitor, {
            **data,
            "page_url": page_url,
        })

        event_defaults = {
            "visitor": visitor,
            "session": session,
            "event_type": event_type,
            "page_url": page_url,
            "element": element[:255],
            "metadata": metadata,
        }
        if idempotency_key:
            event, created = ActivityEvent.objects.get_or_create(
                idempotency_key=idempotency_key,
                defaults=event_defaults,
            )
        else:
            event = ActivityEvent.objects.create(**event_defaults)
            created = True

        if created and event_type == "PAGE_VIEW":
            Visitor.objects.filter(pk=visitor.pk).update(
                total_page_views=F("total_page_views") + 1,
                last_seen=timezone.now(),
            )

    return tracking_response(
        event.visitor,
        event.session,
        duplicate=not created,
    )


def tracking_response(visitor, session, duplicate=False):
    response = JsonResponse(
        {
            "success": True,
            "visitor_id": str(visitor.visitor_id),
            "session_id": str(session.session_id),
            "duplicate": duplicate,
        }
    )
    timeout_minutes = get_session_timeout_minutes()
    response.set_cookie(
        "yd_visitor_id",
        str(visitor.visitor_id),
        max_age=60 * 60 * 24 * 365,
        httponly=True,
        secure=settings.SESSION_COOKIE_SECURE,
        samesite="Lax",
    )
    response.set_cookie(
        "yd_session_id",
        str(session.session_id),
        max_age=60 * timeout_minutes,
        httponly=True,
        secure=settings.SESSION_COOKIE_SECURE,
        samesite="Lax",
    )
    return response


# ==========================================================
# SEARCH TRACKING
# ==========================================================

@csrf_exempt
@require_POST
def track_search(request):
    """
    Record a website search.
    """

    data = get_json_data(request)

    if data is None:
        return JsonResponse(
            {
                "success": False,
                "error": "Invalid JSON.",
            },
            status=400,
        )

    page_url = sanitize_page_url(data.get("page_url"))
    if should_ignore_tracking_request(request, page_url):
        return JsonResponse(
            {
                "success": True,
                "ignored": True,
            }
        )

    query = str(
        data.get(
            "query",
            "",
        )
    ).strip()

    if not query:
        return JsonResponse(
            {
                "success": False,
                "error": "Search query is required.",
            },
            status=400,
        )
    if is_sensitive_search_query(query):
        return JsonResponse({"success": True, "ignored": True})

    visitor = get_or_create_visitor(request, data)

    session = get_or_create_session(
        request,
        visitor,
        {**data, "page_url": page_url},
    )

    # ------------------------------------------------------
    # Save SearchEvent
    # ------------------------------------------------------

    SearchEvent.objects.create(
        visitor=visitor,
        session=session,
        query=query[:500],
        page_url=page_url[:1000],
    )

    # ------------------------------------------------------
    # Also save SEARCH ActivityEvent
    # ------------------------------------------------------

    ActivityEvent.objects.create(
        visitor=visitor,
        session=session,
        event_type="SEARCH",
        page_url=page_url[:1000],
        element="website_search",
        metadata={
            "query": query[:500],
        },
    )

    # ------------------------------------------------------
    # Response
    # ------------------------------------------------------

    response = JsonResponse(
        {
            "success": True,
            "visitor_id": str(visitor.visitor_id),
            "session_id": str(session.session_id),
        }
    )

    timeout_minutes = get_session_timeout_minutes()
    response.set_cookie(
        "yd_visitor_id",
        str(visitor.visitor_id),
        max_age=60 * 60 * 24 * 365,
        httponly=True,
        secure=settings.SESSION_COOKIE_SECURE,
        samesite="Lax",
    )
    response.set_cookie(
        "yd_session_id",
        str(session.session_id),
        max_age=60 * timeout_minutes,
        httponly=True,
        secure=settings.SESSION_COOKIE_SECURE,
        samesite="Lax",
    )

    return response


# ==========================================================
# ANALYTICS DASHBOARD
# ==========================================================

def percentage_change(current, previous):
    """Return no percentage when a zero baseline makes comparison undefined."""
    if not previous:
        return 0 if not current else None
    return round((current - previous) / previous * 100, 1)


def get_reporting_period(request, report_now):
    """Resolve dashboard date filters as Adelaide-local half-open intervals."""
    today = report_now.date()
    period = request.GET.get("period", "today").lower()
    choices = {
        "today",
        "yesterday",
        "7days",
        "30days",
        "90days",
        "this_month",
        "previous_month",
        "custom",
    }

    def at_midnight(value):
        return datetime.combine(value, datetime.min.time(), tzinfo=ADELAIDE_TZ)

    if period not in choices:
        period = "today"

    selected_end_date = today
    if period == "yesterday":
        start_date = today - timedelta(days=1)
        selected_end_date = start_date
        period_start = at_midnight(start_date)
        period_end = at_midnight(today)
        label = "Yesterday"
    elif period in {"7days", "30days", "90days"}:
        days = {"7days": 7, "30days": 30, "90days": 90}[period]
        start_date = today - timedelta(days=days - 1)
        period_start = at_midnight(start_date)
        period_end = report_now
        label = f"Last {days} Days"
    elif period == "this_month":
        start_date = today.replace(day=1)
        period_start = at_midnight(start_date)
        period_end = report_now
        label = "This Month"
    elif period == "previous_month":
        current_month_start = today.replace(day=1)
        start_date = (current_month_start - timedelta(days=1)).replace(day=1)
        selected_end_date = current_month_start - timedelta(days=1)
        period_start = at_midnight(start_date)
        period_end = at_midnight(current_month_start)
        label = "Previous Month"
    elif period == "custom":
        try:
            start_date = date.fromisoformat(request.GET["start_date"])
            end_date = date.fromisoformat(request.GET["end_date"])
            if start_date > end_date or end_date > today:
                raise ValueError("Invalid analytics date range.")
        except (KeyError, TypeError, ValueError):
            period = "today"
            start_date = today
            period_start = at_midnight(today)
            period_end = report_now
            label = "Today"
        else:
            selected_end_date = end_date
            period_start = at_midnight(start_date)
            period_end = min(at_midnight(end_date + timedelta(days=1)), report_now)
            label = f"{start_date:%d %b %Y} – {end_date:%d %b %Y}"
    else:
        period = "today"
        start_date = today
        period_start = at_midnight(today)
        period_end = report_now
        label = "Today"

    last_included_date = (period_end - timedelta(microseconds=1)).date()
    period_days = max(1, (last_included_date - period_start.date()).days + 1)
    previous_period_end = period_start
    previous_period_start = at_midnight(start_date - timedelta(days=period_days))
    return {
        "period": period,
        "period_start": period_start,
        "period_end": period_end,
        "period_days": period_days,
        "period_label": label,
        "previous_period_start": previous_period_start,
        "previous_period_end": previous_period_end,
        "start_date": start_date,
        "end_date": selected_end_date,
    }


def _local_seo_extra_services():
    return tuple(
        Service.objects.filter(is_active=True).values_list("slug", "name")
    )


def _public_analytics_events(start, end):
    return ActivityEvent.objects.filter(
        created_at__gte=start,
        created_at__lt=end,
        session__started_at__gte=start,
        session__started_at__lt=end,
        session__traffic_quality="human",
    ).exclude(
        page_url__icontains="/analytics/"
    ).exclude(
        page_url__icontains="/admin/"
    ).exclude(
        page_url__icontains="/dashboard/"
    )


def _local_seo_report_for_range(request, reporting_period):
    start = reporting_period["period_start"]
    end = reporting_period["period_end"]
    previous_start = reporting_period["previous_period_start"]
    previous_end = reporting_period["previous_period_end"]
    search_console = fetch_search_console_report(
        start.date(),
        (end - timedelta(microseconds=1)).date(),
    )
    return build_local_seo_report(
        _public_analytics_events(start, end),
        previous_events=_public_analytics_events(previous_start, previous_end),
        search_console_report=search_console,
        extra_services=_local_seo_extra_services(),
    )


def _csv_cell(value):
    text = "" if value is None else str(value)
    if text.startswith(("=", "+", "-", "@", "\t", "\r")):
        return f"'{text}"
    return text


@staff_member_required
@require_GET
def local_seo_export(request):
    report_type = request.GET.get("report", "suburbs")
    fields = {
        "suburbs": (
            "suburb",
            "page_views",
            "visitors",
            "sessions",
            "enquiries",
            "quote_starts",
            "quote_submissions",
            "booking_conversions",
            "conversion_rate",
            "high_traffic",
            "high_converting",
            "insufficient_data",
            "declining_pages",
        ),
        "services": (
            "service_type",
            "page_views",
            "visitors",
            "sessions",
            "enquiries",
            "quote_starts",
            "quote_submissions",
            "booking_conversions",
            "conversion_rate",
            "pages",
            "search_clicks",
            "search_impressions",
        ),
        "pages": (
            "path",
            "suburb",
            "service",
            "service_type",
            "page_views",
            "visitors",
            "sessions",
            "enquiries",
            "quote_starts",
            "quote_submissions",
            "booking_conversions",
            "conversion_rate",
            "page_view_change_percent",
            "search_clicks",
            "search_impressions",
            "search_ctr_percent",
            "search_average_position",
            "high_traffic_low_conversion",
            "declining",
            "insufficient_data",
        ),
    }
    if report_type not in fields:
        return JsonResponse(
            {"error": "Unsupported local SEO report type."},
            status=400,
        )

    report_now = timezone.localtime(timezone.now(), ADELAIDE_TZ)
    reporting_period = get_reporting_period(request, report_now)
    report = _local_seo_report_for_range(request, reporting_period)
    rows = report[report_type]
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="local-seo-{report_type}-'
        f'{reporting_period["period_start"].date()}-'
        f'{(reporting_period["period_end"] - timedelta(microseconds=1)).date()}.csv"'
    )
    writer = csv.writer(response)
    writer.writerow(fields[report_type])
    for row in rows:
        writer.writerow(_csv_cell(row.get(field)) for field in fields[report_type])
    return response


@staff_member_required
def analytics_dashboard(request):
    """
    Main YD Commercial Cleaning Services analytics dashboard.

    All reporting ranges use Adelaide-local calendar boundaries.
    """

    now = timezone.now()
    report_now = timezone.localtime(now, ADELAIDE_TZ)
    today = report_now.date()
    yesterday_start = datetime.combine(
        today - timedelta(days=1),
        datetime.min.time(),
        tzinfo=ADELAIDE_TZ,
    )
    today_start = datetime.combine(
        today,
        datetime.min.time(),
        tzinfo=ADELAIDE_TZ,
    )
    reporting_period = get_reporting_period(request, report_now)
    period = reporting_period["period"]
    period_start = reporting_period["period_start"]
    period_end = reporting_period["period_end"]
    period_label = reporting_period["period_label"]
    period_days = reporting_period["period_days"]
    period_start_date = reporting_period["start_date"]
    selected_end_date = reporting_period["end_date"]
    previous_period_start = reporting_period["previous_period_start"]
    previous_period_end = reporting_period["previous_period_end"]

    # ======================================================
    # BASE QUERYSETS
    # ======================================================

    period_events = ActivityEvent.objects.filter(
        created_at__gte=period_start,
        created_at__lt=period_end,
        session__started_at__gte=period_start,
        session__started_at__lt=period_end,
        session__traffic_quality="human",
    ).exclude(
        page_url__icontains="/analytics/"
    ).exclude(
        page_url__icontains="/admin/"
    ).exclude(
        page_url__icontains="/dashboard/"
    )

    period_page_views = period_events.filter(
        event_type="PAGE_VIEW",
    )

    period_sessions = VisitorSession.objects.filter(
        started_at__gte=period_start,
        started_at__lt=period_end,
        traffic_quality="human",
    )
    try:
        request_host = urlsplit("//" + request.get_host()).hostname or ""
    except ValueError:
        request_host = ""
    acquisition_sources, utm_campaigns = build_acquisition_reports(
        period_sessions,
        period_events,
        own_domains=(
            urlsplit(getattr(settings, "SITE_URL", "")).hostname or "",
            request_host,
        ),
    )
    period_visitor_ids = period_sessions.values("visitor_id").distinct()

    # ======================================================
    # VISITORS
    # ======================================================

    visitors_period = period_visitor_ids.count()
    previous_period_visitors = (
        VisitorSession.objects.filter(
            traffic_quality="human",
            started_at__gte=previous_period_start,
            started_at__lt=previous_period_end,
        )
        .values("visitor_id")
        .distinct()
        .count()
    )
    previous_human_visitor_ids = VisitorSession.objects.filter(
        traffic_quality="human",
        started_at__lt=period_start,
    ).values("visitor_id")
    returning_visitors = period_sessions.filter(
        visitor_id__in=previous_human_visitor_ids
    ).values("visitor_id").distinct().count()
    new_visitors = visitors_period - returning_visitors

    total_visitors = (
        VisitorSession.objects.filter(traffic_quality="human")
        .values("visitor_id")
        .distinct()
        .count()
    )

    # ======================================================
    # SESSIONS
    # ======================================================

    sessions_period = period_sessions.count()
    total_sessions = VisitorSession.objects.filter(
        traffic_quality="human"
    ).count()
    latest_public_activity_at = None
    if not sessions_period:
        latest_public_activity_at = (
            ActivityEvent.objects
            .filter(session__traffic_quality="human")
            .exclude(page_url__icontains="/analytics/")
            .exclude(page_url__icontains="/admin/")
            .exclude(page_url__icontains="/dashboard/")
            .aggregate(latest=Max("created_at"))["latest"]
        )

    active_session_ids = (
        ActivityEvent.objects
        .filter(
            created_at__gte=now - timedelta(minutes=5),
            session__traffic_quality="human",
        )
        .exclude(page_url__icontains="/analytics/")
        .exclude(page_url__icontains="/admin/")
        .exclude(page_url__icontains="/dashboard/")
        .values_list("session_id", flat=True)
        .distinct()
    )
    active_visitors = (
        VisitorSession.objects
        .filter(
            pk__in=active_session_ids,
            last_activity__gte=now - timedelta(minutes=5),
            is_active=True,
        )
        .values("visitor_id")
        .distinct()
        .count()
    )

    # ======================================================
    # PAGE VIEWS AND BOUNCES
    # ======================================================

    page_views_period = period_page_views.count()
    page_views_by_session = (
        period_page_views.values("session_id")
        .annotate(total=Count("id"))
    )
    sessions_with_page_views = page_views_by_session.count()
    bounce_sessions = page_views_by_session.filter(total=1).count()
    bounce_rate = (
        round(bounce_sessions / sessions_with_page_views * 100, 1)
        if sessions_with_page_views
        else None
    )
    total_page_views = ActivityEvent.objects.filter(
        event_type="PAGE_VIEW",
        session__traffic_quality="human",
    ).exclude(page_url__icontains="/analytics/").exclude(
        page_url__icontains="/admin/"
    ).exclude(
        page_url__icontains="/dashboard/"
    ).count()

    # Session duration is intentionally unavailable until the tracker emits
    # a reliable elapsed-time signal; event timestamps are not duration data.
    average_session_duration = None

    # ======================================================
    # BUSINESS LEADS AND VERIFIED REVENUE
    # ======================================================

    from bookings.models import Booking
    from invoices.models import Invoice
    from quotes.models import QuoteRequest

    website_quotes = QuoteRequest.objects.filter(
        lead_source="website",
        created_at__gte=period_start,
        created_at__lt=period_end,
    )
    website_booking_enquiries = Booking.objects.filter(
        idempotency_key__isnull=False,
        created_at__gte=period_start,
        created_at__lt=period_end,
    ).exclude(idempotency_key="")
    confirmed_website_bookings = website_booking_enquiries.filter(
        status__in=("confirmed", "assigned", "in_progress", "completed")
    )
    quote_enquiries = website_quotes.count()
    booking_enquiries = website_booking_enquiries.count()
    total_enquiries = quote_enquiries + booking_enquiries
    confirmed_bookings = confirmed_website_bookings.count()
    total_conversions = confirmed_bookings
    website_conversion_rate = (
        round(total_conversions / visitors_period * 100, 1)
        if visitors_period
        else 0
    )
    quoted_value = website_booking_enquiries.exclude(
        status="cancelled"
    ).aggregate(total=Sum("quoted_price"))["total"] or 0
    valued_booking_count = website_booking_enquiries.exclude(
        status="cancelled"
    ).filter(quoted_price__gt=0).count()
    average_lead_value = (
        quoted_value / valued_booking_count if valued_booking_count else None
    )
    confirmed_revenue = Invoice.objects.filter(
        booking__in=website_booking_enquiries,
        status="paid",
        paid_at__gte=period_start,
        paid_at__lt=period_end,
    ).aggregate(total=Sum("total_amount"))["total"] or 0

    # Acquisition sessions cannot be linked to these business records safely:
    # no analytics visitor/session foreign key or workflow key is persisted.
    revenue_by_channel = []

    # Funnel counts use unique sessions for tracked steps, and verified
    # website booking records for confirmed bookings.
    quote_booking_page_visits = period_page_views.filter(
        Q(page_url__iregex=r"quote") | Q(page_url__iregex=r"book")
    ).values("session_id").distinct().count()
    form_start_sessions = period_events.filter(
        event_type__in=("FORM_START", "QUOTE_START", "BOOKING_START")
    ).values("session_id").distinct().count()
    form_submission_sessions = period_events.filter(
        event_type__in=("QUOTE_SUBMIT", "BOOKING_COMPLETE")
    ).values("session_id").distinct().count()

    def stage_rate(current, previous):
        return round(current / previous * 100, 1) if previous else None

    funnel = [
        {"label": "Website visitors", "count": visitors_period, "rate": None},
        {
            "label": "Quote or booking page visits",
            "count": quote_booking_page_visits,
            "rate": stage_rate(quote_booking_page_visits, visitors_period),
        },
        {
            "label": "Form starts",
            "count": form_start_sessions,
            "rate": stage_rate(form_start_sessions, quote_booking_page_visits),
        },
        {
            "label": "Successful form submissions",
            "count": form_submission_sessions,
            "rate": stage_rate(form_submission_sessions, form_start_sessions),
        },
        {
            "label": "Confirmed website bookings",
            "count": confirmed_bookings,
            "rate": stage_rate(confirmed_bookings, form_submission_sessions),
        },
    ]

    # ======================================================
    # CONVERSION EVENTS
    # ======================================================

    phone_clicks = period_events.filter(event_type="PHONE_CLICK").count()
    email_clicks = period_events.filter(event_type="EMAIL_CLICK").count()
    quote_starts = period_events.filter(event_type="QUOTE_START").count()
    quote_submissions = period_events.filter(event_type="QUOTE_SUBMIT").count()
    booking_starts = period_events.filter(event_type="BOOKING_START").count()
    booking_completions = period_events.filter(event_type="BOOKING_COMPLETE").count()
    visitors_with_quote_submission = period_events.filter(
        event_type="QUOTE_SUBMIT"
    ).values("visitor_id").distinct().count()
    visitors_with_booking_completion = period_events.filter(
        event_type="BOOKING_COMPLETE"
    ).values("visitor_id").distinct().count()

    quote_conversion_rate = (
        round(quote_submissions / quote_starts * 100, 1) if quote_starts else 0
    )
    booking_conversion_rate = (
        round(booking_completions / booking_starts * 100, 1)
        if booking_starts
        else 0
    )
    quote_visitor_rate = (
        round(visitors_with_quote_submission / visitors_period * 100, 1)
        if visitors_period
        else 0
    )
    booking_visitor_rate = (
        round(visitors_with_booking_completion / visitors_period * 100, 1)
        if visitors_period
        else 0
    )

    # ======================================================
    # PREVIOUS-PERIOD COMPARISONS
    # ======================================================

    previous_sessions = VisitorSession.objects.filter(
        traffic_quality="human",
        started_at__gte=previous_period_start,
        started_at__lt=previous_period_end,
    )
    previous_metrics = {
        "visitors": previous_period_visitors,
        "sessions": previous_sessions.count(),
        "page_views": ActivityEvent.objects.filter(
            event_type="PAGE_VIEW",
            created_at__gte=previous_period_start,
            created_at__lt=previous_period_end,
            session__started_at__gte=previous_period_start,
            session__started_at__lt=previous_period_end,
            session__traffic_quality="human",
        ).exclude(page_url__icontains="/analytics/").exclude(
            page_url__icontains="/admin/"
        ).exclude(page_url__icontains="/dashboard/").count(),
    }
    previous_events = ActivityEvent.objects.filter(
        created_at__gte=previous_period_start,
        created_at__lt=previous_period_end,
        session__started_at__gte=previous_period_start,
        session__started_at__lt=previous_period_end,
        session__traffic_quality="human",
    ).exclude(page_url__icontains="/analytics/").exclude(
        page_url__icontains="/admin/"
    ).exclude(page_url__icontains="/dashboard/")
    previous_quotes = QuoteRequest.objects.filter(
        lead_source="website",
        created_at__gte=previous_period_start,
        created_at__lt=previous_period_end,
    )
    previous_bookings = Booking.objects.filter(
        idempotency_key__isnull=False,
        created_at__gte=previous_period_start,
        created_at__lt=previous_period_end,
    ).exclude(idempotency_key="")
    previous_confirmed_bookings = previous_bookings.filter(
        status__in=("confirmed", "assigned", "in_progress", "completed")
    )
    visitors_seen_before_previous_period = VisitorSession.objects.filter(
        traffic_quality="human",
        started_at__lt=previous_period_start,
    ).values("visitor_id")
    previous_returning_visitors = previous_sessions.filter(
        visitor_id__in=visitors_seen_before_previous_period
    ).values("visitor_id").distinct().count()
    previous_metrics.update({
        "enquiries": previous_quotes.count() + previous_bookings.count(),
        "conversions": previous_confirmed_bookings.count(),
        "returning_visitors": previous_returning_visitors,
        "quote_starts": previous_events.filter(
            event_type="QUOTE_START"
        ).count(),
        "quote_submissions": previous_events.filter(
            event_type="QUOTE_SUBMIT"
        ).count(),
        "phone_clicks": previous_events.filter(event_type="PHONE_CLICK").count(),
        "email_clicks": previous_events.filter(event_type="EMAIL_CLICK").count(),
        "revenue": Invoice.objects.filter(
            booking__in=previous_bookings,
            status="paid",
            paid_at__gte=previous_period_start,
            paid_at__lt=previous_period_end,
        ).aggregate(total=Sum("total_amount"))["total"] or 0,
    })
    comparison_values = {
        "visitors": visitors_period,
        "sessions": sessions_period,
        "page_views": page_views_period,
        "enquiries": total_enquiries,
        "conversions": total_conversions,
        "phone_clicks": phone_clicks,
        "email_clicks": email_clicks,
        "revenue": confirmed_revenue,
    }
    comparison_changes = {
        key: percentage_change(value, previous_metrics[key])
        for key, value in comparison_values.items()
    }

    # ======================================================
    # POPULAR PAGES
    # ======================================================

    # Exclude internal analytics/admin URLs even if older
    # records contain full URLs rather than only paths.

    popular_pages = (
        period_page_views
        .exclude(page_url="")
        .exclude(page_url__icontains="/analytics/")
        .exclude(page_url__icontains="/admin/").exclude(page_url__icontains="/dashboard/")
        .values("page_url")
        .annotate(total=Count("id"))
        .order_by("-total")[:10]
    )

    # ======================================================
    # POPULAR CLICKS
    # ======================================================

    popular_clicks = (
        period_events
        .filter(
            event_type__in=[
                "CLICK",
                "CTA_CLICK",
                "PHONE_CLICK",
                "EMAIL_CLICK",
                "QUOTE_START",
                "BOOKING_START",
            ]
        )
        .exclude(element="")
        .values(
            "event_type",
            "element",
        )
        .annotate(total=Count("id"))
        .order_by("-total")[:10]
    )

    # ======================================================
    # POPULAR SEARCHES
    # ======================================================

    # Primary source: SearchEvent.

    search_events = (
        SearchEvent.objects
        .filter(
            created_at__gte=period_start,
            created_at__lt=period_end,
            session__started_at__gte=period_start,
            session__started_at__lt=period_end,
            session__traffic_quality="human",
        )
        .exclude(query="")
        .exclude(page_url__icontains="/analytics/")
        .exclude(page_url__icontains="/admin/").exclude(page_url__icontains="/dashboard/")
        .values("query")
        .annotate(total=Count("id"))
        .order_by("-total")[:10]
    )

    popular_searches = list(search_events)

    # ------------------------------------------------------
    # Fallback:
    # If SearchEvent has no records, read SEARCH events from
    # ActivityEvent.metadata.
    # ------------------------------------------------------

    if not popular_searches:
        search_activity = (
            period_events
            .filter(
                event_type="SEARCH",
            )
            .exclude(
                page_url__icontains="/analytics/"
            )
            .exclude(
                page_url__icontains="/admin/"
            )
            .exclude(metadata={})
            .order_by("-created_at")
        )

        search_counts = {}

        for event in search_activity:
            metadata = event.metadata or {}

            query = str(
                metadata.get("query", "")
            ).strip()

            if not query:
                continue

            query = query[:500]

            search_counts[query] = (
                search_counts.get(query, 0) + 1
            )

        popular_searches = [
            {
                "query": query,
                "total": total,
            }
            for query, total in sorted(
                search_counts.items(),
                key=lambda item: item[1],
                reverse=True,
            )[:10]
        ]

    daily_page_views = {
        row["day"]: row["total"]
        for row in period_page_views.annotate(
            day=TruncDate("created_at", tzinfo=ADELAIDE_TZ)
        )
        .values("day")
        .annotate(total=Count("id"))
        .order_by("day")
    }
    trend_dates = [
        period_start_date + timedelta(days=day_offset)
        for day_offset in range(period_days)
    ]
    trend_max = max(
        (daily_page_views.get(day, 0) for day in trend_dates),
        default=0,
    )
    traffic_trend = [
        {
            "label": day.strftime("%d"),
            "date": day.strftime("%d %b"),
            "total": daily_page_views.get(day, 0),
            "height": (
                max(4, round(daily_page_views.get(day, 0) / trend_max * 100))
                if trend_max
                else 0
            ),
        }
        for day in trend_dates
    ]

    session_day_rows = period_sessions.annotate(
        day=TruncDate("started_at", tzinfo=ADELAIDE_TZ)
    ).values("day").annotate(
        sessions=Count("id"),
        visitors=Count("visitor_id", distinct=True),
    )
    session_days = {row["day"]: row for row in session_day_rows}

    def business_daily_counts(queryset, field_name):
        return {
            row["day"]: row["total"]
            for row in queryset.annotate(
                day=TruncDate(field_name, tzinfo=ADELAIDE_TZ)
            ).values("day").annotate(total=Count("pk"))
        }

    quote_days = business_daily_counts(website_quotes, "created_at")
    booking_enquiry_days = business_daily_counts(
        website_booking_enquiries, "created_at"
    )
    confirmed_booking_days = business_daily_counts(
        confirmed_website_bookings, "created_at"
    )
    paid_revenue_days = {
        row["day"]: row["total"]
        for row in Invoice.objects.filter(
            booking__in=website_booking_enquiries,
            status="paid",
            paid_at__gte=period_start,
            paid_at__lt=period_end,
        ).annotate(
            day=TruncDate("paid_at", tzinfo=ADELAIDE_TZ)
        ).values("day").annotate(total=Sum("total_amount"))
    }
    contact_day_rows = period_events.filter(
        event_type__in=("PHONE_CLICK", "EMAIL_CLICK")
    ).annotate(
        day=TruncDate("created_at", tzinfo=ADELAIDE_TZ)
    ).values("day", "event_type").annotate(total=Count("id"))
    contact_days = {}
    for row in contact_day_rows:
        contact_days.setdefault(row["day"], {})[row["event_type"]] = row["total"]

    visitors_sessions_trend = []
    enquiries_trend = []
    contact_trend = []
    conversions_trend = []
    revenue_trend = []
    for day in trend_dates:
        session_row = session_days.get(day, {})
        quote_count = quote_days.get(day, 0)
        booking_count = booking_enquiry_days.get(day, 0)
        confirmed_count = confirmed_booking_days.get(day, 0)
        contact_row = contact_days.get(day, {})
        revenue = paid_revenue_days.get(day, 0)
        visitors_sessions_trend.append({
            "date": day.strftime("%d %b"),
            "visitors": session_row.get("visitors", 0),
            "sessions": session_row.get("sessions", 0),
        })
        enquiries_trend.append({
            "date": day.strftime("%d %b"),
            "quote_enquiries": quote_count,
            "booking_enquiries": booking_count,
            "total": quote_count + booking_count,
        })
        contact_trend.append({
            "date": day.strftime("%d %b"),
            "phone_clicks": contact_row.get("PHONE_CLICK", 0),
            "email_clicks": contact_row.get("EMAIL_CLICK", 0),
        })
        conversions_trend.append({
            "date": day.strftime("%d %b"),
            "quote_enquiries": quote_count,
            "confirmed_bookings": confirmed_count,
        })
        revenue_trend.append({
            "date": day.strftime("%d %b"),
            "revenue": revenue,
        })

    def add_chart_heights(rows, fields):
        maximum = max(
            (row[field] for row in rows for field in fields),
            default=0,
        )
        for row in rows:
            for field in fields:
                row[f"{field}_height"] = (
                    max(3, round(row[field] / maximum * 100))
                    if maximum and row[field]
                    else 0
                )

    add_chart_heights(visitors_sessions_trend, ("visitors", "sessions"))
    add_chart_heights(enquiries_trend, ("quote_enquiries", "booking_enquiries"))
    add_chart_heights(contact_trend, ("phone_clicks", "email_clicks"))
    add_chart_heights(conversions_trend, ("quote_enquiries", "confirmed_bookings"))
    add_chart_heights(revenue_trend, ("revenue",))

    traffic_source_counts = {}
    for source, referrer in period_sessions.values_list("utm_source", "referrer"):
        source = (source or "").strip()
        try:
            referrer_host = urlsplit(referrer or "").hostname
        except ValueError:
            referrer_host = ""
        label = source or referrer_host or "Direct / unattributed"
        traffic_source_counts[label] = traffic_source_counts.get(label, 0) + 1
    traffic_sources = [
        {"source": source, "total": total}
        for source, total in sorted(
            traffic_source_counts.items(),
            key=lambda row: (-row[1], row[0].lower()),
        )[:6]
    ]

    # ======================================================
    # DEVICE BREAKDOWN
    # ======================================================

    period_visitor_ids = period_sessions.values_list(
        "visitor_id", flat=True
    ).distinct()

    device_breakdown_raw = (
        Visitor.objects
        .filter(
            pk__in=period_visitor_ids,
        )
        .exclude(device_type="")
        .values("device_type")
        .annotate(total=Count("id"))
        .order_by("-total")
    )

    device_total = sum(
        item["total"]
        for item in device_breakdown_raw
    )

    device_breakdown = []

    for item in device_breakdown_raw:
        percentage = (
            round(
                (item["total"] / device_total) * 100,
                1,
            )
            if device_total
            else 0
        )

        device_breakdown.append(
            {
                "device_type": item["device_type"],
                "total": item["total"],
                "percentage": percentage,
            }
        )

    # ======================================================
    # BROWSER BREAKDOWN
    # ======================================================

    browser_breakdown_raw = (
        Visitor.objects
        .filter(
            pk__in=period_visitor_ids,
        )
        .exclude(browser="")
        .values("browser")
        .annotate(total=Count("id"))
        .order_by("-total")
    )

    browser_total = sum(
        item["total"]
        for item in browser_breakdown_raw
    )

    browser_breakdown = []

    for item in browser_breakdown_raw:
        percentage = (
            round(
                (item["total"] / browser_total) * 100,
                1,
            )
            if browser_total
            else 0
        )

        browser_breakdown.append(
            {
                "browser": item["browser"],
                "total": item["total"],
                "percentage": percentage,
            }
        )

    # ======================================================
    # OPERATING SYSTEM BREAKDOWN
    # ======================================================

    operating_system_breakdown_raw = (
        Visitor.objects
        .filter(
            pk__in=period_visitor_ids,
        )
        .exclude(operating_system="")
        .values("operating_system")
        .annotate(total=Count("id"))
        .order_by("-total")
    )

    operating_system_total = sum(
        item["total"]
        for item in operating_system_breakdown_raw
    )

    operating_system_breakdown = []

    for item in operating_system_breakdown_raw:
        percentage = (
            round(
                (item["total"] / operating_system_total) * 100,
                1,
            )
            if operating_system_total
            else 0
        )

        operating_system_breakdown.append(
            {
                "operating_system": item["operating_system"],
                "total": item["total"],
                "percentage": percentage,
            }
        )

    # ======================================================
    # RECENT ACTIVITY
    # ======================================================

    recent_activity = (
        ActivityEvent.objects
        .select_related(
            "visitor",
            "session",
        )
        .filter(
            created_at__gte=period_start,
            created_at__lt=period_end,
            session__started_at__gte=period_start,
            session__started_at__lt=period_end,
            session__traffic_quality="human",
        )
        .exclude(
            page_url__icontains="/analytics/"
        )
        .exclude(
            page_url__icontains="/admin/"
        )
        .exclude(
            page_url__icontains="/dashboard/"
        )
        .order_by("-created_at")[:12]
    )

    # ======================================================
    # YESTERDAY
    # ======================================================

    visitors_yesterday = (
        ActivityEvent.objects
        .filter(
            created_at__gte=yesterday_start,
            created_at__lt=today_start,
            session__traffic_quality="human",
        )
        .exclude(page_url__icontains="/analytics/")
        .exclude(page_url__icontains="/admin/").exclude(page_url__icontains="/dashboard/")
        .values("visitor_id")
        .distinct()
        .count()
    )

    sessions_yesterday = VisitorSession.objects.filter(
        started_at__gte=yesterday_start,
        started_at__lt=today_start,
        traffic_quality="human",
    ).count()

    page_views_yesterday = ActivityEvent.objects.filter(
        event_type="PAGE_VIEW",
        created_at__gte=yesterday_start,
        created_at__lt=today_start,
        session__traffic_quality="human",
    ).exclude(page_url__icontains="/analytics/").exclude(
        page_url__icontains="/admin/"
    ).count()

    # ======================================================
    # VISITOR CHANGE
    # ======================================================

    visitors_change = comparison_changes["visitors"]

    # ======================================================
    # PAGES PER SESSION
    # ======================================================

    if sessions_period:
        pages_per_session = round(
            page_views_period / sessions_period,
            1,
        )
    else:
        pages_per_session = 0

    # ======================================================
    # TODAY VALUES
    # ======================================================

    today_visitors = (
        ActivityEvent.objects
        .filter(
            created_at__gte=today_start,
            created_at__lt=now,
            session__traffic_quality="human",
        )
        .exclude(page_url__icontains="/analytics/")
        .exclude(page_url__icontains="/admin/").exclude(page_url__icontains="/dashboard/")
        .values("visitor_id")
        .distinct()
        .count()
    )

    today_sessions = VisitorSession.objects.filter(
        started_at__gte=today_start,
        started_at__lt=now,
        traffic_quality="human",
    ).count()

    today_page_views = ActivityEvent.objects.filter(
        event_type="PAGE_VIEW",
        created_at__gte=today_start,
        created_at__lt=now,
        session__traffic_quality="human",
    ).exclude(page_url__icontains="/analytics/").exclude(
        page_url__icontains="/admin/"
    ).count()

    today_phone_clicks = ActivityEvent.objects.filter(
        event_type="PHONE_CLICK",
        created_at__gte=today_start,
        created_at__lt=now,
        session__traffic_quality="human",
    ).count()

    today_email_clicks = ActivityEvent.objects.filter(
        event_type="EMAIL_CLICK",
        created_at__gte=today_start,
        created_at__lt=now,
        session__traffic_quality="human",
    ).count()

    today_quote_starts = ActivityEvent.objects.filter(
        event_type="QUOTE_START",
        created_at__gte=today_start,
        created_at__lt=now,
        session__traffic_quality="human",
    ).count()

    today_quote_submissions = ActivityEvent.objects.filter(
        event_type="QUOTE_SUBMIT",
        created_at__gte=today_start,
        created_at__lt=now,
        session__traffic_quality="human",
    ).count()

    today_booking_starts = ActivityEvent.objects.filter(
        event_type="BOOKING_START",
        created_at__gte=today_start,
        created_at__lt=now,
        session__traffic_quality="human",
    ).count()

    today_booking_completions = ActivityEvent.objects.filter(
        event_type="BOOKING_COMPLETE",
        created_at__gte=today_start,
        created_at__lt=now,
        session__traffic_quality="human",
    ).count()

    # ======================================================
    # DASHBOARD CONTEXT
    # ======================================================

    automated_sessions_period = VisitorSession.objects.filter(
        started_at__gte=period_start,
        started_at__lt=period_end,
    ).exclude(traffic_quality="human").count()

    previous_conversion_rate = (
        round(previous_metrics["conversions"] / previous_metrics["visitors"] * 100, 1)
        if previous_metrics["visitors"]
        else 0
    )
    comparison_changes["conversion_rate"] = percentage_change(
        website_conversion_rate,
        previous_conversion_rate,
    )

    external_report_end = (period_end - timedelta(microseconds=1)).date()
    search_console_report = fetch_search_console_report(
        period_start.date(),
        external_report_end,
    )
    google_ads_report = fetch_google_ads_report(
        period_start.date(),
        external_report_end,
    )
    local_seo_report = build_local_seo_report(
        period_events,
        previous_events=previous_events,
        search_console_report=search_console_report,
        extra_services=_local_seo_extra_services(),
    )
    ads_metrics = google_ads_report.get("metrics", {})
    marketing_roi = {
        "status": (
            "platform_reported"
            if google_ads_report.get("status") == "connected"
            else google_ads_report.get("status", "unavailable")
        ),
        "cost_per_enquiry": None,
        "cost_per_conversion": ads_metrics.get("cost_per_conversion"),
        "advertising_conversion_rate": ads_metrics.get(
            "conversion_rate_percent"
        ),
        "platform_roas": ads_metrics.get("roas"),
        "business_cost_per_confirmed_booking": None,
        "business_roas": None,
    }
    website_intelligence = generate_insights(
        {
            "visitors": visitors_period,
            "sessions": sessions_period,
            "page_views": page_views_period,
            "returning_visitors": returning_visitors,
            "phone_clicks": phone_clicks,
            "quote_starts": quote_starts,
            "quote_submissions": quote_submissions,
            "booking_completions": booking_completions,
            "enquiries": total_enquiries,
        },
        {
            "visitors": previous_period_visitors,
            "sessions": previous_metrics["sessions"],
            "page_views": previous_metrics["page_views"],
            "returning_visitors": previous_metrics["returning_visitors"],
            "phone_clicks": previous_metrics["phone_clicks"],
            "quote_starts": previous_metrics["quote_starts"],
            "quote_submissions": previous_metrics["quote_submissions"],
        },
        local_seo_report=local_seo_report,
        acquisition_sources=acquisition_sources,
        google_ads_report=google_ads_report,
        period_label=period_label,
    )
    historical_intelligence_reports = WebsiteIntelligenceReport.objects.order_by(
        "-period_end",
        "-generated_at",
    )[:8]

    context = {
        # Reporting period
        "selected_period": period,
        "period_label": period_label,
        "period_start": period_start,
        "period_end": period_end,
        "start_date": period_start_date,
        "end_date": selected_end_date,
        "period_days": period_days,
        "comparison_label": "previous equivalent period",

        # Visitors
        "visitors_today": (
            visitors_period
            if period == "today"
            else today_visitors
        ),
        "visitors_period": visitors_period,
        "new_visitors": new_visitors,
        "total_visitors": total_visitors,
        "returning_visitors": returning_visitors,
        "visitors_change": visitors_change,
        "previous_period_visitors": previous_period_visitors,

        # Sessions
        "sessions_today": (
            sessions_period
            if period == "today"
            else today_sessions
        ),
        "sessions_period": sessions_period,
        "total_sessions": total_sessions,
        "latest_public_activity_at": latest_public_activity_at,
        "active_visitors": active_visitors,
        "automated_sessions_period": automated_sessions_period,

        # Page views
        "page_views_today": (
            page_views_period
            if period == "today"
            else today_page_views
        ),
        "page_views_period": page_views_period,
        "total_page_views": total_page_views,
        "pages_per_session": pages_per_session,
        "average_session_duration": average_session_duration,
        "bounce_rate": bounce_rate,
        "bounce_sessions": bounce_sessions,
        "sessions_with_page_views": sessions_with_page_views,

        # Business leads and verified value
        "quote_enquiries": quote_enquiries,
        "booking_enquiries": booking_enquiries,
        "total_enquiries": total_enquiries,
        "total_conversions": total_conversions,
        "confirmed_bookings": confirmed_bookings,
        "website_conversion_rate": website_conversion_rate,
        "quoted_value": quoted_value,
        "confirmed_revenue": confirmed_revenue,
        "average_lead_value": average_lead_value,
        "revenue_by_channel": revenue_by_channel,
        "channel_revenue_available": bool(revenue_by_channel),
        "funnel": funnel,

        # Today conversions
        "phone_clicks_today": (
            phone_clicks
            if period == "today"
            else today_phone_clicks
        ),
        "email_clicks_today": (
            email_clicks
            if period == "today"
            else today_email_clicks
        ),
        "quote_starts_today": (
            quote_starts
            if period == "today"
            else today_quote_starts
        ),
        "quote_submissions_today": (
            quote_submissions
            if period == "today"
            else today_quote_submissions
        ),
        "booking_starts_today": (
            booking_starts
            if period == "today"
            else today_booking_starts
        ),
        "booking_completions_today": (
            booking_completions
            if period == "today"
            else today_booking_completions
        ),

        # Period conversions
        "phone_clicks": phone_clicks,
        "email_clicks": email_clicks,

        "quote_starts": quote_starts,
        "quote_submissions": quote_submissions,
        "quote_conversion_rate": quote_conversion_rate,
        "quote_visitor_rate": quote_visitor_rate,

        "booking_starts": booking_starts,
        "booking_completions": booking_completions,
        "booking_conversion_rate": booking_conversion_rate,
        "booking_visitor_rate": booking_visitor_rate,

        # Popular content
        "popular_pages": popular_pages,
        "popular_clicks": popular_clicks,
        "popular_searches": popular_searches,
        "traffic_trend": traffic_trend,
        "visitors_sessions_trend": visitors_sessions_trend,
        "enquiries_trend": enquiries_trend,
        "contact_trend": contact_trend,
        "conversions_trend": conversions_trend,
        "revenue_trend": revenue_trend,
        "traffic_sources": traffic_sources,
        "acquisition_sources": acquisition_sources,
        "utm_campaigns": utm_campaigns,
        "visitors_with_quote_submission": visitors_with_quote_submission,
        "visitors_with_booking_completion": visitors_with_booking_completion,

        # Technology
        "device_breakdown": device_breakdown,
        "browser_breakdown": browser_breakdown,
        "operating_system_breakdown": operating_system_breakdown,

        # Recent activity
        "recent_activity": recent_activity,

        # Comparisons
        "visitors_yesterday": visitors_yesterday,
        "sessions_yesterday": sessions_yesterday,
        "page_views_yesterday": page_views_yesterday,
        "previous_metrics": previous_metrics,
        "comparison_changes": comparison_changes,
        "previous_conversion_rate": previous_conversion_rate,
        "search_console_report": search_console_report,
        "google_ads_report": google_ads_report,
        "marketing_roi": marketing_roi,
        "local_seo_report": local_seo_report,
        "website_intelligence": website_intelligence,
        "historical_intelligence_reports": historical_intelligence_reports,
    }

    return render(
        request,
        "dashboard/analytics/dashboard.html",
        context,
    )