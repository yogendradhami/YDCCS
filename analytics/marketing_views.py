import hmac
import logging

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.http import require_GET
from oauthlib.oauth2.rfc6749.errors import OAuth2Error
import requests

from .google_marketing import (
    GoogleMarketingIntegrationError,
    create_oauth_flow,
    create_pkce_pair,
    save_provider_credentials,
)

logger = logging.getLogger(__name__)
OAUTH_SESSION_KEY = "analytics_google_marketing_oauth"


def _dashboard_url():
    return f"{reverse('analytics:dashboard')}#marketing"


@require_GET
@staff_member_required
def google_marketing_connect(request, provider):
    try:
        flow = create_oauth_flow(provider)
        verifier, challenge = create_pkce_pair()
        authorization_url, state = flow.authorization_url(
            access_type="offline",
            prompt="consent",
            include_granted_scopes="false",
            code_challenge=challenge,
            code_challenge_method="S256",
        )
    except GoogleMarketingIntegrationError as exc:
        messages.error(request, exc.user_message)
        return redirect(_dashboard_url())
    except (OAuth2Error, ValueError) as exc:
        logger.warning(
            "Google marketing OAuth setup failed.",
            extra={"provider": provider, "error_type": type(exc).__name__},
        )
        messages.error(
            request,
            "Google authorization could not be started. Check the integration settings.",
        )
        return redirect(_dashboard_url())
    request.session[OAUTH_SESSION_KEY] = {
        "provider": provider,
        "state": state,
        "code_verifier": verifier,
    }
    request.session.save()
    return redirect(authorization_url)


@require_GET
@staff_member_required
def google_marketing_callback(request):
    pending = request.session.pop(OAUTH_SESSION_KEY, None)
    returned_state = request.GET.get("state", "")
    if (
        not isinstance(pending, dict)
        or pending.get("provider") not in {"search_console", "google_ads"}
        or not pending.get("state")
        or not pending.get("code_verifier")
        or not returned_state
        or not hmac.compare_digest(str(pending.get("state", "")), returned_state)
    ):
        messages.error(
            request,
            "Google authorization could not be verified. Start the connection again.",
        )
        return redirect(_dashboard_url())

    if request.GET.get("error"):
        messages.error(request, "Google authorization was not completed.")
        return redirect(_dashboard_url())

    provider = pending["provider"]
    try:
        flow = create_oauth_flow(provider, state=pending["state"])
        flow.fetch_token(
            authorization_response=request.build_absolute_uri(),
            code_verifier=pending["code_verifier"],
        )
        save_provider_credentials(provider, flow.credentials)
    except GoogleMarketingIntegrationError as exc:
        messages.error(request, exc.user_message)
        return redirect(_dashboard_url())
    except (OAuth2Error, requests.RequestException, ValueError):
        logger.warning(
            "Google marketing OAuth callback failed.",
            extra={"provider": provider},
        )
        messages.error(
            request,
            "Google could not complete authorization. Check the connection and try again.",
        )
        return redirect(_dashboard_url())

    messages.success(request, "Google read-only marketing reports are connected.")
    return redirect(_dashboard_url())
