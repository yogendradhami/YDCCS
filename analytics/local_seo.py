from collections import defaultdict
from functools import lru_cache
from urllib.parse import urlsplit

from django.utils.text import slugify

from core.seo_data import (
    LOCATION_ALIASES,
    SERVICE_DEFINITIONS,
    SERVICE_SLUG_ALIASES,
)
from core.suburbs_data import ADELAIDE_SUBURBS


MIN_SESSIONS_FOR_COMPARISON = 5
HIGH_TRAFFIC_SESSIONS = 20
DECLINE_THRESHOLD_PERCENT = -20


def normalize_page_path(value):
    try:
        parsed = urlsplit(str(value or "").strip())
    except ValueError:
        return ""
    if parsed.scheme and parsed.scheme.lower() not in {"http", "https"}:
        return ""
    path = (parsed.path or "/").replace("\\", "/")
    if not path.startswith("/"):
        path = "/" + path
    if path == "/":
        return path
    return path.rstrip("/") + "/"


def _service_catalog(extra_services=()):
    return _cached_service_catalog(tuple(extra_services))


@lru_cache(maxsize=16)
def _cached_service_catalog(extra_services):
    catalog = {}
    for service_slug, definition in SERVICE_DEFINITIONS.items():
        catalog[service_slug] = (
            definition.get("service_name")
            or definition.get("title")
            or service_slug.replace("-", " ").title()
        )
    for service_slug, service_name in extra_services:
        normalized_slug = str(service_slug or "").strip().lower()
        normalized_slug = SERVICE_SLUG_ALIASES.get(
            normalized_slug,
            normalized_slug,
        )
        normalized_slug = normalized_slug.removesuffix("-adelaide")
        catalog.setdefault(
            normalized_slug,
            service_name or normalized_slug.replace("-", " ").title(),
        )
    return catalog


@lru_cache(maxsize=1)
def _local_suburb_catalog():
    suburbs = {}
    for area_group in ADELAIDE_SUBURBS.values():
        for area in area_group:
            postcode = str(area.get("postcode", ""))
            if not postcode.isdigit() or not 5000 <= int(postcode) <= 5199:
                continue
            suburb = str(area.get("name", "")).strip()
            if not suburb:
                continue
            suburbs[slugify(f"{suburb} {postcode}")] = {
                "name": suburb,
                "postcode": postcode,
            }
    return suburbs


@lru_cache(maxsize=1)
def _service_location_slugs():
    return {
        **LOCATION_ALIASES,
        **{
            slugify(f"{item['name']} {item['postcode']}"): item["name"]
            for item in _local_suburb_catalog().values()
        },
    }


def _service_type(service_slug, service_name):
    value = f"{service_slug} {service_name}".casefold()
    for keyword, category in (
        ("medical", "Medical cleaning"),
        ("strata", "Strata cleaning"),
        ("industrial", "Industrial cleaning"),
        ("office", "Office cleaning"),
        ("commercial", "Commercial cleaning"),
    ):
        if keyword in value:
            return category
    return "Other existing services"


def classify_service_location_page(page_url, extra_services=()):
    """Classify only known service and suburb routes used by the website."""
    path = normalize_page_path(page_url)
    segments = [part for part in path.split("/") if part]
    if len(segments) == 3 and segments[:2] == ["local", "adelaide"]:
        suburb = _local_suburb_catalog().get(segments[2].casefold())
        if not suburb:
            return None
        return {
            "path": path,
            "suburb": suburb["name"],
            "postcode": suburb["postcode"],
            "service": "Location overview",
            "service_type": "Location overview",
        }

    if len(segments) != 2 or segments[0] != "services":
        return None
    slug = segments[1].casefold()
    suburb_name = ""
    suburb_postcode = ""
    base_slug = slug
    suburbs_by_slug = _local_suburb_catalog()
    location_slugs = _service_location_slugs()

    for location_slug in sorted(location_slugs, key=len, reverse=True):
        suffixes = (f"-adelaide-{location_slug}", f"-{location_slug}")
        matched = next((suffix for suffix in suffixes if slug.endswith(suffix)), "")
        if matched:
            base_slug = slug[: -len(matched)]
            suburb_name = location_slugs[location_slug]
            if location_slug in suburbs_by_slug:
                suburb_postcode = suburbs_by_slug[location_slug]["postcode"]
            break
    if not suburb_name and slug.endswith("-adelaide"):
        base_slug = slug.removesuffix("-adelaide")
        suburb_name = "Adelaide"
    if not suburb_name:
        return None

    base_slug = SERVICE_SLUG_ALIASES.get(base_slug, base_slug)
    base_slug = SERVICE_SLUG_ALIASES.get(
        f"{base_slug}-adelaide",
        base_slug,
    ).removesuffix("-adelaide")
    catalog = _service_catalog(extra_services)
    service_name = catalog.get(base_slug)
    if not service_name:
        return None

    return {
        "path": path,
        "suburb": suburb_name,
        "postcode": suburb_postcode,
        "service": service_name,
        "service_type": _service_type(base_slug, service_name),
    }


def conversion_rate(converting_sessions, sessions):
    if not sessions:
        return None
    return round(converting_sessions / sessions * 100, 1)


def _empty_page(classification):
    return {
        **classification,
        "page_views": 0,
        "visitors": set(),
        "sessions": set(),
        "enquiries": 0,
        "quote_starts": 0,
        "form_starts": 0,
        "quote_submissions": 0,
        "booking_conversions": 0,
        "converting_sessions": set(),
        "search_clicks": None,
        "search_impressions": None,
        "search_ctr_percent": None,
        "search_average_position": None,
        "previous_page_views": 0,
    }


def _event_rows(events):
    if hasattr(events, "values_list"):
        return events.values_list(
            "event_type",
            "page_url",
            "visitor_id",
            "session_id",
        )
    return events


def _add_event(row, event_type, visitor_id, session_id):
    row["visitors"].add(visitor_id)
    row["sessions"].add(session_id)
    if event_type == "PAGE_VIEW":
        row["page_views"] += 1
    elif event_type in {"QUOTE_START", "BOOKING_START", "FORM_START"}:
        row["form_starts"] += 1
    if event_type == "QUOTE_START":
        row["quote_starts"] += 1
    elif event_type == "QUOTE_SUBMIT":
        row["quote_submissions"] += 1
        row["enquiries"] += 1
        row["converting_sessions"].add(session_id)
    elif event_type == "BOOKING_COMPLETE":
        row["booking_conversions"] += 1
        row["enquiries"] += 1
        row["converting_sessions"].add(session_id)


def _search_console_rows(search_console_report, extra_services):
    if not isinstance(search_console_report, dict):
        return {}
    if search_console_report.get("status") != "connected":
        return {}
    indexed = {}
    for landing_page in search_console_report.get("landing_pages", []):
        if not isinstance(landing_page, dict):
            continue
        classification = classify_service_location_page(
            landing_page.get("page", ""),
            extra_services=extra_services,
        )
        if not classification:
            continue
        indexed[classification["path"]] = landing_page
    return indexed


def _finalize_row(row, search_console_row=None):
    finalized = {
        **row,
        "visitors": len(row["visitors"]),
        "sessions": len(row["sessions"]),
        "converting_sessions": len(row["converting_sessions"]),
    }
    finalized["conversion_rate"] = conversion_rate(
        finalized["converting_sessions"],
        finalized["sessions"],
    )
    if search_console_row:
        finalized.update({
            "search_clicks": search_console_row.get("clicks", 0),
            "search_impressions": search_console_row.get("impressions", 0),
            "search_ctr_percent": round(
                float(search_console_row.get("ctr", 0)) * 100,
                2,
            ),
            "search_average_position": round(
                float(search_console_row.get("position", 0)),
                2,
            ),
        })
    return finalized


def _group_metrics(rows, key_name):
    grouped = defaultdict(lambda: {
        "page_views": 0,
        "visitors": set(),
        "sessions": set(),
        "enquiries": 0,
        "quote_starts": 0,
        "form_starts": 0,
        "quote_submissions": 0,
        "booking_conversions": 0,
        "converting_sessions": set(),
    })
    for row in rows:
        key = row[key_name]
        total = grouped[key]
        for metric in (
            "page_views",
            "enquiries",
            "quote_starts",
            "form_starts",
            "quote_submissions",
            "booking_conversions",
        ):
            total[metric] += row[metric]
        total["visitors"].update(row["visitors"])
        total["sessions"].update(row["sessions"])
        total["converting_sessions"].update(row["converting_sessions"])

    finalized = []
    for key, metrics in grouped.items():
        row = {
            key_name: key,
            **metrics,
            "visitors": len(metrics["visitors"]),
            "sessions": len(metrics["sessions"]),
            "converting_sessions": len(metrics["converting_sessions"]),
        }
        row["conversion_rate"] = conversion_rate(
            row["converting_sessions"],
            row["sessions"],
        )
        finalized.append(row)
    return sorted(finalized, key=lambda row: (-row["sessions"], row[key_name]))


def _recommendations(page_rows, overall_rate):
    opportunities = []
    for row in page_rows:
        evidence = []
        actions = []
        if row["sessions"] < MIN_SESSIONS_FOR_COMPARISON:
            opportunities.append({
                **row,
                "opportunity": "Insufficient data",
                "evidence": (
                    f"{row['sessions']} sessions; at least "
                    f"{MIN_SESSIONS_FOR_COMPARISON} are required for comparison."
                ),
                "recommendation": "Collect more traffic before making page changes.",
            })
            continue

        if row["form_starts"] and not row["enquiries"]:
            evidence.append(
                f"{row['form_starts']} form starts and no quote submissions."
            )
            actions.append("Review the enquiry form for completion friction.")
        if (
            row["sessions"] >= HIGH_TRAFFIC_SESSIONS
            and row["form_starts"] == 0
        ):
            evidence.append(
                f"{row['sessions']} sessions and no tracked quote/form starts."
            )
            actions.append("Test a clearer or more prominent quote call to action.")
        if (
            row["sessions"] >= HIGH_TRAFFIC_SESSIONS
            and overall_rate is not None
            and row["conversion_rate"] is not None
            and row["conversion_rate"] < overall_rate
        ):
            evidence.append(
                f"{row['conversion_rate']}% conversion rate versus "
                f"{overall_rate}% across classified pages."
            )
            actions.append(
                "Review page relevance, service information and internal links."
            )
        if evidence:
            opportunities.append({
                **row,
                "opportunity": "Page improvement to test",
                "evidence": " ".join(evidence),
                "recommendation": " ".join(dict.fromkeys(actions)),
            })
    return opportunities


def build_local_seo_report(
    events,
    previous_events=(),
    search_console_report=None,
    extra_services=(),
):
    """Build local SEO reports solely from classified pages and recorded data."""
    page_data = {}

    def collect(event_rows):
        for event_type, page_url, visitor_id, session_id in _event_rows(event_rows):
            classification = classify_service_location_page(
                page_url,
                extra_services=extra_services,
            )
            if not classification:
                continue
            row = page_data.setdefault(
                classification["path"],
                _empty_page(classification),
            )
            _add_event(row, event_type, visitor_id, session_id)

    collect(events)
    previous_page_views = defaultdict(int)
    for event_type, page_url, _visitor_id, _session_id in _event_rows(previous_events):
        if event_type != "PAGE_VIEW":
            continue
        classification = classify_service_location_page(
            page_url,
            extra_services=extra_services,
        )
        if classification:
            previous_page_views[classification["path"]] += 1
            page_data.setdefault(
                classification["path"],
                _empty_page(classification),
            )

    search_console_rows = _search_console_rows(
        search_console_report,
        extra_services,
    )
    for path in search_console_rows:
        classification = classify_service_location_page(
            path,
            extra_services=extra_services,
        )
        if classification:
            page_data.setdefault(path, _empty_page(classification))
    all_sessions = set().union(
        *(row["sessions"] for row in page_data.values())
    ) if page_data else set()
    all_converting_sessions = set().union(
        *(row["converting_sessions"] for row in page_data.values())
    ) if page_data else set()
    overall_rate = conversion_rate(
        len(all_converting_sessions),
        len(all_sessions),
    )

    pages = []
    for path, row in page_data.items():
        row["previous_page_views"] = previous_page_views[path]
        finalized = _finalize_row(row, search_console_rows.get(path))
        previous_views = finalized["previous_page_views"]
        finalized["page_view_change_percent"] = (
            round(
                (finalized["page_views"] - previous_views)
                / previous_views
                * 100,
                1,
            )
            if previous_views
            else None
        )
        finalized["high_traffic_low_conversion"] = (
            finalized["sessions"] >= HIGH_TRAFFIC_SESSIONS
            and finalized["conversion_rate"] is not None
            and overall_rate is not None
            and finalized["conversion_rate"] < overall_rate
        )
        finalized["declining"] = (
            previous_views >= HIGH_TRAFFIC_SESSIONS
            and finalized["page_view_change_percent"] is not None
            and finalized["page_view_change_percent"] <= DECLINE_THRESHOLD_PERCENT
        )
        finalized["insufficient_data"] = (
            finalized["sessions"] < MIN_SESSIONS_FOR_COMPARISON
        )
        finalized["search_console_available"] = (
            finalized["search_clicks"] is not None
        )
        pages.append(finalized)

    pages.sort(key=lambda row: (-row["sessions"], row["path"]))
    suburbs = _group_metrics(page_data.values(), "suburb")
    services = _group_metrics(page_data.values(), "service_type")
    for row in suburbs:
        matching = [page for page in pages if page["suburb"] == row["suburb"]]
        row["high_traffic"] = row["sessions"] >= HIGH_TRAFFIC_SESSIONS
        row["high_converting"] = (
            row["sessions"] >= MIN_SESSIONS_FOR_COMPARISON
            and row["converting_sessions"] > 0
            and row["conversion_rate"] is not None
            and overall_rate is not None
            and row["conversion_rate"] >= overall_rate
        )
        row["insufficient_data"] = row["sessions"] < MIN_SESSIONS_FOR_COMPARISON
        row["high_traffic_low_conversion_pages"] = sum(
            page["high_traffic_low_conversion"] for page in matching
        )
        row["declining_pages"] = sum(page["declining"] for page in matching)
    for row in services:
        matching = [page for page in pages if page["service_type"] == row["service_type"]]
        row["pages"] = len(matching)
        row["search_clicks"] = (
            sum(page["search_clicks"] or 0 for page in matching)
            if any(page["search_console_available"] for page in matching)
            else None
        )
        row["search_impressions"] = (
            sum(page["search_impressions"] or 0 for page in matching)
            if any(page["search_console_available"] for page in matching)
            else None
        )
    opportunities = _recommendations(pages, overall_rate)
    high_traffic_suburbs = [
        row for row in suburbs if row["high_traffic"]
    ]
    high_converting_suburbs = sorted(
        (row for row in suburbs if row["high_converting"]),
        key=lambda row: (-row["conversion_rate"], -row["sessions"], row["suburb"]),
    )
    low_data_suburbs = [
        row for row in suburbs if row["insufficient_data"]
    ]
    declining_pages = [row for row in pages if row["declining"]]
    high_traffic_low_conversion_pages = [
        row for row in pages if row["high_traffic_low_conversion"]
    ]
    return {
        "pages": pages,
        "search_console_pages": [
            row for row in pages if row["search_console_available"]
        ],
        "suburbs": suburbs,
        "services": services,
        "opportunities": opportunities,
        "high_traffic_suburbs": high_traffic_suburbs,
        "high_converting_suburbs": high_converting_suburbs,
        "low_data_suburbs": low_data_suburbs,
        "declining_pages": declining_pages,
        "high_traffic_low_conversion_pages": high_traffic_low_conversion_pages,
        "overall_conversion_rate": overall_rate,
        "search_console_status": (
            search_console_report.get("status", "unavailable")
            if isinstance(search_console_report, dict)
            else "unavailable"
        ),
        "has_location_coordinates": False,
        "comparison_threshold_sessions": MIN_SESSIONS_FOR_COMPARISON,
        "high_traffic_threshold_sessions": HIGH_TRAFFIC_SESSIONS,
    }
