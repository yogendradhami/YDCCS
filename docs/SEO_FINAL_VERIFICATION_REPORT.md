# SEO Final Verification Report

**Prepared:** 30 November 2026

**Status:** Local validation complete; production follow-up remains outstanding. No deployment, push, or merge was performed.

## Summary

The source diff and SEO URL matrix were reviewed. The current live sitemap has 307 URLs; after retrying nine transient read timeouts at lower concurrency, all 307 were confirmed as HTTP 200, with no redirects, self-canonicals, and indexable robots directives. The 380-row repair matrix matches the refreshed sitemap evidence with no field differences.

The previously stalled Django tests now complete. The startup delay was traced to eager imports in URLconf-loaded view modules: Google OAuth and ReportLab dependencies caused prolonged Python module-file reads. Moving those imports into the functions that need them reduced measured URLconf loading from 1,012.858 seconds to 0.246 seconds. The final verbose run completed 660 tests: 659 passed and one PostgreSQL-only locking test was skipped because the configured test database is SQLite.

One full-suite-only career badge failure was also resolved as a test-isolation issue. Django `TestCase` rolls back rows while the in-process LocMem cache persists; SQLite can reuse a rolled-back user primary key, so a notification count cached for an earlier test user was returned for the newly created user. The career email tests now clear the cache before each test. The notification context processor already includes the careers area count; no duplicate dashboard context processor was needed.

## Change inventory and diff review

The current worktree contains **14 tracked modified files** and three untracked deliverables. This does not match the previously stated “10 modified files”; the current status is authoritative. All 14 tracked changes and all three untracked files were reviewed:

1. [`cleaning_game/tests.py`](../cleaning_game/tests.py)
2. [`cleaning_game/views.py`](../cleaning_game/views.py)
3. [`core/middleware.py`](../core/middleware.py)
4. [`core/test_middleware.py`](../core/test_middleware.py)
5. [`core/test_seo_audit.py`](../core/test_seo_audit.py)
6. [`core/test_sitemaps.py`](../core/test_sitemaps.py)
7. [`core/tests.py`](../core/tests.py)
8. [`core/views.py`](../core/views.py)
9. [`dashboard/tests.py`](../dashboard/tests.py)
10. [`dashboard/views.py`](../dashboard/views.py)
11. [`docs/SEO_INDEXING_REPAIR_REPORT.md`](./SEO_INDEXING_REPAIR_REPORT.md)
12. [`employees/views.py`](../employees/views.py)
13. [`scripts/seo_indexing_audit.py`](../scripts/seo_indexing_audit.py)
14. [`templates/includes/header.html`](../templates/includes/header.html)

Untracked deliverables:

- [`docs/SEO_FINAL_VERIFICATION_REPORT.md`](./SEO_FINAL_VERIFICATION_REPORT.md) — this report
- [`docs/SEO_REPAIR_REPORT.md`](./SEO_REPAIR_REPORT.md)
- [`docs/SEO_URL_REPAIR_MATRIX.csv`](./SEO_URL_REPAIR_MATRIX.csv)

`git diff --check` passed after the final tracked-code and report edits. No push, merge, or deployment occurred.

## Test commands and results

| Command | Result |
|---|---|
| `env DJANGO_SETTINGS_MODULE=ydcleaning.test_settings venv/bin/python -u manage.py test core.test_sitemaps --verbosity 2` | **14 passed** in 0.298 test seconds (11.501 wall seconds). Individual results: `test_generated_sitemap_uses_only_curated_service_locations`, `test_service_locations_follow_the_curated_profile`, `test_standard_bathroom_uses_curated_bathroom_locations`, `test_static_sitemap_contains_the_explicit_public_page_inventory`, `test_items_load_service_lastmod_values_with_one_query`, `test_lastmod_does_not_query_database_for_each_local_url`, `test_local_page_slug_removes_only_the_final_area_suffix`, `test_unknown_service_has_no_fabricated_lastmod`, `test_blog_sitemap_excludes_unpublished_posts`, `test_database_backed_sitemaps_use_real_updated_at`, `test_guides_sitemap_contains_only_existing_public_guides`, `test_service_sitemap_paths_are_not_redirect_sources`, `test_sitemaps_use_the_configured_canonical_domain`, and `test_static_sitemaps_do_not_fabricate_lastmod_values`. |
| `env DJANGO_SETTINGS_MODULE=ydcleaning.test_settings venv/bin/python -u manage.py test core.tests.SmokeTest.test_canonical_url_uses_configured_preferred_domain core.tests.SmokeTest.test_legacy_service_location_urls_redirect_to_adelaide_canonical core.tests.SmokeTest.test_unknown_legacy_service_urls_return_404_instead_of_redirecting core.tests.SmokeTest.test_canonical_service_urls_remain_200_and_self_referential --verbosity 2` | **4 passed** in 0.910 test seconds (12.280 wall seconds): canonical URL, legacy redirects, unknown legacy 404, canonical service 200/self-canonical. |
| `env DJANGO_SETTINGS_MODULE=ydcleaning.test_settings venv/bin/python -u manage.py test core.tests.SmokeTest.test_controlled_adelaide_local_page_has_unique_seo_metadata core.tests.SmokeTest.test_only_adelaide_metro_locations_are_served_and_curated_pages_are_indexable core.tests.SmokeTest.test_adelaide_directory_hub_uses_canonical_path core.tests.SmokeTest.test_adelaide_directory_and_all_letter_pages_link_to_controlled_suburbs core.tests.SmokeTest.test_suburb_pages_have_working_breadcrumbs_and_valid_nearby_links core.tests.SmokeTest.test_related_service_links_are_canonical_and_resolve core.tests.SmokeTest.test_related_services_do_not_link_to_uncurated_location_pages --verbosity 2` | **7 passed** in 8.778 test seconds (19.929 wall seconds), including local metadata, hub/letter/suburb links, canonical related services, and no links to uncurated local pages. |
| `env DJANGO_SETTINGS_MODULE=ydcleaning.test_settings venv/bin/python -u manage.py test core.test_middleware.SeoMiddlewareTests --verbosity 2` | **10 passed** in 0.002 test seconds (1.756 wall seconds), covering private noindex paths, quoted/unquoted meta directives, streaming safety, Content-Length updates, and public fallback behavior. |
| `env DJANGO_SETTINGS_MODULE=ydcleaning.test_settings venv/bin/python -u manage.py test core.test_seo_audit.SeoAuditScriptTests --verbosity 2` | **5 passed** in 0.002 test seconds (1.746 wall seconds), covering metadata parsing, normalisation, CSV import, and duplicate metadata without counting redirect aliases as separate canonical pages. |
| `env DJANGO_SETTINGS_MODULE=ydcleaning.test_settings venv/bin/python -u manage.py test core.tests.SmokeTest.test_robots_exists core.tests.SmokeTest.test_booking_page_is_indexable_with_self_referencing_canonical core.tests.SmokeTest.test_public_resource_pages core.tests.SmokeTest.test_home_meta_and_og --verbosity 2` | **4 passed** in 0.596 test seconds (8.922 wall seconds): `robots.txt`, the public booking canonical/indexability, public resource pages, and homepage metadata. |
| `env DJANGO_SETTINGS_MODULE=ydcleaning.test_settings venv/bin/python -u manage.py test dashboard.tests.BookingReassignmentFailureTests dashboard.tests.CareerEmailTests --verbosity 2` | **23 passed** in 11.470 test seconds (19.156 wall seconds); this reproduces the previously failing order after cache isolation. |
| `env DJANGO_SETTINGS_MODULE=ydcleaning.test_settings venv/bin/python -u manage.py test --verbosity 2` | **660 tests completed** in 165.357 test seconds (173.923 wall seconds): **659 passed, 1 skipped, 0 failures**. The sole skip was `invoices.tests.StripeInvoicePaymentTests.test_postgres_checkout_locks_only_invoice_with_nullable_customer`, intentionally skipped because the configured database is not PostgreSQL. Django reported no system-check issues. |
| `env DJANGO_SETTINGS_MODULE=ydcleaning.test_settings venv/bin/python -u manage.py check` | Passed; Django reported no system-check issues. |
| `git diff --check` | Passed on the final tracked diff. |

The final full verbose output contains each test name and individual result and was saved locally at `/tmp/ydccs-prepush-full-tests.log`. No test remains failing or stalled.

Pre-push runtime smoke checks also instantiated the employee Google OAuth Flow helper with the configured redirect URI and exercised both business-report PDF endpoints. The export returned PDF bytes; the email endpoint built and attached a PDF, with database aggregates stubbed and email transport mocked. No external OAuth or email service was contacted.

## Test startup investigation

`ydcleaning/test_settings.py` uses in-memory SQLite (`NAME=":memory:"`, `CONN_MAX_AGE=0`). No external database connection, network wait, or database deadlock was found.

Measured before the import changes: `import django` took 0.035 seconds; `django.setup()` took 1.127 seconds; URLconf loading took **1,012.858 seconds**; and migration graph construction took 0.116 seconds. File-read samples during the prolonged URLconf import showed Python loading bytecode for dependencies including Google OAuth, ReportLab, Pillow (`TgaImagePlugin`), and SimpleJWT. The eager OAuth and ReportLab imports in URLconf-loaded `employees.views` and `dashboard.views` were identified as the actionable import chain. They are now imported inside the endpoints/helpers that need them. After that change, measured URLconf loading was **0.246 seconds**. No migration-skipping setting or test reduction was introduced. The complete 660-test run above confirms the startup stall is resolved in this environment.

Separately, the full suite initially exposed a stale career notification count although the career test passed alone. Reproduction after the preceding dashboard booking-failure tests returned 0 instead of 1. The configured `notifications.context_processors.notification_context` caches counts by user primary key; `TestCase` rolls back test users but does not roll back LocMem cache entries, and SQLite reuses rolled-back IDs. Cache invalidation is correctly scheduled on transaction commit in application code, but a `TestCase` does not commit its outer transaction. Clearing the test cache in `CareerEmailTests.setUp` isolates this case. The ordered 23-test reproduction and full suite now pass.

## Sitemap and 380-URL matrix

- The refreshed crawl contains 307 sitemap URLs; the matrix contains exactly those 307 sitemap entries plus 73 other sampled URLs, for 380 rows total.
- All 307 sitemap URLs are covered exactly once in the matrix.
- The initial crawl returned HTTP 200 for 298 sitemap URLs. Nine timed out on the first attempt; lower-concurrency retries confirmed each returned HTTP 200, zero redirects, its own canonical URL, and an indexable robots directive.
- After applying those retry results, the 307 sitemap rows had **zero mismatches** for status, redirect count, final destination, canonical URL, and indexability.
- This is a point-in-time live check, not a post-deployment check of the un-deployed worktree.

The seven sampled 404s were individually checked. Each `www` URL redirected to the apex host; each final URL returned 404 and rendered a `noindex, nofollow` robots meta tag. The final responses did **not** include an `X-Robots-Tag` header. They are not sitemap URLs and should remain 404:

| URL | Result | Expected? |
|---|---|---|
| `/local/adelaide/arkaroola-5732/` | 404; `noindex, nofollow` meta; no final `X-Robots-Tag` | Yes — absent from the controlled location inventory. |
| `/local/adelaide/bulloo-creek-5440/` | 404; `noindex, nofollow` meta; no final `X-Robots-Tag` | Yes — absent from the controlled location inventory. |
| `/local/adelaide/barna-5641/` | 404; `noindex, nofollow` meta; no final `X-Robots-Tag` | Yes — absent from the controlled location inventory. |
| `/local/adelaide/bindarrah-5440/` | 404; `noindex, nofollow` meta; no final `X-Robots-Tag` | Yes — absent from the controlled location inventory. |
| `/local/adelaide/burdett-5253/` | 404; `noindex, nofollow` meta; no final `X-Robots-Tag` | Yes — absent from the controlled location inventory. |
| `/local/adelaide/adelaide-5884/` | 404; `noindex, nofollow` meta; no final `X-Robots-Tag` | Yes — absent from the controlled location inventory. |
| `/local/adelaide/adelaide-5866/` | 404; `noindex, nofollow` meta; no final `X-Robots-Tag` | Yes — absent from the controlled location inventory. |

The source-level tests cover unsupported locations and keep them out of the local-area sitemap. The missing response header on these 404s is recorded as observed; no claim is made that the final `X-Robots-Tag` header was present.

`robots.txt` was reachable, allowed crawling, and referenced the apex sitemap. The homepage, public booking page, sitemap, local-area pages, service pages, and careers route were included in the public-route checks. `/booking/` is intentionally public and indexable.

## Canonical, redirects, local links, and private routes

Canonical URL and legacy redirect tests passed (4/4), and the sitemap test confirming sitemap paths are not redirect sources passed. The seven focused local-area/service tests passed. The branch filters related-service links to curated locations and checks that the local hub, letter pages, and controlled suburb pages do not link to the two sampled noindex local targets:

- `https://www.ydcleaning.com.au/local/adelaide/melrose-park-5039/`
- `https://www.ydcleaning.com.au/local/adelaide/mile-end-5031/`

The prior live crawl recorded internal links to both targets, but did not preserve the exact referring pages. The branch regression tests exclude those generated links; because no deployment occurred, production links have not been rechecked and require a post-deployment crawl.

The private-route robots middleware now replaces any conflicting HTML robots meta tag on protected/private paths with `noindex, nofollow`, maintains `Content-Length` when present, and emits `X-Robots-Tag: noindex, nofollow`. Focused middleware tests and the complete suite pass for this behavior. Private dashboard (including dashboard booking and careers pages), admin, customer-portal, account, and employee paths remain private/noindex; the public `/booking/` request form remains intentionally indexable. `robots.txt` remains crawlable and references the canonical sitemap rather than disallowing private URLs, so crawlers can observe the noindex response. `/account/`, `/checkout/`, `/register/`, and `/password-reset/` returned noindexed 404s in the prior route sample.

## Historical 5xx URLs and manual follow-up

The supplied historical export could not be recovered: `seo_audit_export/ydccs_all_seo_urls.csv` contains only a header and its text companion is empty. The exact 15 historical 5xx URLs and timestamps remain unavailable. No 5xx was reproduced in the bounded current sample; that does **not** establish that the historical errors are fixed.

Manual attention still required:

1. Obtain the complete Search Console export and the exact 15 historical 5xx URLs, then compare them with hosting/application logs and retest them.
2. After deployment, crawl the pages linking to Melrose Park and Mile End and confirm the noindex targets are no longer internally linked.
3. After deployment, verify private-page robots meta tags and `X-Robots-Tag: noindex, nofollow` headers agree on every important route.
4. Recheck all sitemap URLs and canonical/redirect behavior after deployment; the nine first-pass timeouts were resolved by retries for this point-in-time audit.
5. Preserve the seven expected 404s unless the business intentionally adds those locations.

## Remaining work and production attention

- The full historical 5xx/GSC export remains unavailable, so those 15 URLs are unverified.
- No production deployment or post-deployment verification was performed; all live-crawl results above are the earlier point-in-time checks and do not verify the current local diff in production.
- The previous two internal links to Melrose Park and Mile End were addressed in source/tests. Re-crawl after an approved deployment to verify production has no such links.
- Obtain the complete historical export and compare all 15 URLs against application/hosting logs before deciding whether to request Search Console validation.

## Production deployment checklist

- Obtain review approval before any deployment, push, or merge.
- The focused sitemap, canonical/redirect, local-area/service-page, and full verbose Django suites passed locally (one PostgreSQL-only test skipped).
- Run the project’s Django system checks and inspect the final diff.
- Deploy only after the user approves; no deployment was performed for this report.
- Re-fetch `robots.txt` and the sitemap; verify every sitemap URL returns HTTP 200, has the intended canonical, is indexable, and does not redirect.
- Verify the legacy service URLs return the intended permanent redirects and canonical service URLs remain 200/self-canonical.
- Crawl local-area and service-page internal links; confirm Melrose Park and Mile End are not linked while they remain noindex.
- Confirm dashboard (including dashboard booking/careers), account, customer portal, and employee routes remain authenticated/private and return consistent noindex headers and meta tags. Keep the public `/booking/` request form indexable by design.
- Obtain the missing historical 5xx export, investigate each exact URL, and only then decide whether Search Console validation is appropriate.
