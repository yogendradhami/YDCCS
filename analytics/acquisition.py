import re
from collections import defaultdict
from urllib.parse import urlsplit


ACQUISITION_CATEGORIES = (
    "Organic search",
    "Direct traffic",
    "Referral traffic",
    "Paid search",
    "Social media",
    "Email campaigns",
    "Other identifiable sources",
)

SEARCH_SOURCES = {"google", "bing", "yahoo", "duckduckgo", "baidu", "ecosia"}
SOCIAL_SOURCES = {
    "facebook",
    "instagram",
    "linkedin",
    "tiktok",
    "twitter",
    "x",
    "pinterest",
    "youtube",
    "reddit",
}
SEARCH_HOSTS = (
    "google.com",
    "bing.com",
    "yahoo.com",
    "duckduckgo.com",
    "baidu.com",
    "ecosia.org",
)
SOCIAL_HOSTS = (
    "facebook.com",
    "instagram.com",
    "linkedin.com",
    "tiktok.com",
    "twitter.com",
    "x.com",
    "pinterest.com",
    "youtube.com",
    "reddit.com",
)
INVALID_UTM_VALUES = {
    "",
    "(not set)",
    "not set",
    "not-set",
    "(none)",
    "none",
    "null",
    "undefined",
    "unknown",
    "n/a",
    "na",
}
UTM_VALUE = re.compile(r"[a-z0-9][a-z0-9._ -]{0,119}\Z")
EMAIL_VALUE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_utm_value(value):
    """Return a bounded, safe UTM label, or an empty string if unusable."""
    if not isinstance(value, str):
        return ""
    normalized = " ".join(value.strip().casefold().split())
    if (
        normalized in INVALID_UTM_VALUES
        or not UTM_VALUE.fullmatch(normalized)
        or EMAIL_VALUE.fullmatch(normalized)
    ):
        return ""
    return normalized


def _host_matches(host, known_hosts):
    return any(host == known or host.endswith("." + known) for known in known_hosts)


def _is_search_host(host):
    return _host_matches(host, SEARCH_HOSTS) or bool(
        re.search(r"(?:^|\.)(?:google|yahoo)\.[a-z.]+\Z", host)
    )


def _is_social_host(host):
    return _host_matches(host, SOCIAL_HOSTS) or bool(
        re.search(r"(?:^|\.)pinterest\.[a-z.]+\Z", host)
    )


def classify_acquisition(utm_source="", utm_medium="", referrer=""):
    source = normalize_utm_value(utm_source)
    medium = normalize_utm_value(utm_medium)
    try:
        host = (urlsplit(str(referrer or "")).hostname or "").casefold().rstrip(".")
    except ValueError:
        host = ""

    is_search_source = source in SEARCH_SOURCES or any(
        source.startswith(prefix) for prefix in ("google.", "bing.", "yahoo.")
    )
    is_search_referrer = _is_search_host(host)
    is_social_source = source in SOCIAL_SOURCES or any(
        source == domain.split(".")[0] for domain in SOCIAL_HOSTS
    )
    is_social_referrer = _is_social_host(host)

    if medium in {"cpc", "ppc", "paidsearch", "paid search", "sem"} and (
        medium not in {"cpc", "ppc"} or is_search_source or is_search_referrer
    ):
        return "Paid search"
    if medium in {"organic", "seo"} or is_search_referrer:
        return "Organic search"
    if medium in {"email", "e-mail", "newsletter"}:
        return "Email campaigns"
    if (
        medium in {"social", "social media", "social-media", "paid-social", "paid_social"}
        or is_social_source
        or is_social_referrer
    ):
        return "Social media"
    if medium in {"referral", "affiliate", "partner"} or host:
        return "Referral traffic"
    if source or medium:
        return "Other identifiable sources"
    return "Direct traffic"


def _empty_totals():
    return {
        "sessions": 0,
        "visitors": set(),
        "enquiries": 0,
        "conversions": set(),
    }


def _finalize_totals(rows):
    finalized = []
    for row in rows:
        visitors = len(row["visitors"])
        conversions = len(row["conversions"])
        finalized.append({
            **{key: value for key, value in row.items()
               if key not in {"visitors", "conversions"}},
            "visitors": visitors,
            "conversions": conversions,
            "conversion_rate": (
                round(conversions / visitors * 100, 1) if visitors else 0
            ),
        })
    return finalized


def build_acquisition_reports(sessions, events, own_domains=()):
    """Aggregate only recorded human sessions and successful lead events."""
    categories = {
        category: _empty_totals()
        for category in ACQUISITION_CATEGORIES
    }
    campaigns = defaultdict(_empty_totals)
    session_categories = {}
    session_campaigns = {}

    session_rows = sessions.values_list(
        "pk",
        "visitor_id",
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "referrer",
    )
    normalized_own_domains = {
        domain.casefold().removeprefix("www.").rstrip(".")
        for domain in own_domains
        if domain
    }
    for session_id, visitor_id, raw_source, raw_medium, raw_campaign, referrer in session_rows:
        source = normalize_utm_value(raw_source)
        medium = normalize_utm_value(raw_medium)
        campaign = normalize_utm_value(raw_campaign)
        category = classify_acquisition(source, medium, referrer)
        if campaign and not (source or medium or referrer):
            category = "Other identifiable sources"
        try:
            referrer_host = (urlsplit(str(referrer or "")).hostname or "").casefold()
        except ValueError:
            referrer_host = ""
        if any(
            referrer_host.removeprefix("www.") == domain
            or referrer_host.removeprefix("www.").endswith("." + domain)
            for domain in normalized_own_domains
        ) and not (source or medium):
            category = "Direct traffic"
        session_categories[session_id] = (category, visitor_id)
        totals = categories[category]
        totals["sessions"] += 1
        totals["visitors"].add(visitor_id)

        if source or medium or campaign:
            campaign_key = (source or "Not set", medium or "Not set", campaign or "Not set")
            session_campaigns[session_id] = campaign_key
            campaign_totals = campaigns[campaign_key]
            campaign_totals["sessions"] += 1
            campaign_totals["visitors"].add(visitor_id)

    lead_events = events.filter(
        event_type__in=("QUOTE_SUBMIT", "BOOKING_COMPLETE")
    ).values_list("session_id", "visitor_id")
    for session_id, visitor_id in lead_events:
        attribution = session_categories.get(session_id)
        if not attribution:
            continue
        category, _ = attribution
        categories[category]["enquiries"] += 1
        categories[category]["conversions"].add(visitor_id)
        campaign_key = session_campaigns.get(session_id)
        if campaign_key:
            campaigns[campaign_key]["enquiries"] += 1
            campaigns[campaign_key]["conversions"].add(visitor_id)

    acquisition_rows = _finalize_totals(
        {"source": category, **totals}
        for category, totals in categories.items()
    )
    campaign_rows = _finalize_totals(
        {
            "utm_source": key[0],
            "utm_medium": key[1],
            "utm_campaign": key[2],
            **totals,
        }
        for key, totals in campaigns.items()
    )
    campaign_rows.sort(
        key=lambda row: (-row["sessions"], row["utm_source"], row["utm_campaign"])
    )
    return acquisition_rows, campaign_rows
