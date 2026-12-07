# GSC "Server error (5xx)" Validation Audit

## Result

Audited all 21 URLs in the supplied `Table.csv` export. The export listed 4 as
Failed and 17 as Pending. A live recheck returned **no HTTP 5xx responses**:

- 14 URLs currently return HTTP 200, are self-canonical and `index, follow`.
- 7 local-area URLs currently return HTTP 404 with `noindex, nofollow`.
- 12 `www` URLs redirect to the preferred apex hostname. Two legacy service
  paths require an additional path redirect before reaching the canonical page.
- All 4 URLs marked Failed by GSC currently return 404, not 5xx.

The four failed URLs have postcodes 5373, 5211, 5601 and 5374. These are outside
the application's supported Adelaide local-area range (5000-5199). The existing
route behavior and tests intentionally return 404 for unsupported areas. They
are absent from the live sitemap; adding them as pages or redirecting them to
the homepage would be incorrect.

The first retry-based probe encountered a few read timeouts, but the subsequent
full sweep returned an HTTP response for all 21 URLs. A timeout is not evidence
of an HTTP 5xx. Production origin/Cloudflare logs for the GSC crawl timestamps
are not available in this workspace, so a historical intermittent server fault
cannot be ruled out.

## Findings

| Current classification | Count |
|---|---:|
| Indexable 200 final pages | 14 |
| Unsupported local URLs returning expected 404 | 7 |
| Current HTTP 5xx responses | 0 |
| GSC entries marked Failed | 4 |
| GSC entries marked Pending | 17 |

The sitemap endpoint returned HTTP 200 and contained 2,351 URLs. The final
canonical destinations for 13 of the 14 indexable pages are present in it. The
remaining indexable page, `/blog/professional-cleaning-best-practices/`, is not
in the sitemap; this is a separate sitemap-discovery issue, not a cause of the
reported 5xx status, and no sitemap change was made as part of this repair.

This audit checked each submitted URL's current response, redirect chain,
canonical, robots directives and final-URL sitemap membership. It did not crawl
the entire site to build a complete inbound internal-link graph.

All 21 URL-level results are in
[`GSC_SERVER_ERROR_5XX_AUDIT.csv`](./GSC_SERVER_ERROR_5XX_AUDIT.csv).

## Changes and tests

No application or routing changes were justified by the live evidence. The
existing unsupported-area 404 behavior was retained; no production data or
Cloudflare configuration was changed.

Executed successfully:

- `venv/bin/python manage.py check`
- `venv/bin/python manage.py test core.test_sitemaps core.tests core.test_search`
  - 70 tests passed.

## Remaining verification

- Search Console was not accessed; this report does not claim that validation
  passed or that Google reindexed any URL.
- If GSC continues reporting 5xx for these URLs, compare its exact crawl times
  with production web-server and Cloudflare origin logs. The current checks
  cannot identify a historical origin failure without those logs.
- Do not request indexing or add unsupported local-area URLs to the sitemap.
- The separate blog sitemap omission should be handled independently if that
  published article is intended to be discoverable through the sitemap.
