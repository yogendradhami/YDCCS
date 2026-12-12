import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import ActivityEvent, SearchEvent, Visitor, VisitorSession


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
        self.assertEqual(response.cookies["yd_visitor_id"].value, str(session.visitor.visitor_id))
        self.assertEqual(response.cookies["yd_session_id"].value, str(session.session_id))

    def test_same_site_referrer_is_not_saved_as_acquisition_source(self):
        response = self.post_event({
            "event_type": "PAGE_VIEW",
            "page_url": "/about/",
            "referrer": "https://www.ydcleaning.com.au/services/",
        })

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
