from datetime import datetime, time, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from services.models import Service

from .acquisition import build_acquisition_reports
from .google_marketing import (
    fetch_google_ads_report,
    fetch_search_console_report,
)
from .intelligence import (
    build_period_executive_summary,
    generate_insights,
)
from .local_seo import build_local_seo_report
from .models import ActivityEvent, VisitorSession, WebsiteIntelligenceReport

ADELAIDE_TZ = ZoneInfo("Australia/Adelaide")
INTERNAL_PATHS = ("/analytics/", "/admin/", "/dashboard/")


def get_complete_period_bounds(period_type, now=None):
    if period_type not in {"weekly", "monthly"}:
        raise ValueError("period_type must be 'weekly' or 'monthly'.")

    reference = timezone.localtime(now or timezone.now(), ADELAIDE_TZ).date()
    if period_type == "weekly":
        current_week_start = reference - timedelta(days=reference.weekday())
        period_end = current_week_start - timedelta(days=1)
        period_start = period_end - timedelta(days=6)
    else:
        current_month_start = reference.replace(day=1)
        period_end = current_month_start - timedelta(days=1)
        period_start = period_end.replace(day=1)

    period_days = (period_end - period_start).days + 1
    previous_end = period_start - timedelta(days=1)
    if period_type == "monthly":
        previous_start = previous_end.replace(day=1)
    else:
        previous_start = previous_end - timedelta(days=period_days - 1)
    return {
        "start_date": period_start,
        "end_date": period_end,
        "previous_start_date": previous_start,
        "previous_end_date": previous_end,
        "days": period_days,
    }


def _at_local_midnight(day):
    return datetime.combine(day, time.min, tzinfo=ADELAIDE_TZ)


def _analytics_events(start, end):
    events = ActivityEvent.objects.filter(
        created_at__gte=start,
        created_at__lt=end,
        session__started_at__gte=start,
        session__started_at__lt=end,
        session__traffic_quality="human",
    )
    for path in INTERNAL_PATHS:
        events = events.exclude(page_url__icontains=path)
    return events


def _human_sessions(start, end):
    return VisitorSession.objects.filter(
        started_at__gte=start,
        started_at__lt=end,
        traffic_quality="human",
    )


def _metrics(sessions, events, start, previous_period=False):
    visitor_ids = sessions.values("visitor_id").distinct()
    returning_visitors = 0
    if previous_period:
        seen_before = VisitorSession.objects.filter(
            started_at__lt=start,
            traffic_quality="human",
        ).values("visitor_id")
        returning_visitors = sessions.filter(
            visitor_id__in=seen_before
        ).values("visitor_id").distinct().count()
    visitors = visitor_ids.count()
    sessions_count = sessions.count()
    page_views = events.filter(event_type="PAGE_VIEW").count()
    quote_starts = events.filter(event_type="QUOTE_START").count()
    quote_submissions = events.filter(event_type="QUOTE_SUBMIT").count()
    booking_completions = events.filter(event_type="BOOKING_COMPLETE").count()
    phone_clicks = events.filter(event_type="PHONE_CLICK").count()
    return {
        "visitors": visitors,
        "sessions": sessions_count,
        "page_views": page_views,
        "returning_visitors": returning_visitors,
        "new_visitors": max(0, visitors - returning_visitors),
        "enquiries": quote_submissions + booking_completions,
        "quote_starts": quote_starts,
        "quote_submissions": quote_submissions,
        "booking_completions": booking_completions,
        "phone_clicks": phone_clicks,
        "quote_conversion_rate": (
            round(quote_submissions / quote_starts * 100, 1)
            if quote_starts
            else None
        ),
    }


def _service_catalog():
    return tuple(
        Service.objects.filter(is_active=True).values_list("slug", "name")
    )


def _own_domains():
    try:
        site_host = urlsplit(getattr(settings, "SITE_URL", "")).hostname or ""
    except ValueError:
        site_host = ""
    return (site_host,)


def generate_periodic_report(period_type, now=None):
    bounds = get_complete_period_bounds(period_type, now=now)
    start = _at_local_midnight(bounds["start_date"])
    end = _at_local_midnight(bounds["end_date"] + timedelta(days=1))
    previous_start = _at_local_midnight(bounds["previous_start_date"])
    previous_end = start

    sessions = _human_sessions(start, end)
    events = _analytics_events(start, end)
    previous_sessions = _human_sessions(previous_start, previous_end)
    previous_events = _analytics_events(previous_start, previous_end)
    current_metrics = _metrics(sessions, events, start, previous_period=True)
    previous_metrics = _metrics(
        previous_sessions,
        previous_events,
        previous_start,
        previous_period=True,
    )

    acquisition_sources, _campaigns = build_acquisition_reports(
        sessions,
        events,
        own_domains=_own_domains(),
    )
    local_report = build_local_seo_report(
        events,
        previous_events=previous_events,
        extra_services=_service_catalog(),
    )
    search_console_report = fetch_search_console_report(
        bounds["start_date"],
        bounds["end_date"],
    )
    google_ads_report = fetch_google_ads_report(
        bounds["start_date"],
        bounds["end_date"],
    )
    label = (
        f"{period_type.title()} {bounds['start_date']:%d %b}–"
        f"{bounds['end_date']:%d %b %Y}"
    )
    insight_report = generate_insights(
        current_metrics,
        previous_metrics,
        local_seo_report=local_report,
        acquisition_sources=acquisition_sources,
        google_ads_report=google_ads_report,
        period_label=label,
    )
    summary = build_period_executive_summary(
        period_type,
        bounds["start_date"],
        bounds["end_date"],
        current_metrics,
        previous_metrics,
        insight_report,
        acquisition_sources,
        local_report,
        search_console_report,
        google_ads_report,
    )

    with transaction.atomic():
        report, _created = WebsiteIntelligenceReport.objects.update_or_create(
            period_type=period_type,
            period_start=bounds["start_date"],
            period_end=bounds["end_date"],
            defaults={"summary": summary},
        )
    return report
