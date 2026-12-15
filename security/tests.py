from django.contrib.auth import get_user_model
from django.contrib.auth import authenticate
from django.conf import settings
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import LoginAttemptState
from .services import (
    LOGIN_LOCKOUT_DURATION,
    LOGIN_LOCKOUT_THRESHOLD,
    identifier_digest,
    record_failed_login,
)


@override_settings(LOGIN_LOCKOUT_ENABLED=True)
class PortalLoginLockoutTests(TestCase):
    def setUp(self):
        self.login_identifier = "lockout-customer@example.com"
        self.user = get_user_model().objects.create_user(
            username=self.login_identifier,
            email=self.login_identifier,
            password="Secure-test-password-2026",
        )

    def submit_invalid_login(self, url):
        return self.client.post(
            url,
            {
                "username": self.login_identifier,
                "password": "incorrect-password",
            },
        )

    def test_all_login_portals_warn_and_lock_after_ten_failures(self):
        login_urls = (
            reverse("portal_login"),
            reverse("employee_login"),
            reverse("dashboard_login"),
            "/admin/login/",
        )

        for attempt in range(1, LOGIN_LOCKOUT_THRESHOLD + 1):
            response = self.submit_invalid_login(
                login_urls[(attempt - 1) % len(login_urls)]
            )
            self.assertEqual(response.status_code, 200)
            if attempt < LOGIN_LOCKOUT_THRESHOLD:
                remaining = LOGIN_LOCKOUT_THRESHOLD - attempt
                attempt_word = "attempt remains" if remaining == 1 else "attempts remain"
                self.assertContains(
                    response,
                    f"{remaining} {attempt_word}",
                )
            else:
                self.assertContains(response, "temporarily unavailable")

        state = LoginAttemptState.objects.get(
            identifier_hash=identifier_digest(self.login_identifier)
        )
        self.assertEqual(state.failure_count, LOGIN_LOCKOUT_THRESHOLD)
        locked_until = state.locked_until
        self.assertIsNotNone(locked_until)
        if locked_until is not None:
            self.assertGreater(locked_until, timezone.now())
            self.assertLessEqual(
                locked_until,
                timezone.now() + LOGIN_LOCKOUT_DURATION,
            )

        response = self.submit_invalid_login(reverse("dashboard_login"))
        self.assertContains(response, "temporarily unavailable")
        self.assertEqual(
            LoginAttemptState.objects.get(pk=state.pk).failure_count,
            LOGIN_LOCKOUT_THRESHOLD,
        )

    def test_dashboard_user_management_can_clear_a_verified_users_lock(self):
        admin = get_user_model().objects.create_superuser(
            username="lockout-manager",
            email="lockout-manager@example.com",
            password="Secure-admin-password-2026",
        )
        for _ in range(LOGIN_LOCKOUT_THRESHOLD):
            self.submit_invalid_login(reverse("portal_login"))

        state = LoginAttemptState.objects.get(
            identifier_hash=identifier_digest(self.login_identifier)
        )
        self.client.force_login(admin)

        response = self.client.get(reverse("security_user_list"))
        self.assertContains(response, "10 failed attempts")
        self.assertContains(response, "Unlock login")

        response = self.client.post(
            reverse(
                "security_user_access_action",
                args=(self.user.pk, "clear-lock"),
            )
        )
        self.assertRedirects(response, reverse("security_user_list"))
        self.assertFalse(
            LoginAttemptState.objects.filter(pk=state.pk).exists()
        )

    def test_each_login_portal_renders_an_accessible_password_toggle(self):
        login_urls = (
            reverse("dashboard_login"),
            reverse("portal_login"),
            reverse("employee_login"),
            "/admin/login/",
        )

        for url in login_urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'aria-label="Show password"')
                self.assertContains(response, "password-visibility.js")

    def test_creating_an_account_clears_a_lock_for_an_unknown_identifier(self):
        identifier = "future-admin@example.com"
        for _ in range(LOGIN_LOCKOUT_THRESHOLD):
            record_failed_login(identifier)

        user = get_user_model().objects.create_user(
            username=identifier,
            email=identifier,
            password="Secure-test-password-2026",
        )

        self.assertFalse(
            LoginAttemptState.objects.filter(
                identifier_hash=identifier_digest(user.get_username())
            ).exists()
        )


@override_settings(LOGIN_LOCKOUT_ENABLED=False)
class PortalLoginLockoutPausedTests(TestCase):
    def setUp(self):
        self.login_identifier = "unlocked-customer@example.com"
        self.user = get_user_model().objects.create_user(
            username=self.login_identifier,
            email=self.login_identifier,
            password="Secure-test-password-2026",
        )

    def test_failed_attempts_do_not_lock_any_login_portal(self):
        login_urls = (
            reverse("portal_login"),
            reverse("employee_login"),
            reverse("dashboard_login"),
            "/admin/login/",
        )

        for attempt in range(LOGIN_LOCKOUT_THRESHOLD + 1):
            response = self.client.post(
                login_urls[attempt % len(login_urls)],
                {
                    "username": self.login_identifier,
                    "password": "incorrect-password",
                },
            )
            self.assertContains(response, "Invalid username or password.")
            form_errors = str(response.context["form"].errors)
            self.assertNotIn("temporarily unavailable", form_errors)
            self.assertNotIn("before sign-in is", form_errors)

        self.assertFalse(
            LoginAttemptState.objects.filter(
                identifier_hash=identifier_digest(self.login_identifier)
            ).exists()
        )
        self.assertEqual(
            authenticate(
                username=self.login_identifier,
                password="Secure-test-password-2026",
            ),
            self.user,
        )


class PublicEmailVerificationScopeTests(TestCase):
    def test_public_email_otp_middleware_is_not_enabled(self):
        self.assertNotIn(
            "security.middleware.PublicEmailVerificationMiddleware",
            settings.MIDDLEWARE,
        )

    def test_public_email_otp_script_is_not_loaded_on_website_pages(self):
        response = self.client.get("/", HTTP_HOST="localhost")

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "public-email-verification.js")

    def test_public_email_forms_are_not_blocked_by_email_otp(self):
        response = self.client.post(
            "/newsletter/subscribe/",
            {"email": "subscriber@example.com"},
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
            HTTP_HOST="localhost",
        )

        self.assertNotEqual(response.status_code, 403)
        if response.headers.get("Content-Type", "").startswith("application/json"):
            self.assertNotIn("requires_email_verification", response.json())
