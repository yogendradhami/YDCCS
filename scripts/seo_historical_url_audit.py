#!/usr/bin/env python3
"""Audit historical public URLs and write a separate proposed sitemap."""

from __future__ import annotations

import argparse
import csv
import hashlib
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path


LOGGER = logging.getLogger("seo_historical_url_audit")
DEFAULT_BASE_URL = "https://ydcleaning.com.au"
USER_AGENT = "YDCCS-Historical-SEO-Audit/1.0 (+read-only)"
MAX_RESPONSE_BYTES = 2_000_000
MAX_SITEMAP_BYTES = 10_000_000
ROBOTS_TOKEN_RE = re.compile(r"(?<![a-z])(?:noindex|none)(?![a-z])", re.I)
NOFOLLOW_TOKEN_RE = re.compile(r"(?<![a-z])(?:nofollow|none)(?![a-z])", re.I)
SOFT_404_RE = re.compile(
    r"\b(?:404|page not found|does not exist|could not be found|"
    r"we couldn't find|we could not find)\b",
    re.I,
)
PRIVATE_PATH_RE = re.compile(
    r"^/(?:dashboard|admin|employee-portal|employees|portal|account|accounts|"
    r"customer-portal)(?:/|$)",
    re.I,
)


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.description = ""
        self.canonicals = []
        self.robots = []
        self.text = []
        self._inside_title = False
        self._ignored_depth = 0

    def handle_starttag(self, tag, attrs):
        attributes = {key.lower(): value or "" for key, value in attrs}
        tag = tag.lower()
        if tag in {"script", "style", "noscript"}:
            self._ignored_depth += 1
        if tag == "title":
            self._inside_title = True
        elif tag == "meta":
            name = attributes.get("name", "").lower()
            if name == "description":
                self.description = attributes.get("content", "").strip()
            elif name in {"robots", "googlebot"}:
                self.robots.append(attributes.get("content", "").strip())
        elif tag == "link" and "canonical" in {
            token.lower() for token in attributes.get("rel", "").split()
        }:
            href = attributes.get("href", "").strip()
            if href:
                self.canonicals.append(href)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag == "title":
            self._inside_title = False
        if tag in {"script", "style", "noscript"} and self._ignored_depth:
            self._ignored_depth -= 1

    def handle_data(self, data):
        if self._inside_title:
            self.title += data
        if not self._ignored_depth:
            self.text.append(data)


class RateLimiter:
    def __init__(self, interval):
        self.interval = interval
        self._next_request = 0.0
        self._lock = threading.Lock()

    def wait(self):
        with self._lock:
            now = time.monotonic()
            wait_for = max(0.0, self._next_request - now)
            self._next_request = max(now, self._next_request) + self.interval
        if wait_for:
            time.sleep(wait_for)


class RecordingRedirectHandler(urllib.request.HTTPRedirectHandler):
    max_redirections = 10
    max_repeats = 10

    def __init__(self, initial_url):
        super().__init__()
        self.chain = []
        self.visited = {normalize_url(initial_url)}
        self.loop_detected = False

    def redirect_request(self, request, response, code, message, headers, new_url):
        destination = urllib.parse.urljoin(request.full_url, new_url)
        normalized = normalize_url(destination)
        self.chain.append(
            {
                "status": code,
                "source": request.full_url,
                "destination": destination,
            }
        )
        if normalized in self.visited:
            self.loop_detected = True
            return None
        self.visited.add(normalized)
        return super().redirect_request(
            request, response, code, message, headers, destination
        )


def normalize_url(url):
    parsed = urllib.parse.urlsplit(url.strip())
    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").lower()
    if not scheme or not hostname:
        return ""
    try:
        port = parsed.port
    except ValueError:
        return ""
    netloc = hostname
    if port and not (
        (scheme == "https" and port == 443)
        or (scheme == "http" and port == 80)
    ):
        netloc = f"{netloc}:{port}"
    return urllib.parse.urlunsplit(
        (scheme, netloc, parsed.path or "/", parsed.query, "")
    )


def _origin(url):
    parsed = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))


def _read_delimited_rows(path):
    path = Path(path)
    with path.open(newline="", encoding="utf-8-sig") as file:
        sample = file.read(4096)
        file.seek(0)
        delimiter = "\t" if sample.count("\t") > sample.count(",") else ","
        return list(csv.reader(file, delimiter=delimiter))


def load_inventory(path):
    rows = _read_delimited_rows(path)
    if not rows:
        raise ValueError(f"Historical URL inventory is empty: {path}")

    header = [re.sub(r"[^a-z]", "", cell.lower()) for cell in rows[0]]
    url_column = next(
        (
            index
            for index, name in enumerate(header)
            if name in {"url", "loc", "originalurl", "page"}
        ),
        None,
    )
    has_header = url_column is not None
    if url_column is None:
        url_column = 0
    source_column = next(
        (index for index, name in enumerate(header) if name == "source"),
        None,
    )
    start = 1 if has_header else 0

    inventory = {}
    invalid_rows = []
    for line_number, row in enumerate(rows[start:], start=start + 1):
        if len(row) <= url_column or not row[url_column].strip():
            continue
        original_url = row[url_column].strip()
        parsed = urllib.parse.urlsplit(original_url)
        key = normalize_url(original_url)
        if (
            parsed.scheme.lower() not in {"http", "https"}
            or not parsed.hostname
            or not key
            or parsed.username
            or parsed.password
        ):
            invalid_rows.append(line_number)
            continue
        source = (
            row[source_column].strip()
            if source_column is not None and len(row) > source_column
            else Path(path).name
        ) or Path(path).name
        entry = inventory.setdefault(key, {"url": original_url, "sources": set()})
        entry["sources"].add(source)
    if invalid_rows:
        raise ValueError(
            f"Invalid absolute HTTP(S) URL(s) at row(s): "
            f"{', '.join(map(str, invalid_rows[:20]))}"
        )
    if not inventory:
        raise ValueError(f"No valid URLs found in historical inventory: {path}")
    return inventory


def parse_robots_txt(text):
    groups = []
    agents = []
    rules = []
    rules_started = False
    sitemaps = []

    def finish_group():
        nonlocal agents, rules, rules_started
        if agents:
            groups.append((agents, rules))
        agents, rules, rules_started = [], [], False

    for original_line in text.splitlines():
        line = original_line.split("#", 1)[0].strip()
        if not line:
            finish_group()
            continue
        if ":" not in line:
            continue
        directive, value = (part.strip() for part in line.split(":", 1))
        directive = directive.lower()
        if directive == "sitemap":
            if value:
                sitemaps.append(value)
        elif directive == "user-agent":
            if rules_started:
                finish_group()
            if value:
                agents.append(value.lower())
        elif directive in {"allow", "disallow"} and agents:
            rules_started = True
            if value:
                rules.append((directive, value))
    finish_group()

    googlebot_groups = [group for group in groups if "googlebot" in group[0]]
    selected_groups = googlebot_groups or [
        group for group in groups if "*" in group[0]
    ]
    selected_rules = [rule for _, group_rules in selected_groups for rule in group_rules]
    return selected_rules, sitemaps


def robots_disallows(url, rules):
    parsed = urllib.parse.urlsplit(url)
    path = parsed.path or "/"
    if parsed.query:
        path += f"?{parsed.query}"
    matching_rules = []
    for directive, pattern in rules:
        anchored = pattern.endswith("$")
        body = pattern[:-1] if anchored else pattern
        regex = re.escape(body).replace(r"\*", ".*")
        if re.match(f"^{regex}{'$' if anchored else ''}", path):
            matching_rules.append((len(pattern), directive == "allow"))
    if not matching_rules:
        return False
    return not max(matching_rules, key=lambda match: (match[0], match[1]))[1]


def fetch_url(url, timeout, retries, limiter, max_bytes=MAX_RESPONSE_BYTES):
    last_error = ""
    started = time.monotonic()
    for attempt in range(retries + 1):
        limiter.wait()
        redirect_handler = RecordingRedirectHandler(url)
        opener = urllib.request.build_opener(redirect_handler)
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xml,text/plain,*/*",
            },
        )
        try:
            with opener.open(request, timeout=timeout) as response:
                body = response.read(max_bytes + 1)[:max_bytes]
                return {
                    "status": response.status,
                    "final_url": response.geturl(),
                    "headers": response.headers,
                    "body": body,
                    "chain": redirect_handler.chain,
                    "loop": redirect_handler.loop_detected,
                    "elapsed": time.monotonic() - started,
                    "error": "",
                }
        except urllib.error.HTTPError as error:
            body = error.read(max_bytes + 1)[:max_bytes]
            if error.code >= 500 and attempt < retries:
                last_error = f"HTTP {error.code}"
                time.sleep(0.5 * (attempt + 1))
                continue
            return {
                "status": error.code,
                "final_url": error.geturl(),
                "headers": error.headers,
                "body": body,
                "chain": redirect_handler.chain,
                "loop": redirect_handler.loop_detected,
                "elapsed": time.monotonic() - started,
                "error": last_error,
            }
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            last_error = str(error)
            if attempt < retries:
                time.sleep(0.5 * (attempt + 1))
    return {
        "status": 0,
        "final_url": url,
        "headers": {},
        "body": b"",
        "chain": [],
        "loop": False,
        "elapsed": time.monotonic() - started,
        "error": last_error,
    }


def _load_robots(origin, timeout, retries, limiter):
    result = fetch_url(
        urllib.parse.urljoin(origin.rstrip("/") + "/", "robots.txt"),
        timeout,
        retries,
        limiter,
        max_bytes=MAX_SITEMAP_BYTES,
    )
    if result["status"] == 404:
        return {
            "known": True,
            "status": 404,
            "error": "",
            "rules": [],
            "sitemaps": [],
        }
    if 200 <= result["status"] < 300:
        text = result["body"].decode("utf-8", errors="replace")
        rules, sitemaps = parse_robots_txt(text)
        return {
            "known": True,
            "status": result["status"],
            "error": "",
            "rules": rules,
            "sitemaps": sitemaps,
        }
    return {
        "known": False,
        "status": result["status"],
        "error": result["error"],
        "rules": [],
        "sitemaps": [],
    }


def _read_current_sitemap(base_url, robots_by_origin, timeout, retries, limiter):
    origin = _origin(base_url)
    policy = robots_by_origin.get(origin, {})
    sitemap_locations = policy.get("sitemaps", [])
    if not sitemap_locations:
        sitemap_locations = [urllib.parse.urljoin(origin + "/", "sitemap.xml")]
    urls = set()
    errors = []
    visited = set()

    def visit(sitemap_url, depth=0):
        normalized = normalize_url(sitemap_url)
        if not normalized or normalized in visited:
            return
        if depth > 5:
            errors.append(f"{sitemap_url}: sitemap nesting exceeds 5 levels")
            return
        visited.add(normalized)
        result = fetch_url(
            sitemap_url,
            timeout,
            retries,
            limiter,
            max_bytes=MAX_SITEMAP_BYTES,
        )
        if not 200 <= result["status"] < 300:
            errors.append(
                f"{sitemap_url}: HTTP {result['status']} {result['error']}".strip()
            )
            return
        try:
            root = ET.fromstring(result["body"])
        except ET.ParseError as error:
            errors.append(f"{sitemap_url}: invalid XML ({error})")
            return
        root_name = root.tag.rsplit("}", 1)[-1].lower()
        locations = [
            item.text.strip()
            for item in root.iter()
            if item.tag.rsplit("}", 1)[-1].lower() == "loc" and item.text
        ]
        if root_name == "sitemapindex":
            for location in locations:
                visit(location, depth + 1)
        elif root_name == "urlset":
            urls.update(
                normalized_location
                for location in locations
                if (normalized_location := normalize_url(location))
            )
        else:
            errors.append(f"{sitemap_url}: unexpected XML root {root_name!r}")

    for location in sitemap_locations:
        visit(urllib.parse.urljoin(origin + "/", location))
    return urls, errors


def _has_noindex(meta_robots, header_robots):
    return bool(ROBOTS_TOKEN_RE.search(f"{meta_robots}; {header_robots}"))


def _soft_404(parser, body_text):
    title = " ".join(parser.title.split())
    if SOFT_404_RE.search(title):
        return True
    return len(body_text) < 2_000 and bool(SOFT_404_RE.search(body_text[:500]))


def classify_record(record):
    status = record["http_status"]
    if status == 0 or status >= 500:
        return "SERVER_ERROR"
    if status in {404, 410}:
        return "NOT_FOUND"
    if record["redirect_chain"]:
        return "REDIRECT"
    if record["robots_allowed"] == "NO":
        return "ROBOTS_BLOCKED"
    if _has_noindex(record["meta_robots"], record["x_robots_tag"]):
        return "NOINDEX"
    if status != 200 or record["redirect_loop"]:
        return "REVIEW"
    if PRIVATE_PATH_RE.match(urllib.parse.urlsplit(record["original_url"]).path):
        return "REVIEW"
    if record["robots_allowed"] != "YES":
        return "REVIEW"
    final_parts = urllib.parse.urlsplit(record["final_url"])
    if final_parts.scheme != "https" or final_parts.query:
        return "REVIEW"
    if record["soft_404"]:
        return "REVIEW"
    if record["canonical_match"] != "YES":
        return "REVIEW"
    if record["canonical_link_count"] != 1:
        return "REVIEW"
    if record["content_type"] and "html" not in record["content_type"]:
        return "REVIEW"
    if not record["title"] or not record["meta_description"]:
        return "REVIEW"
    if record["body_text_length"] < 200:
        return "REVIEW"
    return "ELIGIBLE"


def _recommendation(classification, record):
    recommendations = {
        "ELIGIBLE": "Keep as a candidate; manually confirm page usefulness before publishing.",
        "REDIRECT": "Use the final canonical destination only if that destination passes its own audit.",
        "NOT_FOUND": "Confirm whether the URL is obsolete; restore only if it represents valid content.",
        "SERVER_ERROR": "Investigate the production response, then rerun this URL's audit.",
        "NOINDEX": "Keep excluded unless the noindex directive is confirmed accidental and corrected.",
        "ROBOTS_BLOCKED": "Keep excluded unless Googlebot access is intentionally restored.",
        "DUPLICATE": "Retain only the valid canonical destination; remove duplicate aliases.",
        "REVIEW": "Manually inspect content, canonical, robots policy, and public-page suitability.",
    }
    if (
        classification == "REVIEW"
        and PRIVATE_PATH_RE.match(urllib.parse.urlsplit(record["original_url"]).path)
    ):
        return "Do not expose private or transactional routes in the public sitemap."
    return recommendations[classification]


def _canonical_key(record):
    return normalize_url(record["canonical_url"]) if record["canonical_url"] else ""


def finalize_records(records):
    groups = {}
    for record in records:
        key = _canonical_key(record)
        if key:
            groups.setdefault(key, []).append(record)

    for canonical, group in groups.items():
        distinct_urls = {normalize_url(record["original_url"]) for record in group}
        if len(distinct_urls) < 2:
            continue
        group_id = "dup-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:10]
        for record in group:
            record["duplicate_canonical_group"] = group_id
            if (
                record["classification"] == "REVIEW"
                and record["canonical_match"] == "NO"
            ):
                record["classification"] = "DUPLICATE"

    for record in records:
        record["validation_result"] = (
            "PASS" if record["classification"] == "ELIGIBLE" else "EXCLUDED"
        )
        record["recommended_action"] = _recommendation(
            record["classification"], record
        )
    return records


def audit_page(url, sources, current_sitemap, robots_by_origin, timeout, retries, limiter):
    result = fetch_url(url, timeout, retries, limiter)
    headers = result["headers"]
    content_type = headers.get("Content-Type", "").lower()
    header_values = headers.get_all("X-Robots-Tag", []) if hasattr(headers, "get_all") else []
    x_robots_tag = "; ".join(value.strip() for value in header_values if value.strip())
    parser = PageParser()
    if "html" in content_type or re.match(
        rb"\s*<(?:!doctype|html|head|body)\b",
        result["body"],
        re.IGNORECASE,
    ):
        parser.feed(result["body"].decode("utf-8", errors="replace"))
    meta_robots = "; ".join(value for value in parser.robots if value)
    body_text = " ".join(" ".join(parser.text).split())
    final_url = result["final_url"]
    canonical_url = (
        urllib.parse.urljoin(final_url, parser.canonicals[0])
        if parser.canonicals
        else ""
    )
    canonical_match = (
        "MISSING"
        if not canonical_url
        else "YES"
        if normalize_url(canonical_url) == normalize_url(final_url)
        else "NO"
    )
    origin = _origin(url)
    policy = robots_by_origin.get(origin, {"known": False, "rules": []})
    robots_allowed = (
        "UNKNOWN"
        if not policy.get("known", False)
        else "NO"
        if robots_disallows(url, policy.get("rules", []))
        else "YES"
    )
    record = {
        "original_url": url,
        "source": "; ".join(sorted(sources)),
        "http_status": result["status"],
        "final_url": final_url,
        "redirect_chain": " -> ".join(
            f'{item["status"]} {item["source"]} => {item["destination"]}'
            for item in result["chain"]
        ),
        "canonical_url": canonical_url,
        "canonical_match": canonical_match,
        "canonical_link_count": len(parser.canonicals),
        "meta_robots": meta_robots,
        "x_robots_tag": x_robots_tag,
        "nofollow": bool(
            NOFOLLOW_TOKEN_RE.search(f"{meta_robots}; {x_robots_tag}")
        ),
        "robots_allowed": robots_allowed,
        "robots_txt_status": policy.get("status", 0),
        "robots_txt_error": policy.get("error", ""),
        "duplicate_canonical_group": "",
        "validation_result": "",
        "recommended_action": "",
        "classification": "",
        "current_sitemap_included": normalize_url(url) in current_sitemap,
        "title": " ".join(parser.title.split()),
        "meta_description": " ".join(parser.description.split()),
        "soft_404": _soft_404(parser, body_text),
        "body_text_length": len(body_text),
        "content_type": content_type,
        "redirect_loop": result["loop"],
        "response_time_seconds": round(result["elapsed"], 3),
        "error_details": result["error"],
    }
    record["classification"] = classify_record(record)
    return record


def proposed_sitemap_urls(records):
    candidates = {
        normalize_url(record["canonical_url"])
        for record in records
        if record["classification"] == "ELIGIBLE"
        and record["canonical_match"] == "YES"
        and record["robots_allowed"] == "YES"
        and not record["redirect_chain"]
    }
    return sorted(
        url
        for url in candidates
        if urllib.parse.urlsplit(url).scheme == "https"
    )


def _write_validation_csv(path, records):
    fields = [
        "original_url",
        "source",
        "http_status",
        "final_url",
        "redirect_chain",
        "canonical_url",
        "canonical_match",
        "canonical_link_count",
        "meta_robots",
        "x_robots_tag",
        "nofollow",
        "robots_allowed",
        "robots_txt_status",
        "robots_txt_error",
        "duplicate_canonical_group",
        "validation_result",
        "recommended_action",
        "classification",
        "current_sitemap_included",
        "title",
        "meta_description",
        "soft_404",
        "body_text_length",
        "response_time_seconds",
        "error_details",
    ]
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows({field: record[field] for field in fields} for record in records)


def _write_proposed_sitemap(path, urls):
    namespace = "http://www.sitemaps.org/schemas/sitemap/0.9"
    ET.register_namespace("", namespace)
    root = ET.Element(f"{{{namespace}}}urlset")
    for url in urls:
        parsed = urllib.parse.urlsplit(url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or normalize_url(url) != url
        ):
            raise ValueError(f"Proposed sitemap URL is not absolute HTTPS: {url}")
        location = ET.SubElement(root, f"{{{namespace}}}url")
        ET.SubElement(location, f"{{{namespace}}}loc").text = url
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def validate_proposed_sitemap(path, records):
    root = ET.parse(path).getroot()
    locations = [
        item.text.strip()
        for item in root.iter()
        if item.tag.rsplit("}", 1)[-1].lower() == "loc" and item.text
    ]
    if len(locations) != len(set(locations)):
        raise ValueError("Proposed sitemap contains duplicate <loc> entries.")
    eligible_by_url = {
        normalize_url(record["canonical_url"]): record
        for record in records
        if record["classification"] == "ELIGIBLE"
        and record["canonical_match"] == "YES"
        and record["robots_allowed"] == "YES"
        and not record["redirect_chain"]
    }
    for location in locations:
        parsed = urllib.parse.urlsplit(location)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError(f"Proposed sitemap URL is not absolute HTTPS: {location}")
        if normalize_url(location) not in eligible_by_url:
            raise ValueError(f"Proposed sitemap URL lacks an eligible canonical: {location}")
    return locations


def _write_summary(path, records, current_sitemap, proposed, sitemap_errors):
    counts = {}
    for record in records:
        counts[record["classification"]] = counts.get(record["classification"], 0) + 1
    current_set = set(current_sitemap)
    proposed_set = set(proposed)
    lines = [
        "YDCCS Historical URL Validation Summary",
        f"Generated: {datetime.now(timezone.utc).isoformat()}",
        f"URLs audited (unique combined inventory): {len(records)}",
        f"Recovered inventory records: {sum(any(source != 'current sitemap' for source in r['source'].split('; ')) for r in records)} (deduplicated with current sitemap)",
        f"Current production sitemap URLs observed: {len(current_sitemap)}",
        f"Proposed sitemap URLs: {len(proposed)}",
        f"Current sitemap URLs retained as eligible: {len(current_set & proposed_set)}",
        f"Current sitemap URLs excluded: {len(current_set - proposed_set)}",
        f"Proposed URLs not in current sitemap: {len(proposed_set - current_set)}",
        f"Historical-only eligible URLs: {sum(record['classification'] == 'ELIGIBLE' and any(source != 'current sitemap' for source in record['source'].split('; ')) and normalize_url(record['original_url']) not in current_set for record in records)}",
        f"Redirect chains observed: {sum(bool(record['redirect_chain']) for record in records)}",
        f"Redirect rows also carrying noindex: {sum(bool(record['redirect_chain']) and _has_noindex(record['meta_robots'], record['x_robots_tag']) for record in records)}",
        f"Duplicate canonical groups observed: {len({record['duplicate_canonical_group'] for record in records if record['duplicate_canonical_group']})}",
        f"Soft-404 heuristic matches: {sum(str(record['soft_404']).lower() == 'true' for record in records)}",
        f"Request failures or server errors: {sum(bool(record['error_details']) or int(record['http_status']) == 0 or int(record['http_status']) >= 500 for record in records)}",
        f"Noindex directives observed in final responses: {sum(_has_noindex(record['meta_robots'], record['x_robots_tag']) for record in records)}",
        f"Nofollow directives observed in final responses: {sum(str(record.get('nofollow', '')).lower() == 'true' for record in records)}",
        f"Googlebot robots status: {sum(str(record['robots_allowed']).upper() == 'YES' for record in records)} allowed, {sum(str(record['robots_allowed']).upper() == 'NO' for record in records)} blocked, {sum(str(record['robots_allowed']).upper() == 'UNKNOWN' for record in records)} unknown",
        "",
        "HTTP status is the final response status; each redirect response code and hop "
        "is recorded in redirect_chain. Redirect-chain classification takes priority "
        "over NOINDEX; the final response directives remain in the CSV. Duplicate "
        "canonical groups are recorded independently of the primary classification.",
        "",
        "ELIGIBLE is a technical candidate only: final 200 HTML, no redirect, HTTPS, "
        "robots allowed, no noindex, one self-canonical, title and description, "
        "at least 200 visible text characters, and not a known private route or "
        "soft-404. Human review of content usefulness is still required before "
        "publishing.",
        "",
        "Classification counts:",
    ]
    for label in (
        "ELIGIBLE",
        "REDIRECT",
        "NOT_FOUND",
        "SERVER_ERROR",
        "NOINDEX",
        "ROBOTS_BLOCKED",
        "DUPLICATE",
        "REVIEW",
    ):
        lines.append(f"  {label}: {counts.get(label, 0)}")
    lines.extend(["", "Every audited URL excluded from the proposed sitemap:"])
    for record in records:
        if record["classification"] != "ELIGIBLE" or normalize_url(record["original_url"]) not in proposed_set:
            lines.append(
                f"- {record['original_url']} | {record['classification']} | "
                f"{record['recommended_action']}"
            )
    if sitemap_errors:
        lines.extend(["", "Current sitemap retrieval/parse errors:"])
        lines.extend(f"- {error}" for error in sitemap_errors)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_audit(args):
    limiter = RateLimiter(args.delay)
    inventory = load_inventory(args.input)
    origins = {_origin(args.base_url)}
    origins.update(_origin(entry["url"]) for entry in inventory.values())
    robots_by_origin = {
        origin: _load_robots(origin, args.timeout, args.retries, limiter)
        for origin in sorted(origins)
    }
    current_sitemap, sitemap_errors = _read_current_sitemap(
        args.base_url,
        robots_by_origin,
        args.timeout,
        args.retries,
        limiter,
    )
    for error in sitemap_errors:
        LOGGER.error("Current sitemap error: %s", error)
    for url in current_sitemap:
        key = normalize_url(url)
        entry = inventory.setdefault(key, {"url": url, "sources": set()})
        entry["sources"].add("current sitemap")

    records = []
    with ThreadPoolExecutor(max_workers=args.concurrency) as executor:
        futures = {
            executor.submit(
                audit_page,
                entry["url"],
                entry["sources"],
                current_sitemap,
                robots_by_origin,
                args.timeout,
                args.retries,
                limiter,
            ): key
            for key, entry in inventory.items()
        }
        for completed, future in enumerate(as_completed(futures), start=1):
            record = future.result()
            records.append(record)
            if completed % 100 == 0 or completed == len(futures):
                LOGGER.info("Audited %d/%d URLs", completed, len(futures))

    records.sort(key=lambda record: normalize_url(record["original_url"]))
    finalize_records(records)
    proposed = proposed_sitemap_urls(records)
    _write_validation_csv(args.output, records)
    _write_proposed_sitemap(args.proposed_sitemap, proposed)
    validated_proposed = validate_proposed_sitemap(args.proposed_sitemap, records)
    if len(validated_proposed) != len(proposed):
        raise ValueError("Proposed sitemap validation count does not match the audit.")
    _write_summary(
        args.summary, records, current_sitemap, proposed, sitemap_errors
    )
    LOGGER.info(
        "Wrote %d audit records; %d eligible proposed URLs; outputs: %s, %s, %s",
        len(records),
        len(proposed),
        args.output,
        args.summary,
        args.proposed_sitemap,
    )
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="recovered_historical_urls.csv")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument(
        "--output", default="SEO_HISTORICAL_URL_VALIDATION.csv"
    )
    parser.add_argument(
        "--summary", default="SEO_HISTORICAL_URL_VALIDATION_SUMMARY.txt"
    )
    parser.add_argument(
        "--proposed-sitemap", default="proposed_recovered_sitemap.xml"
    )
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--timeout", type=float, default=15)
    parser.add_argument("--retries", type=int, default=1)
    parser.add_argument(
        "--delay",
        type=float,
        default=0.25,
        help="Minimum seconds between all HTTP request attempts.",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
    if args.concurrency < 1 or args.retries < 0 or args.timeout <= 0 or args.delay < 0:
        parser.error("Concurrency, retry, timeout, and delay values are invalid.")
    base = urllib.parse.urlsplit(args.base_url)
    if base.scheme != "https" or not base.hostname:
        parser.error("--base-url must be an absolute HTTPS URL")
    return run_audit(args)


if __name__ == "__main__":
    raise SystemExit(main())
