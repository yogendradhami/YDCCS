import json
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials
import requests

from .acquisition import (
    build_acquisition_reports,
    classify_acquisition,
    normalize_utm_value,
)
from .google_marketing import (
    PROVIDER_SCOPES,
    calculate_ads_metrics,
    decrypt_credentials,
    encrypt_credentials,
    fetch_google_ads_report,
    fetch_search_console_report,
    provider_missing_configuration,
    save_provider_credentials,
)
from .intelligence import generate_insights
from .local_seo import (
    build_local_seo_report,
    classify_service_location_page,
    conversion_rate,
    normalize_page_path,
)
from .periodic_intelligence import (
    generate_periodic_report,
    get_complete_period_bounds,
)
from .models import (
    ActivityEvent,
    GoogleMarketingCredential,
    SearchEvent,
    Visitor,
    VisitorSession,
    WebsiteIntelligenceReport,
)
from .views import get_reporting_period, percentage_change


class AnalyticsTrackingTests(TestCase):
    def setUp(self):
        self.track_url = reverse("analytics:track_event")
        self.search_url = reverse("analytics:track_search")

    def post_event(self, payload, **extra):
        return self.client.post(
            self.track_url,
            data=json.dumps(payload),
            content_type="application/json",
            **extra,
        )

    def test_page_view_creates_visitor_session_and_event(self):
        response = self.post_event({
            "event_type": "PAGE_VIEW",
            "page_url": "/services/office-cleaning-adelaide/",
            "referrer": "https://www.google.com/",
            "utm_source": "google",
            "utm_medium": "organic",
            "utm_campaign": "winter",
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Visitor.objects.count(), 1)
        self.assertEqual(VisitorSession.objects.count(), 1)
        self.assertEqual(ActivityEvent.objects.count(), 1)

        session = VisitorSession.objects.get()
        self.assertEqual(session.landing_page, "/services/office-cleaning-adelaide/")
        self.assertEqual(session.referrer, "https://www.google.com/")
        self.assertEqual(session.utm_source, "google")
        self.assertEqual(session.utm_medium, "organic")
        self.assertEqual(session.utm_campaign, "winter")
        self.assertEqual(session.traffic_quality, "human")
        self.assertEqual(session.exit_page, "/services/office-cleaning-adelaide/")
        self.assertEqual(session.visitor.total_sessions, 1)
        self.assertEqual(session.visitor.total_page_views, 1)
        self.assertEqual(response.cookies["yd_visitor_id"].value, str(session.visitor.visitor_id))
        self.assertEqual(response.cookies["yd_session_id"].value, str(session.session_id))
        self.assertEqual(int(response.cookies["yd_session_id"]["max-age"]), 30 * 60)

    @override_settings(SESSION_COOKIE_SECURE=True)
    def test_tracking_cookies_use_secure_flag_in_production_mode(self):
        response = self.post_event({
            "event_type": "PAGE_VIEW",
            "page_url": "/",
        })

        self.assertTrue(response.cookies["yd_visitor_id"]["secure"])
        self.assertTrue(response.cookies["yd_session_id"]["secure"])

        search_response = self.client.post(
            self.search_url,
            data=json.dumps({"query": "office cleaning", "page_url": "/"}),
            content_type="application/json",
        )
        self.assertTrue(search_response.cookies["yd_visitor_id"]["secure"])
        self.assertTrue(search_response.cookies["yd_session_id"]["secure"])

    @override_settings(ALLOWED_HOSTS=["ydcleaning.com.au", "testserver"])
    def test_same_site_referrer_is_not_saved_as_acquisition_source(self):
        response = self.post_event(
            {
                "event_type": "PAGE_VIEW",
                "page_url": "/about/",
                "referrer": "https://www.ydcleaning.com.au/services/",
            },
            HTTP_HOST="ydcleaning.com.au",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(VisitorSession.objects.get().referrer, "")

    def test_internal_pages_are_ignored_without_creating_records(self):
        for page in ("/analytics/dashboard/", "/admin/login/", "/dashboard/"):
            with self.subTest(page=page):
                response = self.post_event({
                    "event_type": "PAGE_VIEW",
                    "page_url": page,
                })
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.json()["ignored"])

        self.assertEqual(Visitor.objects.count(), 0)
        self.assertEqual(VisitorSession.objects.count(), 0)
        self.assertEqual(ActivityEvent.objects.count(), 0)

    def test_staff_events_are_ignored(self):
        user = get_user_model().objects.create_user(
            username="analytics-staff-test",
            password="test-password",
            is_staff=True,
        )
        self.client.force_login(user)

        response = self.post_event({
            "event_type": "PAGE_VIEW",
            "page_url": "/services/",
        })

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ignored"])
        self.assertEqual(ActivityEvent.objects.count(), 0)

    def test_invalid_json_and_event_types_are_rejected(self):
        invalid_json = self.client.post(
            self.track_url,
            data="{",
            content_type="application/json",
        )
        invalid_event = self.post_event({
            "event_type": "NOT_A_REAL_EVENT",
            "page_url": "/",
        })

        self.assertEqual(invalid_json.status_code, 400)
        self.assertEqual(invalid_event.status_code, 400)
        self.assertEqual(ActivityEvent.objects.count(), 0)

    def test_existing_session_cookie_reuses_session(self):
        first = self.post_event({
            "event_type": "PAGE_VIEW",
            "page_url": "/",
        })
        visitor_id = first.cookies["yd_visitor_id"].value
        session_id = first.cookies["yd_session_id"].value

        self.client.cookies["yd_visitor_id"] = visitor_id
        self.client.cookies["yd_session_id"] = session_id
        second = self.post_event({
            "event_type": "PHONE_CLICK",
            "page_url": "/contact/",
        })

        self.assertEqual(second.status_code, 200)
        self.assertEqual(Visitor.objects.count(), 1)
        self.assertEqual(VisitorSession.objects.count(), 1)
        self.assertEqual(ActivityEvent.objects.count(), 2)
        session = VisitorSession.objects.get()
        self.assertEqual(session.exit_page, "/contact/")
        self.assertEqual(session.visitor.total_page_views, 1)

    def test_existing_visitor_reuses_recent_session_when_session_cookie_is_missing(self):
        first = self.post_event({
            "event_type": "PAGE_VIEW",
            "page_url": "/first/",
        })
        del self.client.cookies["yd_session_id"]

        response = self.post_event({
            "event_type": "PHONE_CLICK",
            "page_url": "/contact/",
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.cookies["yd_visitor_id"].value, first.cookies["yd_visitor_id"].value)
        self.assertEqual(Visitor.objects.count(), 1)
        self.assertEqual(VisitorSession.objects.count(), 1)

    def test_browser_visitor_key_prevents_first_visit_identity_duplication(self):
        visitor_id = str(uuid.uuid4())
        first = self.post_event({
            "event_type": "PAGE_VIEW",
            "page_url": "/first/",
            "visitor_id": visitor_id,
        })
        self.client.cookies.clear()
        second = self.post_event({
            "event_type": "PAGE_VIEW",
            "page_url": "/second/",
            "visitor_id": visitor_id,
        })

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(Visitor.objects.count(), 1)
        self.assertEqual(VisitorSession.objects.count(), 1)
        self.assertEqual(
            Visitor.objects.get().visitor_id,
            uuid.UUID(visitor_id),
        )

    def test_search_event_uses_same_visitor_session(self):
        first = self.post_event({
            "event_type": "PAGE_VIEW",
            "page_url": "/",
        })
        self.client.cookies["yd_visitor_id"] = first.cookies["yd_visitor_id"].value
        self.client.cookies["yd_session_id"] = first.cookies["yd_session_id"].value

        response = self.client.post(
            self.search_url,
            data=json.dumps({
                "query": "office cleaning",
                "page_url": "/",
            }),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(SearchEvent.objects.count(), 1)
        self.assertEqual(
            ActivityEvent.objects.filter(event_type="SEARCH").count(),
            1,
        )
        self.assertEqual(VisitorSession.objects.count(), 1)

    @override_settings(ANALYTICS_SESSION_TIMEOUT_MINUTES=10)
    def test_active_session_is_reused_within_inactivity_timeout(self):
        first = self.post_event({
            "event_type": "PAGE_VIEW",
            "page_url": "/first/",
        })
        session = VisitorSession.objects.get()
        VisitorSession.objects.filter(pk=session.pk).update(
            last_activity=timezone.now() - timedelta(minutes=9)
        )
        self.client.cookies["yd_visitor_id"] = first.cookies["yd_visitor_id"].value
        self.client.cookies["yd_session_id"] = first.cookies["yd_session_id"].value

        response = self.post_event({
            "event_type": "PAGE_VIEW",
            "page_url": "/second/",
        })

        session.refresh_from_db()
        session.visitor.refresh_from_db()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(VisitorSession.objects.count(), 1)
        self.assertEqual(session.landing_page, "/first/")
        self.assertEqual(session.exit_page, "/second/")
        self.assertEqual(session.visitor.total_sessions, 1)
        self.assertEqual(session.visitor.total_page_views, 2)

    @override_settings(ANALYTICS_SESSION_TIMEOUT_MINUTES=10)
    def test_expired_session_is_inactivated_and_new_session_keeps_visitor(self):
        first = self.post_event({
            "event_type": "PAGE_VIEW",
            "page_url": "/first/",
        })
        old_session = VisitorSession.objects.get()
        visitor_id = first.cookies["yd_visitor_id"].value
        VisitorSession.objects.filter(pk=old_session.pk).update(
            last_activity=timezone.now() - timedelta(minutes=11)
        )
        self.client.cookies["yd_visitor_id"] = visitor_id
        self.client.cookies["yd_session_id"] = first.cookies["yd_session_id"].value

        response = self.post_event({
            "event_type": "PAGE_VIEW",
            "page_url": "/after-timeout/",
        })

        old_session.refresh_from_db()
        visitor = Visitor.objects.get()
        new_session = VisitorSession.objects.exclude(pk=old_session.pk).get()
        self.assertEqual(response.status_code, 200)
        self.assertFalse(old_session.is_active)
        self.assertEqual(VisitorSession.objects.count(), 2)
        self.assertEqual(new_session.visitor_id, visitor.pk)
        self.assertEqual(new_session.landing_page, "/after-timeout/")
        self.assertEqual(new_session.exit_page, "/after-timeout/")
        self.assertEqual(visitor.total_sessions, 2)
        self.assertEqual(visitor.total_page_views, 2)
        self.assertTrue(visitor.is_returning)

    def test_external_referrer_and_utm_attribution_are_preserved(self):
        response = self.post_event({
            "event_type": "PAGE_VIEW",
            "page_url": "/campaign/?password=private",
            "referrer": "https://search.example.org/results?q=private",
            "utm_source": "newsletter",
            "utm_medium": "email",
            "utm_campaign": "summer",
        })

        session = VisitorSession.objects.get()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(session.referrer, "https://search.example.org/")
        self.assertEqual(session.utm_source, "newsletter")
        self.assertEqual(session.utm_medium, "email")
        self.assertEqual(session.utm_campaign, "summer")
        self.assertEqual(session.landing_page, "/campaign/")

    @override_settings(ALLOWED_HOSTS=["ydcleaning.com.au", "testserver"])
    def test_business_subdomain_referrer_is_not_attributed_as_external(self):
        response = self.post_event(
            {
                "event_type": "PAGE_VIEW",
                "page_url": "/about/",
                "referrer": "https://offers.ydcleaning.com.au/campaign/",
            },
            HTTP_HOST="ydcleaning.com.au",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(VisitorSession.objects.get().referrer, "")

    def test_search_tracking_ignores_staff_and_internal_page_activity(self):
        user = get_user_model().objects.create_user(
            username="analytics-search-staff-test",
            password="test-password",
            is_staff=True,
        )
        self.client.force_login(user)

        response = self.client.post(
            self.search_url,
            data=json.dumps({
                "query": "office cleaning",
                "page_url": "/services/",
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ignored"])
        self.assertEqual(SearchEvent.objects.count(), 0)
        self.client.logout()

        response = self.client.post(
            self.search_url,
            data=json.dumps({
                "query": "office cleaning",
                "page_url": "/services/?next=/dashboard/",
            }),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["success"], True)
        self.assertEqual(SearchEvent.objects.get().page_url, "/services/")

    def test_sensitive_search_terms_are_not_persisted(self):
        response = self.client.post(
            self.search_url,
            data=json.dumps({
                "query": "4111 1111 1111 1111",
                "page_url": "/",
            }),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ignored"])
        self.assertEqual(SearchEvent.objects.count(), 0)
        self.assertFalse(ActivityEvent.objects.exists())

    def test_conversion_event_identifier_is_idempotent_but_allows_future_workflows(self):
        payload = {
            "event_type": "QUOTE_SUBMIT",
            "page_url": "/quote/",
            "element": "quote",
            "metadata": {"form_type": "quote"},
            "idempotency_key": "quote:workflow-one",
        }
        first = self.post_event(payload)
        duplicate = self.post_event(payload)
        next_enquiry = self.post_event({
            **payload,
            "idempotency_key": "quote:workflow-two",
        })

        self.assertEqual(first.status_code, 200)
        self.assertEqual(duplicate.status_code, 200)
        self.assertTrue(duplicate.json()["duplicate"])
        self.assertFalse(first.json()["duplicate"])
        self.assertFalse(next_enquiry.json()["duplicate"])
        self.assertEqual(
            ActivityEvent.objects.filter(event_type="QUOTE_SUBMIT").count(),
            2,
        )
        self.assertNotIn(
            "workflow-one",
            ActivityEvent.objects.order_by("id").first().idempotency_key,
        )

    def test_quote_and_booking_start_events_are_recorded(self):
        quote = self.post_event({
            "event_type": "QUOTE_START",
            "page_url": "/quote/",
            "metadata": {"form_type": "quote"},
            "idempotency_key": "quote:workflow-start",
        })
        booking = self.post_event({
            "event_type": "BOOKING_START",
            "page_url": "/booking/",
            "metadata": {"form_type": "booking"},
            "idempotency_key": "booking:workflow-start",
        })

        self.assertEqual(quote.status_code, 200)
        self.assertEqual(booking.status_code, 200)
        self.assertEqual(ActivityEvent.objects.filter(event_type="QUOTE_START").count(), 1)
        self.assertEqual(ActivityEvent.objects.filter(event_type="BOOKING_START").count(), 1)

    def test_duplicate_page_view_does_not_increment_page_view_totals(self):
        payload = {
            "event_type": "PAGE_VIEW",
            "page_url": "/",
            "idempotency_key": "550e8400-e29b-41d4-a716-446655440000",
        }
        self.post_event(payload)
        duplicate = self.post_event(payload)

        self.assertTrue(duplicate.json()["duplicate"])
        self.assertEqual(ActivityEvent.objects.filter(event_type="PAGE_VIEW").count(), 1)
        self.assertEqual(Visitor.objects.get().total_page_views, 1)

    def test_booking_completion_event_is_recorded_once_per_workflow(self):
        payload = {
            "event_type": "BOOKING_COMPLETE",
            "page_url": "/",
            "metadata": {"form_type": "booking"},
            "idempotency_key": "booking:workflow-one",
        }
        self.post_event(payload)
        response = self.post_event(payload)

        self.assertTrue(response.json()["duplicate"])
        self.assertEqual(
            ActivityEvent.objects.filter(event_type="BOOKING_COMPLETE").count(),
            1,
        )

    def test_bot_traffic_is_classified_and_retained_separately(self):
        self.post_event(
            {"event_type": "PAGE_VIEW", "page_url": "/"},
            HTTP_USER_AGENT="Googlebot/2.1",
        )
        self.client.cookies.clear()
        self.post_event(
            {"event_type": "PAGE_VIEW", "page_url": "/"},
            HTTP_USER_AGENT="HeadlessChrome/124.0",
        )

        self.assertEqual(VisitorSession.objects.count(), 2)
        self.assertCountEqual(
            VisitorSession.objects.values_list("traffic_quality", flat=True),
            ["automated", "suspicious"],
        )
        self.assertEqual(ActivityEvent.objects.count(), 2)

    def test_sensitive_query_and_metadata_values_are_not_stored(self):
        response = self.post_event({
            "event_type": "FORM_SUBMIT",
            "page_url": "/quote/?password=secret&card_number=4111111111111111",
            "element": "4111 1111 1111 1111",
            "metadata": {
                "form_type": "quote",
                "action": "/quote/submit/?token=private",
                "password": "do-not-store",
                "card_number": "4111111111111111",
                "email": "private-email-value",
                "query": "4111 1111 1111 1111",
                "arbitrary": "private",
            },
        })

        self.assertEqual(response.status_code, 200, response.content)
        event = ActivityEvent.objects.get()
        self.assertEqual(event.page_url, "/quote/")
        self.assertEqual(event.element, "")
        self.assertEqual(
            event.metadata,
            {"form_type": "quote", "action": "/quote/submit/"},
        )
        self.assertNotIn("do-not-store", json.dumps(event.metadata))

    def test_automation_is_excluded_from_human_reporting_and_counted_separately(self):
        self.post_event(
            {"event_type": "PAGE_VIEW", "page_url": "/"},
            HTTP_USER_AGENT="Googlebot/2.1",
        )
        staff_user = get_user_model().objects.create_user(
            username="analytics-report-staff-test",
            password="test-password",
            is_staff=True,
        )
        self.client.force_login(staff_user)

        response = self.client.get(reverse("analytics:dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["page_views_period"], 0)
        self.assertEqual(response.context["automated_sessions_period"], 1)

    def test_dashboard_reporting_uses_adelaide_calendar_day(self):
        adelaide = ZoneInfo("Australia/Adelaide")
        before_midnight = datetime(2026, 12, 12, 23, 59, tzinfo=adelaide)
        after_midnight = datetime(2026, 12, 13, 0, 1, tzinfo=adelaide)
        visitor = Visitor.objects.create()
        session = VisitorSession.objects.create(visitor=visitor)
        VisitorSession.objects.filter(pk=session.pk).update(
            started_at=before_midnight,
            last_activity=before_midnight,
        )
        previous_day = ActivityEvent.objects.create(
            visitor=visitor,
            session=session,
            event_type="PAGE_VIEW",
            page_url="/before-midnight/",
        )
        current_visitor = Visitor.objects.create()
        current_session = VisitorSession.objects.create(visitor=current_visitor)
        VisitorSession.objects.filter(pk=current_session.pk).update(
            started_at=after_midnight,
            last_activity=after_midnight,
        )
        current_day = ActivityEvent.objects.create(
            visitor=current_visitor,
            session=current_session,
            event_type="PAGE_VIEW",
            page_url="/after-midnight/",
        )
        ActivityEvent.objects.filter(pk=previous_day.pk).update(
            created_at=before_midnight
        )
        ActivityEvent.objects.filter(pk=current_day.pk).update(
            created_at=after_midnight
        )
        report_now = datetime(
            2026, 12, 12, 14, 30, tzinfo=ZoneInfo("UTC")
        )
        staff_user = get_user_model().objects.create_user(
            username="analytics-adelaide-staff-test",
            password="test-password",
            is_staff=True,
        )
        self.client.force_login(staff_user)

        with timezone.override("UTC"):
            with patch("analytics.views.timezone.now", return_value=report_now):
                response = self.client.get(reverse("analytics:dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["page_views_period"], 1)
        self.assertEqual(
            response.context["traffic_trend"][-1]["date"],
            "13 Dec",
        )
        self.assertContains(response, "13 Dec, 00:01")

    def test_bot_only_history_does_not_make_a_human_visit_returning(self):
        adelaide = ZoneInfo("Australia/Adelaide")
        report_now = datetime(2026, 12, 12, 14, 30, tzinfo=ZoneInfo("UTC"))
        period_start = datetime(2026, 12, 13, 0, 0, tzinfo=adelaide)
        visitor = Visitor.objects.create()
        Visitor.objects.filter(pk=visitor.pk).update(
            first_seen=period_start - timedelta(days=2)
        )
        automated_session = VisitorSession.objects.create(
            visitor=visitor,
            traffic_quality="automated",
        )
        VisitorSession.objects.filter(pk=automated_session.pk).update(
            started_at=period_start - timedelta(days=1)
        )
        human_session = VisitorSession.objects.create(
            visitor=visitor,
            traffic_quality="human",
        )
        VisitorSession.objects.filter(pk=human_session.pk).update(
            started_at=period_start + timedelta(minutes=1)
        )
        human_event = ActivityEvent.objects.create(
            visitor=visitor,
            session=human_session,
            event_type="PAGE_VIEW",
            page_url="/human-visit/",
        )
        ActivityEvent.objects.filter(pk=human_event.pk).update(
            created_at=period_start + timedelta(minutes=2)
        )
        staff_user = get_user_model().objects.create_user(
            username="analytics-first-human-staff-test",
            password="test-password",
            is_staff=True,
        )
        self.client.force_login(staff_user)

        with timezone.override("UTC"):
            with patch("analytics.views.timezone.now", return_value=report_now):
                response = self.client.get(reverse("analytics:dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["new_visitors"], 1)
        self.assertEqual(response.context["returning_visitors"], 0)


class AnalyticsDashboardUITests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="analytics-dashboard-test",
            password="test-password",
            is_staff=True,
        )
        self.client.force_login(self.user)

    def test_dashboard_renders_section_navigation_and_period_selection(self):
        response = self.client.get(
            reverse("analytics:dashboard"),
            {"period": "7days"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'aria-label="Analytics dashboard sections"')
        self.assertContains(response, 'name="start_date"')
        self.assertContains(response, 'name="end_date"')
        self.assertContains(response, 'href="?period=90days"')
        self.assertContains(response, 'href="#overview"', 1)
        self.assertContains(response, 'href="#traffic"', 1)
        self.assertContains(response, 'href="#acquisition"', 1)
        self.assertContains(response, 'href="#marketing"', 1)
        self.assertContains(response, 'href="#acquisition-channels"', 1)
        self.assertContains(response, 'href="#local-seo"', 1)
        self.assertContains(response, 'id="local-seo"', 1)
        self.assertContains(response, "Export suburbs CSV")
        self.assertContains(response, "Export services CSV")
        self.assertContains(response, "Export pages CSV")
        self.assertContains(response, 'href="#activity"', 1)
        self.assertContains(response, 'id="overview"', 1)
        self.assertContains(response, 'id="traffic"', 1)
        self.assertContains(response, 'id="acquisition"', 1)
        self.assertContains(response, 'id="marketing"', 1)
        self.assertContains(response, 'id="organic-search"', 1)
        self.assertContains(response, 'id="paid-advertising"', 1)
        self.assertContains(response, 'id="referral-marketing"', 1)
        self.assertContains(response, 'id="social-media"', 1)
        self.assertContains(response, 'id="campaign-performance"', 1)
        self.assertContains(response, 'id="marketing-roi"', 1)
        self.assertContains(response, 'id="activity"', 1)
        self.assertContains(response, "No valid UTM campaign data")
        self.assertContains(response, "Unavailable")
        self.assertContains(response, "Evidence-backed intelligence")
        self.assertContains(response, "no external AI is used")
        self.assertContains(
            response,
            '<a href="?period=7days" aria-current="page">7 days</a>',
            1,
        )

    def test_dashboard_explains_empty_period_when_only_older_activity_exists(self):
        latest_activity = datetime(
            2026, 12, 4, 22, 35, 57, tzinfo=ZoneInfo("UTC")
        )
        visitor = Visitor.objects.create()
        session = VisitorSession.objects.create(
            visitor=visitor,
            traffic_quality="human",
        )
        VisitorSession.objects.filter(pk=session.pk).update(
            started_at=latest_activity - timedelta(minutes=1),
            last_activity=latest_activity,
        )
        event = ActivityEvent.objects.create(
            visitor=visitor,
            session=session,
            event_type="PAGE_VIEW",
            page_url="/",
        )
        ActivityEvent.objects.filter(pk=event.pk).update(
            created_at=latest_activity,
        )
        report_now = datetime(
            2026, 12, 14, 9, 28, tzinfo=ZoneInfo("Australia/Adelaide")
        )

        with patch("analytics.views.timezone.now", return_value=report_now):
            response = self.client.get(
                reverse("analytics:dashboard"),
                {"period": "7days"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["sessions_period"], 0)
        self.assertEqual(response.context["total_sessions"], 1)
        self.assertEqual(
            response.context["latest_public_activity_at"],
            latest_activity,
        )
        self.assertContains(
            response,
            "No human sessions were recorded during last 7 days.",
        )
        self.assertContains(
            response,
            "latest tracked public activity was 5 Dec 2026, 09:05 Adelaide time",
        )
        self.assertContains(
            response,
            "Authenticated staff, admin and dashboard activity is intentionally excluded",
        )

    def test_invalid_period_falls_back_to_today(self):
        response = self.client.get(
            reverse("analytics:dashboard"),
            {"period": "invalid"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response,
            '<a href="?period=today" aria-current="page">Today</a>',
            1,
        )


class WebsiteIntelligenceTests(TestCase):
    def setUp(self):
        self.adelaide = ZoneInfo("Australia/Adelaide")
        self.report_now = datetime(2026, 12, 16, 12, 0, tzinfo=self.adelaide)

    def test_findings_use_period_trends_and_quote_completion_samples(self):
        report = generate_insights(
            {
                "sessions": 40,
                "visitors": 30,
                "returning_visitors": 8,
                "phone_clicks": 8,
                "quote_starts": 20,
                "quote_submissions": 12,
            },
            {
                "sessions": 20,
                "visitors": 20,
                "returning_visitors": 1,
                "phone_clicks": 5,
                "quote_starts": 20,
                "quote_submissions": 5,
            },
            period_label="1–7 December",
        )

        finding_codes = {item["code"] for item in report["findings"]}
        self.assertIn("sessions_trend", finding_codes)
        self.assertIn("phone_clicks_trend", finding_codes)
        self.assertIn("quote_conversion_rate_change", finding_codes)
        self.assertIn("returning_visitor_activity", finding_codes)
        self.assertFalse(report["external_ai_used"])

    def test_insufficient_samples_are_warned_and_suppress_opportunities(self):
        report = generate_insights(
            {
                "sessions": 3,
                "visitors": 2,
                "quote_starts": 2,
                "quote_submissions": 0,
            },
            {
                "sessions": 2,
                "visitors": 1,
                "quote_starts": 1,
                "quote_submissions": 0,
            },
            local_seo_report={
                "pages": [{
                    "path": "/services/office-cleaning/",
                    "sessions": 4,
                    "high_traffic_low_conversion": True,
                    "conversion_rate": 0,
                    "form_starts": 4,
                }],
            },
        )

        self.assertEqual(report["opportunities"], [])
        self.assertIn(
            "overall_insufficient_sample",
            {item["code"] for item in report["warnings"]},
        )
        self.assertIn(
            "quote_conversion_insufficient_data",
            {item["code"] for item in report["warnings"]},
        )

    def test_page_recommendation_requires_minimum_sessions_and_has_evidence(self):
        report = generate_insights(
            {"sessions": 30},
            {},
            local_seo_report={
                "pages": [
                    {
                        "path": "/services/medical-cleaning-adelaide/",
                        "sessions": 25,
                        "converting_sessions": 8,
                        "conversion_rate": 32.0,
                    },
                    {
                        "path": "/services/office-cleaning/",
                        "sessions": 25,
                        "page_views": 27,
                        "previous_page_views": 50,
                        "declining": True,
                        "high_traffic_low_conversion": True,
                        "conversion_rate": 2.0,
                        "form_starts": 6,
                        "quote_submissions": 0,
                        "enquiries": 0,
                    },
                    {
                        "path": "/services/medical-cleaning/",
                        "sessions": 19,
                        "declining": True,
                        "high_traffic_low_conversion": True,
                        "conversion_rate": 0,
                    },
                ],
                "overall_conversion_rate": 10.0,
            },
        )

        findings = {item["code"]: item for item in report["findings"]}
        opportunities = report["opportunities"]
        self.assertIn("service_page_decline", findings)
        self.assertIn(
            "/services/office-cleaning/",
            findings["service_page_decline"]["detection"],
        )
        self.assertIn("service_page_strong_enquiry_rate", findings)
        self.assertEqual(len(opportunities), 2)
        self.assertTrue(all(
            item["metric"] and item["confidence_basis"]
            for item in opportunities
        ))
        self.assertTrue(any(
            item["code"] == "weak_page_call_to_action_or_form"
            for item in opportunities
        ))

    def test_ads_recommendation_labels_provider_metrics_as_platform_reported(self):
        report = generate_insights(
            {"sessions": 30},
            {},
            google_ads_report={
                "status": "connected",
                "campaigns": [{
                    "campaign_name": "Office search",
                    "clicks": 25,
                    "cost": 120.0,
                    "conversions": 0,
                    "currency_code": "AUD",
                }],
            },
        )

        recommendation = next(
            item for item in report["opportunities"]
            if item["code"] == "ads_campaign_no_platform_conversions"
        )
        self.assertIn("Google Ads-reported conversions", recommendation["detection"])
        self.assertIn(
            "not evidence that no business enquiries occurred",
            recommendation["recommendation"],
        )

    def test_completed_period_bounds_use_full_previous_calendar_month(self):
        weekly = get_complete_period_bounds("weekly", now=self.report_now)
        monthly = get_complete_period_bounds("monthly", now=self.report_now)

        self.assertEqual(weekly["start_date"], date(2026, 12, 7))
        self.assertEqual(weekly["end_date"], date(2026, 12, 13))
        self.assertEqual(weekly["previous_start_date"], date(2026, 11, 30))
        self.assertEqual(monthly["start_date"], date(2026, 11, 1))
        self.assertEqual(monthly["end_date"], date(2026, 11, 30))
        self.assertEqual(monthly["previous_start_date"], date(2026, 10, 1))
        self.assertEqual(monthly["previous_end_date"], date(2026, 10, 31))

    @patch(
        "analytics.periodic_intelligence.fetch_google_ads_report",
        return_value={"status": "not_configured"},
    )
    @patch(
        "analytics.periodic_intelligence.fetch_search_console_report",
        return_value={"status": "not_configured"},
    )
    def test_periodic_report_is_persisted_idempotently_without_integrations(
        self,
        _search_console,
        _google_ads,
    ):
        first = generate_periodic_report("weekly", now=self.report_now)
        second = generate_periodic_report("weekly", now=self.report_now)

        self.assertEqual(_search_console.call_count, 2)
        self.assertEqual(_google_ads.call_count, 2)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(WebsiteIntelligenceReport.objects.count(), 1)
        self.assertEqual(first.period_start, date(2026, 12, 7))
        self.assertEqual(first.period_end, date(2026, 12, 13))
        self.assertFalse(first.summary["external_ai_used"])
        self.assertEqual(first.summary["generated_by"], "evidence_rules")
        self.assertIn("lead_conversions", first.summary)

    @patch("analytics.management.commands.generate_website_intelligence_reports.generate_periodic_report")
    def test_management_command_uses_adelaide_as_of_date(self, generate_report):
        report = MagicMock()
        report.get_period_type_display.return_value = "Weekly"
        report.period_start = date(2026, 12, 7)
        report.period_end = date(2026, 12, 13)
        generate_report.return_value = report
        output = StringIO()

        call_command(
            "generate_website_intelligence_reports",
            "--period",
            "weekly",
            "--as-of",
            "2026-12-16",
            stdout=output,
        )

        generate_report.assert_called_once()
        called_period, = generate_report.call_args.args
        self.assertEqual(called_period, "weekly")
        command_now = generate_report.call_args.kwargs["now"]
        self.assertEqual(command_now.date(), date(2026, 12, 16))
        self.assertEqual(command_now.tzinfo, ZoneInfo("Australia/Adelaide"))
        self.assertIn("Weekly report saved", output.getvalue())

    def test_dashboard_shows_history_only_to_staff(self):
        staff_user = get_user_model().objects.create_user(
            username="website-intelligence-history",
            password="test-password",
            is_staff=True,
        )
        self.client.force_login(staff_user)
        WebsiteIntelligenceReport.objects.create(
            period_type="weekly",
            period_start=date(2026, 12, 7),
            period_end=date(2026, 12, 13),
            summary={
                "executive_summary": "History smoke report",
                "traffic_performance": {
                    "visitors": 2,
                    "sessions": 3,
                    "page_views": 4,
                },
                "lead_conversions": {"enquiries": 1},
                "major_changes": [],
                "recommended_actions": [],
            },
        )

        response = self.client.get(reverse("analytics:dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "History smoke report")
        self.assertContains(response, "7 Dec 2026 – 13 Dec 2026")

        self.client.logout()
        response = self.client.get(reverse("analytics:dashboard"))
        self.assertEqual(response.status_code, 302)


class AnalyticsDashboardKpiTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="analytics-kpi-test",
            password="test-password",
            is_staff=True,
        )
        self.client.force_login(self.user)
        self.adelaide = ZoneInfo("Australia/Adelaide")
        self.report_now = datetime(2026, 12, 13, 12, 0, tzinfo=self.adelaide)

    def create_session_with_events(self, page_urls):
        visitor = Visitor.objects.create()
        session = VisitorSession.objects.create(visitor=visitor)
        VisitorSession.objects.filter(pk=session.pk).update(
            started_at=self.report_now - timedelta(minutes=5),
            last_activity=self.report_now,
        )
        for index, page_url in enumerate(page_urls):
            event = ActivityEvent.objects.create(
                visitor=visitor,
                session=session,
                event_type="PAGE_VIEW",
                page_url=page_url,
            )
            ActivityEvent.objects.filter(pk=event.pk).update(
                created_at=self.report_now - timedelta(minutes=4 - index)
            )
        return visitor, session

    def create_event(self, visitor, session, event_type, page_url="/"):
        event = ActivityEvent.objects.create(
            visitor=visitor,
            session=session,
            event_type=event_type,
            page_url=page_url,
        )
        ActivityEvent.objects.filter(pk=event.pk).update(
            created_at=self.report_now - timedelta(minutes=1)
        )
        return event

    def test_reporting_period_options_and_custom_range_use_adelaide_dates(self):
        factory = RequestFactory()
        cases = {
            "today": (date(2026, 12, 13), 1),
            "yesterday": (date(2026, 12, 12), 1),
            "7days": (date(2026, 12, 7), 7),
            "30days": (date(2026, 11, 14), 30),
            "90days": (date(2026, 9, 15), 90),
            "this_month": (date(2026, 12, 1), 13),
            "previous_month": (date(2026, 11, 1), 30),
        }
        for period, (expected_start, expected_days) in cases.items():
            with self.subTest(period=period):
                result = get_reporting_period(
                    factory.get("/", {"period": period}),
                    self.report_now,
                )
                self.assertEqual(result["period_start"].date(), expected_start)
                self.assertEqual(result["period_days"], expected_days)
                self.assertEqual(
                    result["period_start"].tzinfo,
                    self.adelaide,
                )

        custom = get_reporting_period(
            factory.get("/", {
                "period": "custom",
                "start_date": "2026-12-10",
                "end_date": "2026-12-12",
            }),
            self.report_now,
        )
        self.assertEqual(custom["period_start"].date(), date(2026, 12, 10))
        self.assertEqual(custom["period_days"], 3)
        self.assertEqual(custom["period_end"], datetime(
            2026, 12, 13, 0, 0, tzinfo=self.adelaide
        ))

    def test_invalid_custom_range_falls_back_to_today(self):
        result = get_reporting_period(
            RequestFactory().get("/", {
                "period": "custom",
                "start_date": "2026-12-14",
                "end_date": "2026-12-12",
            }),
            self.report_now,
        )
        self.assertEqual(result["period"], "today")
        self.assertEqual(result["period_start"].date(), date(2026, 12, 13))

    def test_percentage_comparison_handles_zero_baselines(self):
        self.assertEqual(percentage_change(0, 0), 0)
        self.assertIsNone(percentage_change(3, 0))
        self.assertEqual(percentage_change(15, 10), 50)
        self.assertEqual(percentage_change(5, 10), -50)

    def test_dashboard_kpis_funnel_and_verified_business_values(self):
        from bookings.models import Booking
        from invoices.models import Invoice
        from quotes.models import QuoteRequest

        visitor, session = self.create_session_with_events([
            "/get-a-quote/",
            "/contact/",
        ])
        self.create_event(visitor, session, "FORM_START", "/get-a-quote/")
        self.create_event(visitor, session, "FORM_SUBMIT", "/get-a-quote/")
        self.create_event(visitor, session, "QUOTE_SUBMIT", "/get-a-quote/")
        self.create_event(visitor, session, "PHONE_CLICK", "/contact/")
        self.create_session_with_events(["/"])

        quote = QuoteRequest.objects.create(
            name="Test lead",
            email="lead@example.test",
            phone="0400000000",
            property_type="Office",
            suburb_postcode="Adelaide SA 5000",
            lead_source="website",
        )
        QuoteRequest.objects.filter(pk=quote.pk).update(
            created_at=self.report_now - timedelta(minutes=2)
        )
        booking = Booking.objects.create(
            service_type="Office Cleaning",
            booking_date=date(2026, 12, 20),
            booking_time=time(10, 0),
            address="1 Test Road",
            suburb_postcode="Adelaide SA 5000",
            quoted_price=Decimal("100.00"),
            status="confirmed",
            idempotency_key="website-workflow-kpi-test",
        )
        Booking.objects.filter(pk=booking.pk).update(
            created_at=self.report_now - timedelta(minutes=2)
        )
        invoice = Invoice.objects.create(
            booking=booking,
            amount=Decimal("100.00"),
            status="paid",
            paid_at=self.report_now - timedelta(minutes=1),
        )
        Invoice.objects.filter(pk=invoice.pk).update(
            paid_at=self.report_now - timedelta(minutes=1)
        )

        with patch("analytics.views.timezone.now", return_value=self.report_now):
            response = self.client.get(reverse("analytics:dashboard"))

        self.assertEqual(response.status_code, 200)
        context = response.context
        self.assertEqual(context["total_visitors"], 2)
        self.assertEqual(context["visitors_period"], 2)
        self.assertEqual(context["new_visitors"], 2)
        self.assertEqual(context["returning_visitors"], 0)
        self.assertEqual(context["sessions_period"], 2)
        self.assertEqual(context["page_views_period"], 3)
        self.assertEqual(context["pages_per_session"], 1.5)
        self.assertEqual(context["bounce_rate"], 50)
        self.assertIsNone(context["average_session_duration"])
        self.assertEqual(context["quote_enquiries"], 1)
        self.assertEqual(context["booking_enquiries"], 1)
        self.assertEqual(context["total_enquiries"], 2)
        self.assertEqual(context["confirmed_bookings"], 1)
        self.assertEqual(context["website_conversion_rate"], 50)
        self.assertEqual(context["quoted_value"], Decimal("100.00"))
        self.assertEqual(context["average_lead_value"], Decimal("100.00"))
        self.assertEqual(context["confirmed_revenue"], Decimal("110.00"))
        self.assertFalse(context["channel_revenue_available"])
        self.assertEqual(
            context["visitors_sessions_trend"][0]["visitors"],
            2,
        )
        self.assertEqual(
            context["visitors_sessions_trend"][0]["sessions"],
            2,
        )
        self.assertEqual(context["enquiries_trend"][0]["total"], 2)
        self.assertEqual(context["contact_trend"][0]["phone_clicks"], 1)
        self.assertEqual(
            context["conversions_trend"][0]["confirmed_bookings"],
            1,
        )
        self.assertEqual(
            context["revenue_trend"][0]["revenue"],
            Decimal("110.00"),
        )
        self.assertEqual(
            [stage["count"] for stage in context["funnel"]],
            [2, 1, 1, 1, 1],
        )
        self.assertEqual(
            context["comparison_changes"]["conversions"],
            None,
        )

    def test_pending_booking_is_an_enquiry_not_a_confirmed_conversion(self):
        from bookings.models import Booking

        Booking.objects.create(
            service_type="Office Cleaning",
            booking_date=date(2026, 12, 20),
            booking_time=time(10, 0),
            address="2 Test Road",
            suburb_postcode="Adelaide SA 5000",
            status="pending",
            idempotency_key="website-workflow-pending-test",
        )
        Booking.objects.filter(
            idempotency_key="website-workflow-pending-test"
        ).update(created_at=self.report_now - timedelta(minutes=2))

        with patch("analytics.views.timezone.now", return_value=self.report_now):
            response = self.client.get(reverse("analytics:dashboard"))

        self.assertEqual(response.context["booking_enquiries"], 1)
        self.assertEqual(response.context["confirmed_bookings"], 0)
        self.assertEqual(response.context["total_conversions"], 0)

    def test_custom_range_filters_sessions_and_compares_previous_equal_span(self):
        for day in (date(2026, 12, 11), date(2026, 12, 12)):
            visitor = Visitor.objects.create()
            session = VisitorSession.objects.create(visitor=visitor)
            session_start = datetime.combine(
                day,
                time(10, 0),
                tzinfo=self.adelaide,
            )
            VisitorSession.objects.filter(pk=session.pk).update(
                started_at=session_start,
                last_activity=session_start,
            )

        with patch("analytics.views.timezone.now", return_value=self.report_now):
            response = self.client.get(
                reverse("analytics:dashboard"),
                {
                    "period": "custom",
                    "start_date": "2026-12-12",
                    "end_date": "2026-12-12",
                },
            )

        self.assertEqual(response.context["visitors_period"], 1)
        self.assertEqual(response.context["previous_period_visitors"], 1)
        self.assertEqual(response.context["comparison_changes"]["visitors"], 0)
        self.assertEqual(response.context["period_days"], 1)

    def test_bounce_rate_is_one_page_view_per_viewed_session(self):
        self.create_session_with_events(["/one/"])
        self.create_session_with_events(["/first/", "/second/"])
        with patch("analytics.views.timezone.now", return_value=self.report_now):
            response = self.client.get(reverse("analytics:dashboard"))
        self.assertEqual(response.context["sessions_with_page_views"], 2)
        self.assertEqual(response.context["bounce_sessions"], 1)
        self.assertEqual(response.context["bounce_rate"], 50)

    def test_dashboard_requires_staff_access_before_business_data_is_shown(self):
        self.client.logout()
        response = self.client.get(reverse("analytics:dashboard"))
        self.assertEqual(response.status_code, 302)

        non_staff = get_user_model().objects.create_user(
            username="analytics-nonstaff-test",
            password="test-password",
            is_staff=False,
        )
        self.client.force_login(non_staff)
        response = self.client.get(reverse("analytics:dashboard"))
        self.assertEqual(response.status_code, 302)


class AnalyticsAcquisitionTests(TestCase):
    def test_acquisition_classifies_recorded_sources_without_guessing(self):
        cases = (
            ("google", "organic", "", "Organic search"),
            ("google", "cpc", "", "Paid search"),
            ("", "", "https://www.google.com/search?q=cleaning", "Organic search"),
            ("facebook", "social", "", "Social media"),
            ("", "", "https://partner.example/referral", "Referral traffic"),
            ("newsletter", "email", "", "Email campaigns"),
            ("unlisted-partner", "banner", "", "Other identifiable sources"),
            ("", "", "", "Direct traffic"),
        )
        for source, medium, referrer, expected in cases:
            with self.subTest(source=source, medium=medium, referrer=referrer):
                self.assertEqual(
                    classify_acquisition(source, medium, referrer),
                    expected,
                )

    def test_campaign_aggregation_uses_valid_utms_and_successful_lead_events(self):
        session_specs = (
            {
                "utm_source": " GOOGLE ",
                "utm_medium": "Organic",
                "utm_campaign": "Winter 2026",
            },
            {
                "utm_source": "google",
                "utm_medium": "cpc",
                "utm_campaign": "Winter 2026",
            },
            {
                "utm_source": "person@example.com",
                "utm_medium": "(not set)",
                "utm_campaign": "unknown",
                "referrer": "https://www.ydcleaning.com.au/about/",
            },
        )
        visitors_and_sessions = []
        for values in session_specs:
            visitor = Visitor.objects.create()
            session = VisitorSession.objects.create(visitor=visitor, **values)
            visitors_and_sessions.append((visitor, session))

        for visitor, session in visitors_and_sessions[:2]:
            ActivityEvent.objects.create(
                visitor=visitor,
                session=session,
                event_type="QUOTE_SUBMIT",
                page_url="/get-a-quote/",
            )
        ActivityEvent.objects.create(
            visitor=visitors_and_sessions[0][0],
            session=visitors_and_sessions[0][1],
            event_type="QUOTE_SUBMIT",
            page_url="/get-a-quote/",
        )
        ActivityEvent.objects.create(
            visitor=visitors_and_sessions[2][0],
            session=visitors_and_sessions[2][1],
            event_type="FORM_START",
            page_url="/get-a-quote/",
        )

        sources, campaigns = build_acquisition_reports(
            VisitorSession.objects.all(),
            ActivityEvent.objects.all(),
            own_domains=("ydcleaning.com.au",),
        )
        source_totals = {row["source"]: row for row in sources}
        self.assertEqual(source_totals["Organic search"]["sessions"], 1)
        self.assertEqual(source_totals["Organic search"]["enquiries"], 2)
        self.assertEqual(source_totals["Paid search"]["sessions"], 1)
        self.assertEqual(source_totals["Paid search"]["enquiries"], 1)
        self.assertEqual(source_totals["Direct traffic"]["sessions"], 1)

        campaign = next(
            row for row in campaigns
            if row["utm_source"] == "google"
            and row["utm_campaign"] == "winter 2026"
        )
        self.assertEqual(campaign["utm_medium"], "organic")
        self.assertEqual(campaign["sessions"], 1)
        self.assertEqual(campaign["enquiries"], 2)
        self.assertEqual(campaign["conversions"], 1)
        self.assertEqual(campaign["conversion_rate"], 100)
        self.assertEqual(normalize_utm_value("person@example.com"), "")
        self.assertEqual(normalize_utm_value("(not set)"), "")


@override_settings(
    GOOGLE_MARKETING_CLIENT_ID="test-client-id",
    GOOGLE_MARKETING_CLIENT_SECRET="test-client-secret",
    GOOGLE_MARKETING_REDIRECT_URI=(
        "https://ydcleaning.example/analytics/integrations/google/callback/"
    ),
    GOOGLE_SEARCH_CONSOLE_SITE_URL="sc-domain:ydcleaning.com.au",
    GOOGLE_ADS_CUSTOMER_ID="123-456-7890",
    GOOGLE_ADS_LOGIN_CUSTOMER_ID="",
    GOOGLE_ADS_DEVELOPER_TOKEN="test-developer-token",
    GOOGLE_ADS_API_VERSION="v26",
    GOOGLE_MARKETING_API_CACHE_SECONDS=900,
)
class GoogleMarketingIntegrationTests(TestCase):
    def setUp(self):
        self.encryption_key = Fernet.generate_key().decode("ascii")
        self.settings_override = override_settings(
            GOOGLE_MARKETING_TOKEN_ENCRYPTION_KEY=self.encryption_key
        )
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        cache.clear()
        self.addCleanup(cache.clear)

    def make_credentials(self, provider="search_console", expiry=None):
        return Credentials(
            token="access-token-secret",
            refresh_token="refresh-token-secret",
            token_uri="https://oauth2.googleapis.com/token",
            client_id="test-client-id",
            client_secret="test-client-secret",
            scopes=PROVIDER_SCOPES[provider],
            expiry=expiry or datetime(2099, 1, 1),
        )

    def connect_provider(self, provider="search_console", credentials=None):
        credentials = credentials or self.make_credentials(provider)
        save_provider_credentials(provider, credentials)
        return GoogleMarketingCredential.objects.get(provider=provider)

    def test_provider_specific_configuration_is_checked(self):
        self.assertEqual(provider_missing_configuration("search_console"), [])
        self.assertEqual(provider_missing_configuration("google_ads"), [])
        with override_settings(GOOGLE_ADS_CUSTOMER_ID="not-a-customer-id"):
            self.assertIn(
                "GOOGLE_ADS_CUSTOMER_ID",
                provider_missing_configuration("google_ads"),
            )
        with override_settings(GOOGLE_SEARCH_CONSOLE_SITE_URL=""):
            self.assertIn(
                "GOOGLE_SEARCH_CONSOLE_SITE_URL",
                provider_missing_configuration("search_console"),
            )
        with override_settings(
            GOOGLE_MARKETING_REDIRECT_URI="http://marketing.example/callback/"
        ):
            self.assertTrue(any(
                "GOOGLE_MARKETING_REDIRECT_URI" in missing
                for missing in provider_missing_configuration("search_console")
            ))
        with override_settings(
            GOOGLE_MARKETING_TOKEN_ENCRYPTION_KEY="not-a-fernet-key"
        ):
            self.assertTrue(any(
                "GOOGLE_MARKETING_TOKEN_ENCRYPTION_KEY" in missing
                for missing in provider_missing_configuration("search_console")
            ))

    def test_credentials_are_encrypted_and_scopes_are_provider_specific(self):
        credentials = self.make_credentials()
        encrypted = encrypt_credentials(credentials)
        self.assertNotIn(credentials.token, encrypted)
        self.assertNotIn(credentials.refresh_token, encrypted)
        self.assertEqual(decrypt_credentials(encrypted)["token"], credentials.token)

        self.connect_provider("search_console", credentials)
        stored = GoogleMarketingCredential.objects.get(provider="search_console")
        self.assertNotIn(credentials.token, stored.encrypted_credentials)
        self.assertEqual(
            decrypt_credentials(stored.encrypted_credentials)["refresh_token"],
            credentials.refresh_token,
        )

    def test_oauth_start_uses_session_state_pkce_and_read_only_scope(self):
        staff_user = get_user_model().objects.create_user(
            username="marketing-oauth-start",
            password="test-password",
            is_staff=True,
        )
        self.client.force_login(staff_user)

        response = self.client.get(
            reverse(
                "analytics:google_marketing_connect",
                kwargs={"provider": "search_console"},
            )
        )

        self.assertEqual(response.status_code, 302)
        authorization = urlsplit(response.url)
        query = parse_qs(authorization.query)
        self.assertEqual(authorization.netloc, "accounts.google.com")
        self.assertIn(
            "https://www.googleapis.com/auth/webmasters.readonly",
            query["scope"][0].split(),
        )
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertTrue(query["code_challenge"][0])
        pending = self.client.session["analytics_google_marketing_oauth"]
        self.assertEqual(pending["provider"], "search_console")
        self.assertEqual(pending["state"], query["state"][0])
        self.assertTrue(pending["code_verifier"])
        self.assertNotIn("access-token-secret", response.url)

        ads_response = self.client.get(
            reverse(
                "analytics:google_marketing_connect",
                kwargs={"provider": "google_ads"},
            )
        )
        ads_scopes = parse_qs(urlsplit(ads_response.url).query)["scope"][0].split()
        self.assertIn("https://www.googleapis.com/auth/adwords", ads_scopes)
        self.assertNotIn(
            "https://www.googleapis.com/auth/webmasters.readonly",
            ads_scopes,
        )


class LocalSeoClassificationTests(TestCase):
    def test_existing_service_location_urls_are_classified(self):
        office = classify_service_location_page(
            "/services/office-cleaning-adelaide-norwood/?utm_source=test"
        )
        medical = classify_service_location_page(
            "https://ydcleaning.com.au/services/medical-cleaning-adelaide-north-adelaide/"
        )
        local_index = classify_service_location_page(
            "/local/adelaide/glenelg-5045/"
        )

        self.assertEqual(office["suburb"], "Norwood")
        self.assertEqual(office["service_type"], "Office cleaning")
        self.assertEqual(medical["suburb"], "North Adelaide")
        self.assertEqual(medical["service_type"], "Medical cleaning")
        self.assertEqual(local_index["suburb"], "Glenelg")
        self.assertEqual(local_index["service_type"], "Location overview")

    def test_unknown_or_nonlocal_pages_are_not_guessed(self):
        self.assertIsNone(
            classify_service_location_page("/services/office-cleaning/")
        )
        self.assertIsNone(
            classify_service_location_page(
                "/services/imaginary-cleaning-adelaide-norwood/"
            )
        )
        self.assertIsNone(
            classify_service_location_page("/contact/?suburb=Norwood")
        )
        self.assertEqual(
            normalize_page_path(
                "https://ydcleaning.com.au/services/office-cleaning-adelaide/"
                "?utm_campaign=local#quote"
            ),
            "/services/office-cleaning-adelaide/",
        )
        self.assertEqual(conversion_rate(0, 0), None)
        self.assertEqual(conversion_rate(1, 4), 25)

    def test_report_calculates_unique_metrics_search_console_and_opportunities(self):
        events = []
        visitor_id = 1
        session_id = 100
        office_page = "/services/office-cleaning-adelaide-norwood/"
        for _ in range(20):
            events.append(("PAGE_VIEW", office_page, visitor_id, session_id))
            visitor_id += 1
            session_id += 1
        events.append(("QUOTE_START", office_page, 1, 100))

        medical_page = "/services/medical-cleaning-adelaide-glenelg/"
        for _ in range(5):
            events.append(("PAGE_VIEW", medical_page, visitor_id, session_id))
            visitor_id += 1
            session_id += 1
        events.extend([
            ("QUOTE_START", medical_page, 21, 120),
            ("QUOTE_SUBMIT", medical_page, 21, 120),
            ("BOOKING_COMPLETE", medical_page, 21, 120),
        ])

        declining_page = "/services/commercial-cleaning-adelaide-adelaide-cbd/"
        for _ in range(5):
            events.append(("PAGE_VIEW", declining_page, visitor_id, session_id))
            visitor_id += 1
            session_id += 1
        previous_events = [
            ("PAGE_VIEW", declining_page, 500 + index, 600 + index)
            for index in range(20)
        ]
        search_console = {
            "status": "connected",
            "queries": [{
                "query": "office cleaning norwood",
                "clicks": 4,
                "impressions": 30,
                "ctr": 4 / 30,
                "position": 5.2,
            }],
            "landing_pages": [{
                "page": (
                    "https://ydcleaning.com.au"
                    "/services/medical-cleaning-adelaide-glenelg/"
                ),
                "clicks": 8,
                "impressions": 40,
                "ctr": 0.2,
                "position": 3.5,
            }],
        }

        report = build_local_seo_report(
            events,
            previous_events=previous_events,
            search_console_report=search_console,
        )
        pages = {row["path"]: row for row in report["pages"]}
        office = pages[office_page]
        medical = pages[medical_page]
        declining = pages[declining_page]

        self.assertEqual(office["page_views"], 20)
        self.assertEqual(office["visitors"], 20)
        self.assertEqual(office["sessions"], 20)
        self.assertEqual(office["quote_starts"], 1)
        self.assertEqual(office["quote_submissions"], 0)
        self.assertEqual(office["conversion_rate"], 0)
        self.assertTrue(office["high_traffic_low_conversion"])
        self.assertTrue(medical["high_traffic_low_conversion"] is False)
        self.assertEqual(medical["enquiries"], 2)
        self.assertEqual(medical["booking_conversions"], 1)
        self.assertEqual(medical["conversion_rate"], 20)
        self.assertEqual(medical["search_clicks"], 8)
        self.assertEqual(medical["search_impressions"], 40)
        self.assertEqual(medical["search_ctr_percent"], 20)
        self.assertEqual(declining["page_view_change_percent"], -75)
        self.assertTrue(declining["declining"])
        self.assertFalse(report["has_location_coordinates"])
        self.assertEqual(report["search_console_status"], "connected")
        self.assertIn(
            "Review the enquiry form",
            " ".join(
                row["recommendation"]
                for row in report["opportunities"]
            ),
        )

        suburbs = {row["suburb"]: row for row in report["suburbs"]}
        self.assertTrue(suburbs["Norwood"]["high_traffic"])
        self.assertTrue(suburbs["Glenelg"]["high_converting"])
        self.assertTrue(suburbs["Adelaide CBD"]["declining_pages"])
        self.assertTrue(
            next(
                row for row in report["services"]
                if row["service_type"] == "Office cleaning"
            )["sessions"] == 20
        )

    def test_missing_location_or_search_console_data_is_explicit(self):
        report = build_local_seo_report(
            [
                (
                    "PAGE_VIEW",
                    "/services/office-cleaning-adelaide-norwood/",
                    1,
                    10,
                ),
            ],
            search_console_report={"status": "not_configured"},
        )
        self.assertEqual(report["search_console_status"], "not_configured")
        self.assertEqual(report["pages"][0]["search_clicks"], None)
        self.assertTrue(report["pages"][0]["insufficient_data"])
        self.assertEqual(report["opportunities"][0]["opportunity"], "Insufficient data")


class LocalSeoExportTests(TestCase):
    def setUp(self):
        self.staff = get_user_model().objects.create_user(
            username="local-seo-export-staff",
            password="test-password",
            is_staff=True,
        )
        self.export_url = reverse("analytics:local_seo_export")

    def test_csv_export_is_staff_only_and_rejects_unknown_report_types(self):
        response = self.client.get(self.export_url, {"report": "suburbs"})
        self.assertEqual(response.status_code, 302)

        non_staff = get_user_model().objects.create_user(
            username="local-seo-export-nonstaff",
            password="test-password",
            is_staff=False,
        )
        self.client.force_login(non_staff)
        response = self.client.get(self.export_url, {"report": "suburbs"})
        self.assertEqual(response.status_code, 302)

        self.client.force_login(self.staff)
        response = self.client.get(
            self.export_url,
            {"report": "unknown"},
        )
        self.assertEqual(response.status_code, 400)

    def test_staff_can_export_report_csv_for_adelaide_period(self):
        self.client.force_login(self.staff)
        visitor = Visitor.objects.create()
        session = VisitorSession.objects.create(visitor=visitor)
        event = ActivityEvent.objects.create(
            visitor=visitor,
            session=session,
            event_type="PAGE_VIEW",
            page_url="/services/office-cleaning-adelaide-norwood/",
        )
        now = timezone.now()
        VisitorSession.objects.filter(pk=session.pk).update(
            started_at=now,
            last_activity=now,
        )
        ActivityEvent.objects.filter(pk=event.pk).update(created_at=now)

        with patch(
            "analytics.views.fetch_search_console_report",
            return_value={"status": "not_configured"},
        ):
            response = self.client.get(
                self.export_url,
                {"report": "pages", "period": "today"},
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("attachment; filename=", response["Content-Disposition"])
        content = response.content.decode("utf-8-sig")
        self.assertIn("service_type", content)
        self.assertIn("/services/office-cleaning-adelaide-norwood", content)
        self.assertIn("Norwood", content)
        self.assertIn("Office cleaning", content)

@override_settings(
    GOOGLE_MARKETING_CLIENT_ID="test-client-id",
    GOOGLE_MARKETING_CLIENT_SECRET="test-client-secret",
    GOOGLE_MARKETING_REDIRECT_URI=(
        "https://ydcleaning.example/analytics/integrations/google/callback/"
    ),
    GOOGLE_SEARCH_CONSOLE_SITE_URL="sc-domain:ydcleaning.com.au",
    GOOGLE_ADS_CUSTOMER_ID="123-456-7890",
    GOOGLE_ADS_LOGIN_CUSTOMER_ID="",
    GOOGLE_ADS_DEVELOPER_TOKEN="test-developer-token",
    GOOGLE_ADS_API_VERSION="v26",
    GOOGLE_MARKETING_API_CACHE_SECONDS=900,
)
class GoogleMarketingIntegrationRemainderTests(TestCase):
    def setUp(self):
        self.encryption_key = Fernet.generate_key().decode("ascii")
        self.settings_override = override_settings(
            GOOGLE_MARKETING_TOKEN_ENCRYPTION_KEY=self.encryption_key
        )
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        cache.clear()
        self.addCleanup(cache.clear)

    def make_credentials(self, provider="search_console", expiry=None):
        return Credentials(
            token="access-token-secret",
            refresh_token="refresh-token-secret",
            token_uri="https://oauth2.googleapis.com/token",
            client_id="test-client-id",
            client_secret="test-client-secret",
            scopes=PROVIDER_SCOPES[provider],
            expiry=expiry or datetime(2099, 1, 1),
        )

    def connect_provider(self, provider="search_console", credentials=None):
        credentials = credentials or self.make_credentials(provider)
        save_provider_credentials(provider, credentials)
        return GoogleMarketingCredential.objects.get(provider=provider)

    def test_oauth_connection_requires_staff_and_configuration(self):
        url = reverse(
            "analytics:google_marketing_connect",
            kwargs={"provider": "google_ads"},
        )
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)

        staff_user = get_user_model().objects.create_user(
            username="marketing-oauth-config",
            password="test-password",
            is_staff=True,
        )
        self.client.force_login(staff_user)
        with override_settings(GOOGLE_MARKETING_CLIENT_ID=""):
            response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/analytics/dashboard/", response.url)
        self.assertFalse(GoogleMarketingCredential.objects.exists())

    def test_oauth_callback_rejects_mismatched_state(self):
        staff_user = get_user_model().objects.create_user(
            username="marketing-oauth-state",
            password="test-password",
            is_staff=True,
        )
        self.client.force_login(staff_user)
        session = self.client.session
        session["analytics_google_marketing_oauth"] = {
            "provider": "search_console",
            "state": "expected-state",
            "code_verifier": "verifier",
        }
        session.save()

        response = self.client.get(
            reverse("analytics:google_marketing_callback"),
            {"state": "wrong-state", "code": "authorization-code"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(GoogleMarketingCredential.objects.exists())
        self.assertNotIn("analytics_google_marketing_oauth", self.client.session)

    def test_oauth_denial_is_handled_without_saving_credentials(self):
        staff_user = get_user_model().objects.create_user(
            username="marketing-oauth-denied",
            password="test-password",
            is_staff=True,
        )
        self.client.force_login(staff_user)
        session = self.client.session
        session["analytics_google_marketing_oauth"] = {
            "provider": "google_ads",
            "state": "expected-state",
            "code_verifier": "verifier",
        }
        session.save()

        response = self.client.get(
            reverse("analytics:google_marketing_callback"),
            {"state": "expected-state", "error": "access_denied"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertFalse(GoogleMarketingCredential.objects.exists())

    def test_oauth_callback_saves_credentials_without_exposing_them(self):
        staff_user = get_user_model().objects.create_user(
            username="marketing-oauth-callback",
            password="test-password",
            is_staff=True,
        )
        self.client.force_login(staff_user)
        session = self.client.session
        session["analytics_google_marketing_oauth"] = {
            "provider": "search_console",
            "state": "expected-state",
            "code_verifier": "verifier",
        }
        session.save()
        flow = MagicMock()
        flow.credentials = self.make_credentials()

        with patch(
            "analytics.marketing_views.create_oauth_flow",
            return_value=flow,
        ):
            response = self.client.get(
                reverse("analytics:google_marketing_callback"),
                {"state": "expected-state", "code": "authorization-code"},
            )

        self.assertEqual(response.status_code, 302)
        flow.fetch_token.assert_called_once()
        stored = GoogleMarketingCredential.objects.get(provider="search_console")
        self.assertNotIn("access-token-secret", stored.encrypted_credentials)

    def test_missing_credentials_are_reported_without_api_calls(self):
        with override_settings(GOOGLE_MARKETING_CLIENT_ID=""):
            with patch("analytics.google_marketing.build") as build:
                report = fetch_search_console_report(
                    date(2026, 12, 1),
                    date(2026, 12, 7),
                )

        self.assertEqual(report["status"], "not_configured")
        self.assertIn("GOOGLE_MARKETING_CLIENT_ID", report["missing_settings"])
        build.assert_not_called()

    def test_expired_authorization_is_reported_as_reconnect_required(self):
        credentials = self.make_credentials(
            expiry=datetime(2000, 1, 1),
        )
        self.connect_provider(credentials=credentials)

        with patch(
            "analytics.google_marketing.Credentials.refresh",
            side_effect=RefreshError("expired"),
        ), patch("analytics.google_marketing.build") as build:
            report = fetch_search_console_report(
                date(2026, 12, 1),
                date(2026, 12, 7),
            )

        self.assertEqual(report["status"], "reauth_required")
        build.assert_not_called()

    def test_search_console_report_uses_date_range_and_caches_results(self):
        self.connect_provider()
        service = MagicMock()
        query_request = service.searchanalytics.return_value.query.return_value
        query_request.execute.side_effect = [
            {"rows": [{
                "clicks": 10,
                "impressions": 80,
                "ctr": 0.125,
                "position": 3.5,
            }]},
            {"rows": [{
                "keys": ["office cleaning"],
                "clicks": 7,
                "impressions": 40,
                "ctr": 0.175,
                "position": 2.5,
            }]},
            {"rows": []},
            {"rows": [{"keys": ["MOBILE"], "clicks": 8, "impressions": 60}]},
            {"rows": [{"keys": ["AUS"], "clicks": 9, "impressions": 70}]},
        ]
        start_date = date(2026, 12, 1)
        end_date = date(2026, 12, 7)

        with patch("analytics.google_marketing.build", return_value=service):
            report = fetch_search_console_report(start_date, end_date)
            cached_report = fetch_search_console_report(start_date, end_date)

        self.assertEqual(report["status"], "connected")
        self.assertEqual(report["clicks"], 10)
        self.assertEqual(report["ctr_percent"], 12.5)
        self.assertEqual(report["average_position"], 3.5)
        self.assertEqual(report["queries"][0]["query"], "office cleaning")
        self.assertEqual(report["date_range"]["start"], "2026-12-01")
        self.assertEqual(report, cached_report)
        self.assertEqual(query_request.execute.call_count, 5)
        first_request_body = (
            service.searchanalytics.return_value.query.call_args_list[0]
            .kwargs["body"]
        )
        self.assertEqual(first_request_body["startDate"], "2026-12-01")
        self.assertEqual(first_request_body["endDate"], "2026-12-07")

    def test_ads_report_uses_read_only_search_stream_and_calculates_platform_metrics(self):
        self.connect_provider("google_ads", self.make_credentials("google_ads"))
        response = MagicMock()
        response.json.return_value = [{
            "results": [{
                "campaign": {"id": "42", "name": "Adelaide Search"},
                "customer": {"currencyCode": "AUD"},
                "segments": {"date": "2026-12-02"},
                "metrics": {
                    "impressions": "100",
                    "clicks": "10",
                    "costMicros": "15000000",
                    "conversions": "2",
                    "conversionsValue": "50",
                },
            }],
        }]
        start_date = date(2026, 12, 1)
        end_date = date(2026, 12, 7)

        with patch(
            "analytics.google_marketing.requests.post",
            return_value=response,
        ) as post:
            report = fetch_google_ads_report(start_date, end_date)

        self.assertEqual(report["status"], "connected")
        self.assertEqual(report["currency_code"], "AUD")
        self.assertEqual(report["metrics"]["cost"], 15)
        self.assertEqual(report["metrics"]["cpc"], 1.5)
        self.assertEqual(report["metrics"]["cost_per_conversion"], 7.5)
        self.assertAlmostEqual(report["metrics"]["roas"], 50 / 15)
        self.assertIsNone(report["metrics"]["cost_per_enquiry"])
        self.assertEqual(report["campaigns"][0]["campaign_name"], "Adelaide Search")
        self.assertEqual(report["daily_trend"][0]["date"], "2026-12-02")
        request_url = post.call_args.args[0]
        self.assertTrue(request_url.endswith("googleAds:searchStream"))
        self.assertNotIn("mutate", request_url)
        self.assertIn(
            "segments.date BETWEEN '2026-12-01' AND '2026-12-07'",
            post.call_args.kwargs["json"]["query"],
        )
        self.assertEqual(
            calculate_ads_metrics([])["cost_per_conversion"],
            None,
        )

    def test_google_ads_api_errors_are_graceful_and_not_cached_for_long(self):
        self.connect_provider("google_ads", self.make_credentials("google_ads"))
        response = MagicMock()
        response.raise_for_status.side_effect = requests.HTTPError(
            "forbidden",
            response=SimpleNamespace(status_code=403),
        )

        with patch(
            "analytics.google_marketing.requests.post",
            return_value=response,
        ):
            report = fetch_google_ads_report(
                date(2026, 12, 1),
                date(2026, 12, 7),
            )

        self.assertEqual(report["status"], "access_denied")
        self.assertIn("denied access", report["message"])

    def test_dashboard_uses_adelaide_date_filters_and_survives_provider_errors(self):
        staff_user = get_user_model().objects.create_user(
            username="marketing-dashboard-date",
            password="test-password",
            is_staff=True,
        )
        self.client.force_login(staff_user)
        report_now = datetime(2026, 12, 13, 12, 0, tzinfo=ZoneInfo("Australia/Adelaide"))

        with patch("analytics.views.timezone.now", return_value=report_now), patch(
            "analytics.views.fetch_search_console_report",
            return_value={"status": "api_error", "message": "Unavailable"},
        ) as search_report, patch(
            "analytics.views.fetch_google_ads_report",
            return_value={"status": "api_error", "message": "Unavailable"},
        ) as ads_report:
            response = self.client.get(
                reverse("analytics:dashboard"),
                {
                    "period": "custom",
                    "start_date": "2026-12-11",
                    "end_date": "2026-12-12",
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            search_report.call_args.args,
            (date(2026, 12, 11), date(2026, 12, 12)),
        )
        self.assertEqual(
            ads_report.call_args.args,
            (date(2026, 12, 11), date(2026, 12, 12)),
        )
        self.assertEqual(response.context["marketing_roi"]["status"], "api_error")

    def test_dashboard_renders_connected_provider_reports(self):
        staff_user = get_user_model().objects.create_user(
            username="marketing-dashboard-connected",
            password="test-password",
            is_staff=True,
        )
        self.client.force_login(staff_user)
        search_report = {
            "status": "connected",
            "message": "Search Console metrics returned by Google.",
            "clicks": 9,
            "impressions": 70,
            "ctr_percent": 12.86,
            "average_position": 3.2,
            "queries": [{"query": "office cleaning", "clicks": 9, "impressions": 70, "ctr": 0.12, "position": 3.2}],
            "landing_pages": [{"page": "https://ydcleaning.com.au/office/", "clicks": 9, "impressions": 70, "ctr": 0.12, "position": 3.2}],
            "devices": [{"device": "MOBILE", "clicks": 9, "impressions": 70, "ctr": 0.12, "position": 3.2}],
            "countries": [{"country": "AUS", "clicks": 9, "impressions": 70, "ctr": 0.12, "position": 3.2}],
            "date_range": {"start": "2026-12-01", "end": "2026-12-07"},
        }
        ads_report = {
            "status": "connected",
            "message": "Google Ads API metrics; conversions and value are platform-reported.",
            "currency_code": "AUD",
            "metrics": {
                "cost": 15,
                "clicks": 10,
                "impressions": 100,
                "conversions": 2,
                "conversion_value": 50,
                "cpc": 1.5,
                "cost_per_conversion": 7.5,
                "conversion_rate_percent": 20,
                "roas": 3.33,
            },
            "campaigns": [{
                "campaign_name": "Adelaide Search",
                "impressions": 100,
                "clicks": 10,
                "cost": 15,
                "cpc": 1.5,
                "conversions": 2,
                "conversion_value": 50,
            }],
            "daily_trend": [{
                "date": "2026-12-02",
                "impressions": 100,
                "clicks": 10,
                "cost": 15,
                "cost_height": 100,
                "conversions": 2,
                "conversion_value": 50,
                "currency_code": "AUD",
            }],
            "date_range": {"start": "2026-12-01", "end": "2026-12-07"},
        }

        with patch(
            "analytics.views.fetch_search_console_report",
            return_value=search_report,
        ), patch(
            "analytics.views.fetch_google_ads_report",
            return_value=ads_report,
        ):
            response = self.client.get(reverse("analytics:dashboard"))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "office cleaning")
        self.assertContains(response, "Adelaide Search")
        self.assertContains(response, "2026-12-02")
        self.assertEqual(response.context["marketing_roi"]["status"], "platform_reported")

    def test_non_staff_cannot_start_marketing_oauth(self):
        user = get_user_model().objects.create_user(
            username="marketing-oauth-nonstaff",
            password="test-password",
            is_staff=False,
        )
        self.client.force_login(user)

        response = self.client.get(
            reverse(
                "analytics:google_marketing_connect",
                kwargs={"provider": "search_console"},
            )
        )

        self.assertEqual(response.status_code, 302)
