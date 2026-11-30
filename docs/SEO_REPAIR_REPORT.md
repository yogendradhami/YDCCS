# SEO and Google Search Console Repair Report

**Prepared:** 30 November 2026

**Audited origin:** `https://ydcleaning.com.au`
**Status:** Source changes and regression coverage are prepared. No production deployment or post-deployment verification was performed.

## Executive summary

The current sitemap reduction is intentional. The production sitemap contains 307 unique, apex-hosted URLs, including all 232 curated service/location pages. This differs from older broad sitemap inventories, which generated many more service/location combinations from uncurated location aliases. The available historical exports do not contain the complete URL inventory needed to reconstruct the older count.

A read-only live audit covered 380 unique URLs: the 307 sitemap entries, 65 URLs from the earlier audit sample, and 25 sampled internal-link destinations. All 307 current sitemap URLs returned HTTP 200, were indexable, had no redirect, and had a matching canonical. The combined sample returned 373 HTTP 200 responses and seven expected 404s; no 5xx response was reproduced.

The audit did identify internal-link and metadata cleanup work. The working tree now filters related-service links to curated locations, links directly to the canonical local hub, gives the standard-bathroom, booking, and challenge pages distinct descriptions, and has regression coverage for two legacy service URL redirects. These changes have **not** been deployed, so the live issues must be rechecked after release.

## Scope and evidence

The audit ran on 30 November 2026 and followed redirects while fetching public pages. It did not submit forms or change production data.

The complete Google Search Console export and the exact list of 15 historical 5xx URLs were not present in the supplied files. The file `seo_audit_export/ydccs_all_seo_urls.csv` contains only a header and no data rows; its text companion is empty. The available earlier URL audit is a 65-URL sample, not the complete GSC export. Therefore, this report cannot map every GSC-reported URL or verify the historical 5xx events individually.

## Sitemap and crawl findings

### Current sitemap inventory

The live sitemap at `https://ydcleaning.com.au/sitemap.xml` contained **307 unique URLs**:

| Page group | Count |
|---|---:|
| Home page | 1 |
| Other top-level static pages | 12 |
| Service pages: index, base services, and curated locations | 267 |
| Local hub/detail pages | 5 |
| Local letter pages | 4 |
| Guides | 7 |
| Blog pages | 7 |
| Video pages | 4 |
| **Total** | **307** |

The service group consists of one service index, 34 base-service pages, and 232 curated service/location pages. The 232 location pages are generated from explicit service profiles rather than every possible service/location alias. All 232 curated URLs were present in the live sitemap.

The reduction is not evidence that the sitemap is failing. Earlier snapshots show 1,261–1,262 URLs in August, and a prior report recorded 1,794 entries on 16 November. Those are different historical inventories; the older broad combination list cannot be rebuilt from the exports available here. The current curated inventory is deliberate and should not be expanded merely to restore a prior count.

### Response, canonical, and robots results

- Current sitemap: **307/307 HTTP 200**, zero redirects, zero noindex directives, zero canonical mismatches.
- Combined 380-URL sample: **373 HTTP 200**, **7 HTTP 404**, zero reproduced 5xx responses.
- Redirects in the combined sample: 36 one-hop and 5 two-hop; no sitemap URL redirected.
- `robots.txt` was reachable on the apex origin and allowed crawling; its sitemap directive used the apex origin.
- `www` requests in the sample redirected to the apex origin. Current sitemap URLs already use the apex host.
- The seven 404s were invalid or out-of-area local URL examples. They were not in the sitemap and returned noindex handling; they should remain out of the sitemap.

The seven historical 404 examples were:

- `/local/adelaide/arkaroola-5732/`
- `/local/adelaide/bulloo-creek-5440/`
- `/local/adelaide/barna-5641/`
- `/local/adelaide/bindarrah-5440/`
- `/local/adelaide/burdett-5253/`
- `/local/adelaide/adelaide-5884/`
- `/local/adelaide/adelaide-5866/`

### Internal links and page metadata

All 25 sampled internal-link destinations returned HTTP 200. One destination, `/local/`, redirected to `/local/adelaide/`; the shared header now links directly to the hub. Twelve sampled targets were noindex: two login pages (expected), eight uncurated service/location pages, and two local-area pages. Related-service generation now avoids uncurated service locations. The source of the two remaining local-area links was not captured in the bounded audit and has not been established; those pages remain noindex and are excluded from the sitemap.

The current sitemap sample had one duplicate metadata pair: `/services/bathroom-cleaning-adelaide/` and `/services/standard-bathroom-cleaning-adelaide/`. The working tree gives the standard-bathroom page a distinct title and description.

The broader sample also exposed two legacy service/location variants that returned 200 at their requested paths with duplicate metadata, rather than redirecting the path to its curated canonical URL. One request also had a hostname redirect. The application has permanent redirect logic for both variants, and tests now cover those exact paths. The sample additionally found a generic description shared by the booking and cleaning-challenge pages; both now receive distinct descriptions. These are source-level repairs only until deployed and re-audited.

## Changes prepared

- [`scripts/seo_indexing_audit.py`](../scripts/seo_indexing_audit.py): default audit origin now matches the configured apex origin. Duplicate metadata is counted only across distinct, indexable canonical documents, avoiding false duplicate reports for aliases and redirects.
- [`core/test_seo_audit.py`](../core/test_seo_audit.py): regression coverage for the audit origin and canonical-aware duplicate detection.
- [`core/views.py`](../core/views.py): related-service links use curated locations; the standard-bathroom page has unique metadata; the public booking form has a page-specific description.
- [`cleaning_game/views.py`](../cleaning_game/views.py): the challenge page has a page-specific description.
- [`core/tests.py`](../core/tests.py): coverage for booking metadata and permanent redirects from the two legacy URL variants.
- [`cleaning_game/tests.py`](../cleaning_game/tests.py): coverage for challenge-page metadata.
- [`templates/includes/header.html`](../templates/includes/header.html): local-service links now point directly to `/local/adelaide/`.
- [`core/test_sitemaps.py`](../core/test_sitemaps.py): asserts the explicit sitemap inventory, the 232 curated service/location URLs, and that sitemap URLs are not redirect sources.
- [`core/tests.py`](../core/tests.py): additional checks cover noindex sitemap exclusion, uncurated related-service links, unique standard-bathroom metadata, and direct local-hub links.

The full per-URL evidence and recommended action are in [`SEO_URL_REPAIR_MATRIX.csv`](./SEO_URL_REPAIR_MATRIX.csv). It contains one row for each of the 380 unique audited URLs, including source, response, redirect count, final destination, canonical, indexability, sitemap inclusion, metadata, findings, and recommended action.

## Historical 5xx and GSC limitations

No 5xx response was reproduced during this audit. That does **not** prove that the historical 15 errors are resolved: their exact URLs, timestamps, and corresponding application/hosting logs were unavailable. Do not treat the current bounded sample as validation of those historical events. Review the exact GSC rows and production logs when available, then recheck the affected URLs.

No Google Search Console validation or indexing request was submitted. The complete GSC export was unavailable, and indexing outcomes cannot be inferred from HTTP/canonical checks alone.

## Validation and release follow-up

- The focused sitemap suite passed 14/14; canonical/redirect tests passed 4/4; local-area/service tests passed 7/7; robots middleware tests passed 10/10; SEO audit helper tests passed 5/5; and the final full Django suite completed 660 tests with 659 passing and one PostgreSQL-only locking test skipped. The skip is expected with the configured SQLite test database.
- The startup stall was traced to eager Google OAuth and ReportLab imports from URLconf-loaded view modules. Moving them into the functions that use them reduced measured URLconf loading from 1,012.858 seconds to 0.246 seconds. No migration or test coverage was removed.
- A sequence-sensitive career badge test failure was caused by the LocMem cache persisting between rolled-back `TestCase` users whose SQLite primary keys could be reused. The career test setup now clears the cache; the ordered reproduction (23 tests) and full suite pass.
- The latest `manage.py check` reported no system-check issues, and `git diff --check` passed.
- No production deployment was performed. After deployment, rerun the sitemap and URL audit on the apex origin, verify both legacy variants return one 301 to their intended canonical URL, verify the metadata fixes, and investigate the unresolved local-area link sources.

The prior [`SEO_INDEXING_REPAIR_REPORT.md`](./SEO_INDEXING_REPAIR_REPORT.md) is retained as a historical baseline, not a current deployment guide.
