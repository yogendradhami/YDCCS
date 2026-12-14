import base64
import hashlib
import json
import logging
import re
import secrets
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.core.cache import cache
from google.auth.exceptions import GoogleAuthError, RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from httplib2 import HttpLib2Error
import requests

from .models import GoogleMarketingCredential

logger = logging.getLogger(__name__)

PROVIDER_SCOPES = {
    "search_console": ("https://www.googleapis.com/auth/webmasters.readonly",),
    "google_ads": ("https://www.googleapis.com/auth/adwords",),
}
PROVIDER_NAMES = {
    "search_console": "Google Search Console",
    "google_ads": "Google Ads",
}
GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_ADS_CUSTOMER_ID_PATTERN = re.compile(r"\d{10}\Z")
GOOGLE_ADS_VERSION_PATTERN = re.compile(r"v\d{1,3}\Z")
REPORT_ROW_LIMIT = 1000
GOOGLE_ADS_ROW_LIMIT = 10000


class GoogleMarketingIntegrationError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.user_message = message


def _known_provider(provider):
    if provider not in PROVIDER_SCOPES:
        raise GoogleMarketingIntegrationError(
            "invalid_provider",
            "Unknown Google marketing provider.",
        )
    return provider


def provider_missing_configuration(provider):
    _known_provider(provider)
    missing = []
    for setting_name in (
        "GOOGLE_MARKETING_CLIENT_ID",
        "GOOGLE_MARKETING_CLIENT_SECRET",
        "GOOGLE_MARKETING_REDIRECT_URI",
        "GOOGLE_MARKETING_TOKEN_ENCRYPTION_KEY",
    ):
        if not getattr(settings, setting_name, ""):
            missing.append(setting_name)

    redirect_uri = getattr(settings, "GOOGLE_MARKETING_REDIRECT_URI", "")
    if redirect_uri and not _valid_oauth_redirect_uri(redirect_uri):
        missing.append(
            "GOOGLE_MARKETING_REDIRECT_URI (HTTPS required except localhost)"
        )

    encryption_key = getattr(
        settings,
        "GOOGLE_MARKETING_TOKEN_ENCRYPTION_KEY",
        "",
    )
    if encryption_key:
        try:
            Fernet(encryption_key.encode("ascii"))
        except (ValueError, UnicodeEncodeError):
            missing.append("GOOGLE_MARKETING_TOKEN_ENCRYPTION_KEY (invalid Fernet key)")

    if provider == "search_console":
        if not getattr(settings, "GOOGLE_SEARCH_CONSOLE_SITE_URL", ""):
            missing.append("GOOGLE_SEARCH_CONSOLE_SITE_URL")
    else:
        if not getattr(settings, "GOOGLE_ADS_DEVELOPER_TOKEN", ""):
            missing.append("GOOGLE_ADS_DEVELOPER_TOKEN")
        if not _valid_ads_customer_id(
            getattr(settings, "GOOGLE_ADS_CUSTOMER_ID", "")
        ):
            missing.append("GOOGLE_ADS_CUSTOMER_ID")
        if not GOOGLE_ADS_VERSION_PATTERN.fullmatch(
            getattr(settings, "GOOGLE_ADS_API_VERSION", "")
        ):
            missing.append("GOOGLE_ADS_API_VERSION")
    return missing


def _valid_oauth_redirect_uri(value):
    try:
        parsed = urlsplit(value)
        hostname = (parsed.hostname or "").casefold()
        has_credentials = parsed.username is not None or parsed.password is not None
    except ValueError:
        return False
    if not hostname or has_credentials or parsed.query or parsed.fragment:
        return False
    if parsed.scheme == "https":
        return True
    return parsed.scheme == "http" and hostname in {
        "localhost",
        "127.0.0.1",
        "::1",
    }


def provider_status(provider):
    _known_provider(provider)
    missing = provider_missing_configuration(provider)
    if missing:
        return {
            "status": "not_configured",
            "message": "Optional integration settings are incomplete.",
            "missing_settings": missing,
        }
    if not GoogleMarketingCredential.objects.filter(provider=provider).exists():
        return {
            "status": "not_connected",
            "message": "Connect a Google account to enable reporting.",
            "missing_settings": [],
        }
    connection = GoogleMarketingCredential.objects.get(provider=provider)
    return {
        "status": "connected",
        "message": "Connected; report data is read-only.",
        "updated_at": connection.updated_at,
        "missing_settings": [],
    }


def _valid_ads_customer_id(value):
    return bool(
        GOOGLE_ADS_CUSTOMER_ID_PATTERN.fullmatch(
            str(value or "").replace("-", "")
        )
    )


def _get_fernet():
    key = getattr(settings, "GOOGLE_MARKETING_TOKEN_ENCRYPTION_KEY", "")
    if not key:
        raise GoogleMarketingIntegrationError(
            "not_configured",
            "Google marketing token encryption is not configured.",
        )
    try:
        return Fernet(key.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as exc:
        raise GoogleMarketingIntegrationError(
            "invalid_encryption_key",
            "The Google marketing token encryption key is invalid.",
        ) from exc


def encrypt_credentials(credentials):
    payload = credentials.to_json()
    return _get_fernet().encrypt(payload.encode("utf-8")).decode("ascii")


def decrypt_credentials(encrypted_credentials):
    try:
        payload = _get_fernet().decrypt(
            encrypted_credentials.encode("ascii")
        ).decode("utf-8")
        value = json.loads(payload)
        if not isinstance(value, dict):
            raise ValueError("Invalid credential payload.")
        return value
    except (InvalidToken, UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        raise GoogleMarketingIntegrationError(
            "reauth_required",
            "Stored Google authorization is unreadable. Reconnect the provider.",
        ) from exc


def create_oauth_flow(provider, state=None):
    _known_provider(provider)
    missing = provider_missing_configuration(provider)
    if missing:
        raise GoogleMarketingIntegrationError(
            "not_configured",
            "Optional integration settings are incomplete.",
        )
    flow = Flow.from_client_config(
        {
            "web": {
                "client_id": settings.GOOGLE_MARKETING_CLIENT_ID,
                "client_secret": settings.GOOGLE_MARKETING_CLIENT_SECRET,
                "auth_uri": GOOGLE_AUTH_ENDPOINT,
                "token_uri": GOOGLE_TOKEN_ENDPOINT,
                "redirect_uris": [settings.GOOGLE_MARKETING_REDIRECT_URI],
            }
        },
        scopes=PROVIDER_SCOPES[provider],
        state=state,
        autogenerate_code_verifier=False,
    )
    flow.redirect_uri = settings.GOOGLE_MARKETING_REDIRECT_URI
    return flow


def create_pkce_pair():
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def save_provider_credentials(provider, credentials):
    _known_provider(provider)
    if not credentials.has_scopes(PROVIDER_SCOPES[provider]):
        raise GoogleMarketingIntegrationError(
            "missing_scope",
            "Google did not grant the required read-only reporting permission.",
        )
    encrypted = encrypt_credentials(credentials)
    GoogleMarketingCredential.objects.update_or_create(
        provider=provider,
        defaults={"encrypted_credentials": encrypted},
    )


def _load_provider_credentials(provider):
    _known_provider(provider)
    missing = provider_missing_configuration(provider)
    if missing:
        raise GoogleMarketingIntegrationError(
            "not_configured",
            "Optional integration settings are incomplete.",
        )
    try:
        connection = GoogleMarketingCredential.objects.get(provider=provider)
    except GoogleMarketingCredential.DoesNotExist as exc:
        raise GoogleMarketingIntegrationError(
            "not_connected",
            "Connect a Google account to enable reporting.",
        ) from exc

    info = decrypt_credentials(connection.encrypted_credentials)
    try:
        credentials = Credentials.from_authorized_user_info(
            info,
            scopes=PROVIDER_SCOPES[provider],
        )
    except (TypeError, ValueError) as exc:
        raise GoogleMarketingIntegrationError(
            "reauth_required",
            "Stored Google authorization is invalid. Reconnect the provider.",
        ) from exc

    if not credentials.has_scopes(PROVIDER_SCOPES[provider]):
        raise GoogleMarketingIntegrationError(
            "reauth_required",
            "Google reporting permission has expired. Reconnect the provider.",
        )
    if credentials.expired or not credentials.token:
        if not credentials.refresh_token:
            raise GoogleMarketingIntegrationError(
                "reauth_required",
                "Google authorization expired. Reconnect the provider.",
            )
        try:
            credentials.refresh(Request())
        except RefreshError as exc:
            raise GoogleMarketingIntegrationError(
                "reauth_required",
                "Google authorization expired or was revoked. Reconnect the provider.",
            ) from exc
        _persist_refreshed_credentials(connection, credentials)
    return connection, credentials


def _persist_refreshed_credentials(connection, credentials):
    connection.encrypted_credentials = encrypt_credentials(credentials)
    connection.save(update_fields=("encrypted_credentials", "updated_at"))


def _credentials_changed(credentials, connection):
    stored = decrypt_credentials(connection.encrypted_credentials)
    return (
        credentials.token != stored.get("token")
        or credentials.refresh_token != stored.get("refresh_token")
    )


def _cache_key(provider, connection, start_date, end_date):
    material = "|".join((
        provider,
        str(connection.pk),
        connection.updated_at.isoformat(),
        start_date.isoformat(),
        end_date.isoformat(),
        str(getattr(settings, "GOOGLE_SEARCH_CONSOLE_SITE_URL", "")),
        str(getattr(settings, "GOOGLE_ADS_CUSTOMER_ID", "")),
        str(getattr(settings, "GOOGLE_ADS_API_VERSION", "")),
    ))
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
    return f"analytics:google-marketing:{provider}:{digest}"


def _http_failure(provider, status_code):
    logger.warning(
        "Google marketing report request failed.",
        extra={"provider": provider, "http_status": status_code},
    )
    if status_code == 401:
        return {
            "status": "reauth_required",
            "message": "Google authorization expired or was revoked. Reconnect the provider.",
        }
    if status_code == 403:
        return {
            "status": "access_denied",
            "message": "Google denied access. Check account access and API configuration.",
        }
    return {
        "status": "api_error",
        "message": "Google could not return this report. Try again later.",
    }


def _integration_failure(provider, exc):
    if isinstance(exc, GoogleMarketingIntegrationError):
        return {"status": exc.status, "message": exc.user_message}
    if isinstance(exc, HttpError):
        return _http_failure(provider, exc.resp.status)
    if isinstance(exc, requests.HTTPError):
        status_code = exc.response.status_code if exc.response else None
        return _http_failure(provider, status_code)
    if isinstance(exc, RefreshError):
        return {
            "status": "reauth_required",
            "message": "Google authorization expired or was revoked. Reconnect the provider.",
        }
    logger.warning(
        "Google marketing provider request could not be completed.",
        extra={"provider": provider, "error_type": type(exc).__name__},
    )
    return {
        "status": "api_error",
        "message": "Google could not return this report. Check integration settings.",
    }


def _report_cache_get(provider, connection, start_date, end_date):
    key = _cache_key(provider, connection, start_date, end_date)
    try:
        return key, cache.get(key)
    except Exception as exc:
        logger.warning(
            "Google marketing report cache read failed.",
            extra={"provider": provider, "error_type": type(exc).__name__},
        )
        return key, None


def _report_cache_set(key, report, failed=False):
    ttl = 60 if failed else getattr(
        settings,
        "GOOGLE_MARKETING_API_CACHE_SECONDS",
        900,
    )
    try:
        cache.set(key, report, ttl)
    except Exception as exc:
        logger.warning(
            "Google marketing report cache write failed.",
            extra={"error_type": type(exc).__name__},
        )


def fetch_search_console_report(start_date, end_date):
    """Fetch read-only Search Console metrics for a bounded date range."""
    provider = "search_console"
    missing = provider_missing_configuration(provider)
    if missing:
        return {
            "status": "not_configured",
            "message": "Optional integration settings are incomplete.",
            "missing_settings": missing,
        }
    try:
        connection = GoogleMarketingCredential.objects.get(provider=provider)
    except GoogleMarketingCredential.DoesNotExist:
        return {
            "status": "not_connected",
            "message": "Connect a Google account to enable reporting.",
            "missing_settings": [],
        }

    key, cached = _report_cache_get(provider, connection, start_date, end_date)
    if cached is not None:
        return cached

    try:
        connection, credentials = _load_provider_credentials(provider)
        key, cached = _report_cache_get(
            provider,
            connection,
            start_date,
            end_date,
        )
        if cached is not None:
            return cached
        service = build(
            "searchconsole",
            "v1",
            credentials=credentials,
            cache_discovery=False,
        )
        site_url = settings.GOOGLE_SEARCH_CONSOLE_SITE_URL

        def query(dimensions=()):
            body = {
                "startDate": start_date.isoformat(),
                "endDate": end_date.isoformat(),
                "rowLimit": REPORT_ROW_LIMIT,
            }
            if dimensions:
                body["dimensions"] = list(dimensions)
            result = (
                service.searchanalytics()
                .query(siteUrl=site_url, body=body)
                .execute()
            )
            if not isinstance(result, dict):
                raise ValueError("Invalid Search Console response.")
            rows = result.get("rows", [])
            if not isinstance(rows, list) or any(
                not isinstance(row, dict) for row in rows
            ):
                raise ValueError("Invalid Search Console rows.")
            return rows

        summary_rows = query()
        summary = summary_rows[0] if summary_rows else {}

        def dimension_rows(dimension, key_name):
            rows = query((dimension,))
            result = []
            for row in rows:
                keys = row.get("keys")
                key_value = keys[0] if isinstance(keys, list) and keys else ""
                result.append({
                    key_name: str(key_value)[:1000],
                    "clicks": row.get("clicks", 0),
                    "impressions": row.get("impressions", 0),
                    "ctr": row.get("ctr", 0),
                    "position": row.get("position", 0),
                })
            return result

        report = {
            "status": "connected",
            "message": "Search Console metrics returned by Google.",
            "clicks": summary.get("clicks", 0),
            "impressions": summary.get("impressions", 0),
            "ctr_percent": round(float(summary.get("ctr", 0)) * 100, 2),
            "average_position": round(float(summary.get("position", 0)), 2),
            "queries": dimension_rows("query", "query")[:100],
            "landing_pages": dimension_rows("page", "page")[:100],
            "devices": dimension_rows("device", "device")[:20],
            "countries": dimension_rows("country", "country")[:50],
            "date_range": {
                "start": start_date.isoformat(),
                "end": end_date.isoformat(),
            },
        }
        if _credentials_changed(credentials, connection):
            _persist_refreshed_credentials(connection, credentials)
            key = _cache_key(provider, connection, start_date, end_date)
        _report_cache_set(key, report)
        return report
    except (
        GoogleMarketingIntegrationError,
        HttpError,
        GoogleAuthError,
        HttpLib2Error,
        requests.RequestException,
        OSError,
        TypeError,
        ValueError,
        KeyError,
    ) as exc:
        report = _integration_failure(provider, exc)
        _report_cache_set(key, report, failed=True)
        return report


def _as_decimal(value):
    try:
        number = Decimal(str(value or "0"))
        return number if number.is_finite() else Decimal("0")
    except (InvalidOperation, TypeError, ValueError):
        return Decimal("0")


def calculate_ads_metrics(daily_rows):
    """Calculate platform-reported advertising metrics without estimating."""
    cost = sum((_as_decimal(row.get("cost")) for row in daily_rows), Decimal("0"))
    clicks = sum(int(row.get("clicks") or 0) for row in daily_rows)
    impressions = sum(int(row.get("impressions") or 0) for row in daily_rows)
    conversions = sum(
        (_as_decimal(row.get("conversions")) for row in daily_rows), Decimal("0")
    )
    conversion_value = sum(
        (_as_decimal(row.get("conversion_value")) for row in daily_rows),
        Decimal("0"),
    )
    return {
        "cost": float(cost),
        "clicks": clicks,
        "impressions": impressions,
        "conversions": float(conversions),
        "conversion_value": float(conversion_value),
        "cpc": float(cost / clicks) if clicks else None,
        "cost_per_conversion": (
            float(cost / conversions) if conversions else None
        ),
        "conversion_rate_percent": (
            float(conversions / clicks * 100) if clicks else None
        ),
        "roas": float(conversion_value / cost) if cost else None,
        "cost_per_enquiry": None,
        "enquiry_roi_status": "unavailable",
        "value_type": "Google Ads platform-reported conversion value",
    }


def fetch_google_ads_report(start_date, end_date):
    """Fetch read-only campaign metrics through Google Ads SearchStream."""
    provider = "google_ads"
    missing = provider_missing_configuration(provider)
    if missing:
        return {
            "status": "not_configured",
            "message": "Optional integration settings are incomplete.",
            "missing_settings": missing,
        }
    try:
        connection = GoogleMarketingCredential.objects.get(provider=provider)
    except GoogleMarketingCredential.DoesNotExist:
        return {
            "status": "not_connected",
            "message": "Connect a Google account to enable reporting.",
            "missing_settings": [],
        }

    key, cached = _report_cache_get(provider, connection, start_date, end_date)
    if cached is not None:
        return cached

    try:
        connection, credentials = _load_provider_credentials(provider)
        key, cached = _report_cache_get(
            provider,
            connection,
            start_date,
            end_date,
        )
        if cached is not None:
            return cached
        customer_id = str(settings.GOOGLE_ADS_CUSTOMER_ID).replace("-", "")
        query = (
            "SELECT campaign.id, campaign.name, customer.currency_code, "
            "segments.date, metrics.impressions, metrics.clicks, "
            "metrics.cost_micros, metrics.conversions, metrics.conversions_value "
            "FROM campaign "
            f"WHERE segments.date BETWEEN '{start_date.isoformat()}' "
            f"AND '{end_date.isoformat()}' "
            "ORDER BY segments.date LIMIT 10000"
        )
        headers = {
            "Authorization": f"Bearer {credentials.token}",
            "developer-token": settings.GOOGLE_ADS_DEVELOPER_TOKEN,
            "Content-Type": "application/json",
        }
        login_customer_id = str(
            getattr(settings, "GOOGLE_ADS_LOGIN_CUSTOMER_ID", "")
        ).replace("-", "")
        if login_customer_id:
            headers["login-customer-id"] = login_customer_id
        response = requests.post(
            (
                "https://googleads.googleapis.com/"
                f"{settings.GOOGLE_ADS_API_VERSION}/customers/{customer_id}/"
                "googleAds:searchStream"
            ),
            headers=headers,
            json={"query": query},
            timeout=(5, 30),
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, (list, dict)):
            raise ValueError("Invalid Google Ads response.")
        batches = payload if isinstance(payload, list) else [payload]
        if any(not isinstance(batch, dict) for batch in batches):
            raise ValueError("Invalid Google Ads response batch.")
        if any(
            not isinstance(batch.get("results", []), list)
            for batch in batches
        ):
            raise ValueError("Invalid Google Ads result rows.")
        rows = [
            row
            for batch in batches
            for row in batch.get("results", [])
        ]
        if any(not isinstance(row, dict) for row in rows):
            raise ValueError("Invalid Google Ads result row.")

        daily = []
        for row in rows:
            metrics = row.get("metrics", {})
            campaign = row.get("campaign", {})
            segments = row.get("segments", {})
            daily.append({
                "campaign_id": str(campaign.get("id", "")),
                "campaign_name": str(campaign.get("name", ""))[:200],
                "date": str(segments.get("date", "")),
                "currency_code": str(
                    row.get("customer", {}).get("currencyCode", "")
                ),
                "impressions": int(metrics.get("impressions", 0)),
                "clicks": int(metrics.get("clicks", 0)),
                "cost": float(_as_decimal(metrics.get("costMicros")) / 1_000_000),
                "conversions": float(_as_decimal(metrics.get("conversions"))),
                "conversion_value": float(
                    _as_decimal(metrics.get("conversionsValue"))
                ),
            })
        daily.sort(key=lambda row: (row["date"], row["campaign_name"]))
        metrics = calculate_ads_metrics(daily)
        report = {
            "status": "connected",
            "message": "Google Ads API metrics; conversions and value are platform-reported.",
            "date_range": {
                "start": start_date.isoformat(),
                "end": end_date.isoformat(),
            },
            "currency_code": next(
                (row["currency_code"] for row in daily if row["currency_code"]),
                "",
            ),
            "daily": daily[:GOOGLE_ADS_ROW_LIMIT],
            "daily_trend": _aggregate_ads_daily(daily)[-90:],
            "campaigns": _aggregate_ads_campaigns(daily),
            "metrics": metrics,
        }
        if _credentials_changed(credentials, connection):
            _persist_refreshed_credentials(connection, credentials)
            key = _cache_key(provider, connection, start_date, end_date)
        _report_cache_set(key, report)
        return report
    except (
        GoogleMarketingIntegrationError,
        HttpError,
        GoogleAuthError,
        requests.RequestException,
        OSError,
        TypeError,
        ValueError,
        KeyError,
    ) as exc:
        report = _integration_failure(provider, exc)
        _report_cache_set(key, report, failed=True)
        return report


def _aggregate_ads_campaigns(daily_rows):
    campaigns = {}
    for row in daily_rows:
        key = row["campaign_id"]
        campaign = campaigns.setdefault(key, {
            "campaign_id": key,
            "campaign_name": row["campaign_name"],
            "currency_code": row["currency_code"],
            "impressions": 0,
            "clicks": 0,
            "cost": Decimal("0"),
            "conversions": Decimal("0"),
            "conversion_value": Decimal("0"),
        })
        campaign["impressions"] += row["impressions"]
        campaign["clicks"] += row["clicks"]
        campaign["cost"] += _as_decimal(row["cost"])
        campaign["conversions"] += _as_decimal(row["conversions"])
        campaign["conversion_value"] += _as_decimal(row["conversion_value"])

    result = []
    for campaign in campaigns.values():
        campaign["cost"] = float(campaign["cost"])
        campaign["conversions"] = float(campaign["conversions"])
        campaign["conversion_value"] = float(campaign["conversion_value"])
        campaign["cpc"] = (
            campaign["cost"] / campaign["clicks"]
            if campaign["clicks"]
            else None
        )
        result.append(campaign)
    return sorted(result, key=lambda row: (-row["cost"], row["campaign_name"]))


def _aggregate_ads_daily(daily_rows):
    days = {}
    for row in daily_rows:
        day = days.setdefault(row["date"], {
            "date": row["date"],
            "cost": Decimal("0"),
            "clicks": 0,
            "impressions": 0,
            "conversions": Decimal("0"),
            "conversion_value": Decimal("0"),
            "currency_code": row["currency_code"],
        })
        day["cost"] += _as_decimal(row["cost"])
        day["clicks"] += row["clicks"]
        day["impressions"] += row["impressions"]
        day["conversions"] += _as_decimal(row["conversions"])
        day["conversion_value"] += _as_decimal(row["conversion_value"])

    result = []
    max_cost = max((day["cost"] for day in days.values()), default=Decimal("0"))
    for day in sorted(days.values(), key=lambda row: row["date"]):
        day["cost"] = float(day["cost"])
        day["conversions"] = float(day["conversions"])
        day["conversion_value"] = float(day["conversion_value"])
        day["cost_height"] = (
            round(day["cost"] / float(max_cost) * 100, 1)
            if max_cost
            else 0
        )
        result.append(day)
    return result
