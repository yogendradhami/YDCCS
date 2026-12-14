from statistics import median


MIN_TREND_SESSIONS = 20
MIN_PAGE_SESSIONS = 20
MIN_CHANNEL_SESSIONS = 20
MIN_EVENT_SAMPLES = 5
MIN_FORM_STARTS = 10
MIN_CAMPAIGN_CONVERSIONS = 5
MIN_PAGE_VIEW_CHANGE_PERCENT = 20


def _insight(
    *,
    code,
    category,
    severity,
    title,
    detection,
    metric,
    why_it_matters,
    recommendation,
    confidence,
    confidence_basis,
    source,
):
    return {
        "code": code,
        "category": category,
        "severity": severity,
        "title": title,
        "detection": detection,
        "metric": metric,
        "why_it_matters": why_it_matters,
        "recommendation": recommendation,
        "confidence": confidence,
        "confidence_basis": confidence_basis,
        "source": source,
    }


def _relative_change(current, previous):
    if previous == 0:
        return None
    return round((current - previous) / previous * 100, 1)


def _trend_insight(name, current, previous, period_label, recommendation):
    if current < MIN_TREND_SESSIONS or previous < MIN_TREND_SESSIONS:
        return None
    change = _relative_change(current, previous)
    if change is None or abs(change) < 10:
        return None

    direction = "increased" if change > 0 else "decreased"
    return _insight(
        code=f"{name}_trend",
        category="finding",
        severity="positive" if change > 0 else "warning",
        title=f"Website {name.replace('_', ' ')} {direction}",
        detection=(
            f"{period_label}: {current:,} compared with {previous:,} "
            f"in the previous equivalent period ({change:+.1f}%)."
        ),
        metric=f"{current:,} vs {previous:,} ({change:+.1f}%)",
        why_it_matters=(
            "A sustained change in measured traffic can affect future enquiry volume."
        ),
        recommendation=recommendation,
        confidence="High",
        confidence_basis=(
            f"Both periods contain at least {MIN_TREND_SESSIONS} observations; "
            "comparison uses stored human-traffic analytics."
        ),
        source="Website analytics",
    )


def _period_metric_insight(
    *,
    code,
    title,
    current,
    previous,
    minimum,
    unit,
    period_label,
    minimum_change,
    recommendation,
    why_it_matters,
):
    if current < minimum or previous < minimum:
        return None
    change = current - previous
    if abs(change) < minimum_change:
        return None
    direction = "increased" if change > 0 else "decreased"
    return _insight(
        code=code,
        category="finding",
        severity="positive" if change > 0 else "warning",
        title=f"{title} {direction}",
        detection=(
            f"{period_label}: {current:,} compared with {previous:,} "
            f"in the previous equivalent period ({change:+,} {unit})."
        ),
        metric=f"{current:,} vs {previous:,} ({change:+,} {unit})",
        why_it_matters=why_it_matters,
        recommendation=recommendation,
        confidence="Moderate",
        confidence_basis=(
            f"At least {minimum} measured {unit} in both periods."
        ),
        source="Website analytics",
    )


def generate_insights(
    current_metrics,
    previous_metrics,
    local_seo_report=None,
    acquisition_sources=(),
    google_ads_report=None,
    period_label="selected period",
):
    """Create reviewable findings from stored aggregate analytics only."""
    findings = []
    opportunities = []
    warnings = []

    for metric_name, recommendation in (
        (
            "visitors",
            "Compare acquisition sources and page-level changes before adjusting campaigns.",
        ),
        (
            "sessions",
            "Review acquisition channels and landing-page changes for this period.",
        ),
    ):
        insight = _trend_insight(
            metric_name,
            int(current_metrics.get(metric_name, 0)),
            int(previous_metrics.get(metric_name, 0)),
            period_label,
            recommendation,
        )
        if insight:
            findings.append(insight)

    phone_insight = _period_metric_insight(
        code="phone_clicks_trend",
        title="Phone link clicks",
        current=int(current_metrics.get("phone_clicks", 0)),
        previous=int(previous_metrics.get("phone_clicks", 0)),
        minimum=MIN_EVENT_SAMPLES,
        unit="clicks",
        period_label=period_label,
        minimum_change=2,
        recommendation=(
            "Review the pages and sources associated with phone clicks; "
            "keep the phone contact option easy to find."
        ),
        why_it_matters="Phone clicks are a direct signal of contact intent.",
    )
    if phone_insight:
        findings.append(phone_insight)

    current_starts = int(current_metrics.get("quote_starts", 0))
    previous_starts = int(previous_metrics.get("quote_starts", 0))
    current_submissions = int(current_metrics.get("quote_submissions", 0))
    previous_submissions = int(previous_metrics.get("quote_submissions", 0))
    if min(current_starts, previous_starts) >= MIN_FORM_STARTS:
        current_rate = round(current_submissions / current_starts * 100, 1)
        previous_rate = round(previous_submissions / previous_starts * 100, 1)
        rate_change = current_rate - previous_rate
        if abs(rate_change) >= 5:
            direction = "increased" if rate_change > 0 else "decreased"
            findings.append(_insight(
                code="quote_conversion_rate_change",
                category="finding",
                severity="positive" if rate_change > 0 else "warning",
                title=f"Quote start-to-submit rate {direction}",
                detection=(
                    f"{period_label}: {current_rate:.1f}% compared with "
                    f"{previous_rate:.1f}% ({rate_change:+.1f} percentage points)."
                ),
                metric=(
                    f"{current_submissions}/{current_starts} ({current_rate:.1f}%) "
                    f"vs {previous_submissions}/{previous_starts} "
                    f"({previous_rate:.1f}%)"
                ),
                why_it_matters=(
                    "Changes between quote starts and successful submissions "
                    "can indicate altered enquiry completion."
                ),
                recommendation=(
                    "Review the quote form flow and recent form changes; "
                    "do not infer the cause from conversion rates alone."
                ),
                confidence="Moderate",
                confidence_basis=(
                    f"At least {MIN_FORM_STARTS} quote starts were recorded "
                    "in each comparison period."
                ),
                source="Website analytics",
            ))
    elif current_starts or previous_starts:
        warnings.append(_insight(
            code="quote_conversion_insufficient_data",
            category="warning",
            severity="caution",
            title="Quote conversion comparison has insufficient data",
            detection=(
                f"Quote starts: {current_starts} in this period and "
                f"{previous_starts} in the previous period."
            ),
            metric=f"{current_starts} / {previous_starts} quote starts",
            why_it_matters=(
                "A small number of form starts can make percentage changes misleading."
            ),
            recommendation=(
                f"Wait until both periods have at least {MIN_FORM_STARTS} "
                "quote starts before interpreting a rate change."
            ),
            confidence="High",
            confidence_basis=(
                f"The sample-size threshold is {MIN_FORM_STARTS} starts per period."
            ),
            source="Website analytics",
        ))

    current_visitors = int(current_metrics.get("visitors", 0))
    previous_visitors = int(previous_metrics.get("visitors", 0))
    current_returning = int(current_metrics.get("returning_visitors", 0))
    previous_returning = int(previous_metrics.get("returning_visitors", 0))
    if min(current_visitors, previous_visitors) >= MIN_TREND_SESSIONS:
        current_return_rate = round(current_returning / current_visitors * 100, 1)
        previous_return_rate = round(previous_returning / previous_visitors * 100, 1)
        return_change = current_return_rate - previous_return_rate
        if abs(return_change) >= 5:
            direction = "increased" if return_change > 0 else "decreased"
            findings.append(_insight(
                code="returning_visitor_activity",
                category="finding",
                severity="positive" if return_change > 0 else "warning",
                title=f"Returning visitor share {direction}",
                detection=(
                    f"{period_label}: {current_returning}/{current_visitors} "
                    f"({current_return_rate:.1f}%) vs "
                    f"{previous_returning}/{previous_visitors} "
                    f"({previous_return_rate:.1f}%)."
                ),
                metric=(
                    f"{current_return_rate:.1f}% vs {previous_return_rate:.1f}%"
                ),
                why_it_matters=(
                    "Returning visitors can indicate ongoing interest, but are "
                    "not evidence of a customer relationship."
                ),
                recommendation=(
                    "Review returning visitors' page and channel patterns; "
                    "do not identify or contact anonymous visitors."
                ),
                confidence="Moderate",
                confidence_basis=(
                    f"At least {MIN_TREND_SESSIONS} unique visitors were observed "
                    "in both periods."
                ),
                source="Website analytics",
            ))

    local_report = local_seo_report or {}
    local_pages = local_report.get("pages", [])
    for page in local_pages:
        path = page.get("path", "")
        sessions = int(page.get("sessions", 0))
        page_label = path or "Classified service page"
        if sessions < MIN_PAGE_SESSIONS:
            continue
        if page.get("declining"):
            findings.append(_insight(
                code="service_page_decline",
                category="finding",
                severity="warning",
                title="A service or suburb page is losing visitors",
                detection=(
                    f"{page_label}: {page.get('previous_page_views', 0)} "
                    f"previous-period views and {page.get('page_views', 0)} "
                    f"current-period views "
                    f"({page.get('page_view_change_percent')}%)."
                ),
                metric=(
                    f"{page.get('page_views', 0)} vs "
                    f"{page.get('previous_page_views', 0)} page views"
                ),
                why_it_matters=(
                    "A sustained fall in page views may reduce opportunities "
                    "for relevant enquiries."
                ),
                recommendation=(
                    "Review search visibility, internal links and recent "
                    "traffic changes for this page before editing its content."
                ),
                confidence="Moderate",
                confidence_basis=(
                    f"The page has {sessions} current sessions and its prior "
                    "period met the local SEO view threshold."
                ),
                source="Website analytics",
            ))

        conversion_rate = page.get("conversion_rate")
        if page.get("high_traffic_low_conversion") and conversion_rate is not None:
            opportunities.append(_insight(
                code="high_traffic_low_conversion_page",
                category="opportunity",
                severity="opportunity",
                title="A high-traffic landing page produces few enquiries",
                detection=(
                    f"{page_label}: {sessions} sessions and "
                    f"{conversion_rate:.1f}% tracked enquiry conversion."
                ),
                metric=(
                    f"{sessions} sessions; {page.get('converting_sessions', 0)} "
                    f"converting sessions; {conversion_rate:.1f}%"
                ),
                why_it_matters=(
                    "The page is receiving enough traffic to review whether "
                    "visitors can find a relevant next step."
                ),
                recommendation=(
                    "Review the page's service relevance, enquiry button "
                    "visibility and form path; test one change at a time."
                ),
                confidence="Moderate",
                confidence_basis=(
                    f"At least {MIN_PAGE_SESSIONS} page sessions; comparison "
                    "is based on tracked form submissions, not confirmed customers."
                ),
                source="Website analytics",
            ))
        overall_page_rate = local_report.get("overall_conversion_rate")
        converting_sessions = int(page.get("converting_sessions", 0))
        if (
            sessions >= MIN_PAGE_SESSIONS
            and converting_sessions >= MIN_EVENT_SAMPLES
            and conversion_rate is not None
            and overall_page_rate is not None
            and conversion_rate >= max(overall_page_rate + 5, overall_page_rate * 1.5)
        ):
            findings.append(_insight(
                code="service_page_strong_enquiry_rate",
                category="finding",
                severity="positive",
                title="A service page has a strong tracked enquiry rate",
                detection=(
                    f"{page_label}: {conversion_rate:.1f}% tracked enquiry "
                    f"conversion vs {overall_page_rate:.1f}% across classified pages."
                ),
                metric=(
                    f"{converting_sessions}/{sessions} sessions converted "
                    f"({conversion_rate:.1f}%) vs {overall_page_rate:.1f}% overall"
                ),
                why_it_matters=(
                    "This page's tracked service-page sessions produced a "
                    "higher share of enquiry events than the classified-page average."
                ),
                recommendation=(
                    "Review which service information and calls to action are "
                    "present, then consider adapting relevant elements on similar pages."
                ),
                confidence="Moderate",
                confidence_basis=(
                    f"At least {MIN_PAGE_SESSIONS} sessions and "
                    f"{MIN_EVENT_SAMPLES} converting sessions; based on "
                    "tracked enquiry events, not confirmed customers."
                ),
                source="Website analytics",
            ))
        if page.get("form_starts", 0) >= MIN_EVENT_SAMPLES and not page.get("enquiries", 0):
            opportunities.append(_insight(
                code="weak_page_call_to_action_or_form",
                category="opportunity",
                severity="opportunity",
                title="Visitors start but do not complete an enquiry",
                detection=(
                    f"{page_label}: {page.get('form_starts')} tracked form starts "
                    "and no successful enquiry submission."
                ),
                metric=(
                    f"{page.get('form_starts')} starts; "
                    f"{page.get('quote_submissions', 0)} quote submissions"
                ),
                why_it_matters=(
                    "Visitors are reaching a form action but are not completing "
                    "a tracked enquiry."
                ),
                recommendation=(
                    "Review the form for errors or unnecessary friction and "
                    "verify the completion event is firing correctly."
                ),
                confidence="Moderate",
                confidence_basis=(
                    f"At least {MIN_EVENT_SAMPLES} form starts were recorded "
                    "on a page with sufficient session volume."
                ),
                source="Website analytics",
            ))

    local_suburbs = local_report.get("suburbs", [])
    for suburb in local_suburbs:
        sessions = int(suburb.get("sessions", 0))
        rate = suburb.get("conversion_rate")
        overall_rate = local_report.get("overall_conversion_rate")
        if (
            sessions >= MIN_PAGE_SESSIONS
            and rate is not None
            and overall_rate is not None
            and rate >= max(overall_rate + 5, overall_rate * 1.5)
        ):
            findings.append(_insight(
                code="suburb_outperforms_peers",
                category="finding",
                severity="positive",
                title="A suburb's service pages outperform the classified-page average",
                detection=(
                    f"{suburb['suburb']}: {rate:.1f}% tracked enquiry conversion "
                    f"vs {overall_rate:.1f}% overall."
                ),
                metric=f"{rate:.1f}% vs {overall_rate:.1f}%",
                why_it_matters=(
                    "This location's recorded service-page sessions produced "
                    "a comparatively higher share of enquiry events."
                ),
                recommendation=(
                    "Review the page patterns and relevant service coverage "
                    "for possible reuse in comparable locations."
                ),
                confidence="Moderate",
                confidence_basis=(
                    f"At least {MIN_PAGE_SESSIONS} suburb sessions; based on "
                    "tracked page events, not visitor geolocation."
                ),
                source="Website analytics",
            ))

    channels = [
        row for row in acquisition_sources
        if int(row.get("sessions", 0)) >= MIN_CHANNEL_SESSIONS
    ]
    channel_rates = [
        float(row["conversion_rate"])
        for row in channels
        if row.get("conversion_rate") is not None
    ]
    overall_channel_rate = (
        sum(channel_rates) / len(channel_rates) if channel_rates else None
    )
    for channel in channels:
        rate = channel.get("conversion_rate")
        if (
            rate is not None
            and overall_channel_rate is not None
            and rate < overall_channel_rate
        ):
            opportunities.append(_insight(
                code="underperforming_acquisition_channel",
                category="opportunity",
                severity="opportunity",
                title=f"{channel['source']} is below the channel conversion average",
                detection=(
                    f"{channel['sessions']} sessions and {channel['enquiries']} "
                    f"tracked enquiries; {rate:.1f}% conversion vs "
                    f"{overall_channel_rate:.1f}% average."
                ),
                metric=(
                    f"{channel['enquiries']} enquiries / {channel['sessions']} "
                    f"sessions ({rate:.1f}%)"
                ),
                why_it_matters=(
                    "A sustained gap can help prioritize a review of landing "
                    "page relevance and source quality."
                ),
                recommendation=(
                    "Review the channel's landing pages and UTM attribution; "
                    "do not reduce spend based on this report alone."
                ),
                confidence="Moderate",
                confidence_basis=(
                    f"At least {MIN_CHANNEL_SESSIONS} channel sessions; "
                    "no advertising cost is attributed to website enquiries."
                ),
                source="Website analytics",
            ))

    ads_report = google_ads_report or {}
    if ads_report.get("status") == "connected":
        campaigns = [
            campaign for campaign in ads_report.get("campaigns", [])
            if int(campaign.get("clicks", 0)) >= MIN_CHANNEL_SESSIONS
            and float(campaign.get("cost", 0)) > 0
        ]
        no_reported_conversions = [
            campaign for campaign in campaigns
            if float(campaign.get("conversions", 0)) == 0
        ]
        for campaign in no_reported_conversions[:3]:
            opportunities.append(_insight(
                code="ads_campaign_no_platform_conversions",
                category="opportunity",
                severity="opportunity",
                title="Google Ads campaign spend has no reported conversions",
                detection=(
                    f"{campaign.get('campaign_name', 'Campaign')}: "
                    f"{campaign['clicks']} clicks, "
                    f"{campaign['cost']:.2f} {campaign.get('currency_code', '')} "
                    "spend and 0 Google Ads-reported conversions."
                ),
                metric=(
                    f"{campaign['clicks']} clicks; "
                    f"{campaign['cost']:.2f} spend; 0 platform conversions"
                ),
                why_it_matters=(
                    "Spend with no platform-reported conversions warrants "
                    "a review of measurement and campaign landing relevance."
                ),
                recommendation=(
                    "Verify conversion tracking and review the campaign "
                    "landing page; this is not evidence that no business "
                    "enquiries occurred."
                ),
                confidence="Moderate",
                confidence_basis=(
                    f"At least {MIN_CHANNEL_SESSIONS} clicks; conversions "
                    "are Google Ads platform-reported only."
                ),
                source="Google Ads · platform reported",
            ))

        cost_per_conversion = []
        for campaign in campaigns:
            conversions = float(campaign.get("conversions", 0))
            if conversions < MIN_CAMPAIGN_CONVERSIONS:
                continue
            cost_per_conversion.append(
                (float(campaign["cost"]) / conversions, campaign)
            )
        if len(cost_per_conversion) >= 2:
            costs = [cost for cost, _ in cost_per_conversion]
            benchmark = median(costs)
            for cost, campaign in cost_per_conversion:
                if cost < benchmark * 0.8:
                    findings.append(_insight(
                        code="ads_campaign_lower_platform_cost",
                        category="finding",
                        severity="positive",
                        title="A campaign has lower platform-reported conversion cost",
                        detection=(
                            f"{campaign.get('campaign_name', 'Campaign')}: "
                            f"{cost:.2f} {campaign.get('currency_code', '')} "
                            f"per Google Ads-reported conversion vs "
                            f"{benchmark:.2f} median."
                        ),
                        metric=(
                            f"{campaign['clicks']} clicks; "
                            f"{campaign['conversions']:.1f} platform conversions; "
                            f"{cost:.2f} cost per platform conversion"
                        ),
                        why_it_matters=(
                            "Relative platform conversion cost can guide a "
                            "review of campaign performance."
                        ),
                        recommendation=(
                            "Review tracking and campaign settings before "
                            "considering a budget change; do not treat platform "
                            "conversions as confirmed enquiries."
                        ),
                        confidence="Moderate",
                        confidence_basis=(
                            f"At least {MIN_CAMPAIGN_CONVERSIONS} platform "
                            "conversions and 20 clicks per compared campaign."
                        ),
                        source="Google Ads · platform reported",
                    ))

    if int(current_metrics.get("sessions", 0)) < MIN_TREND_SESSIONS:
        warnings.append(_insight(
            code="overall_insufficient_sample",
            category="warning",
            severity="caution",
            title="Traffic sample is too small for period comparisons",
            detection=(
                f"{current_metrics.get('sessions', 0)} human sessions were "
                f"recorded in {period_label}."
            ),
            metric=f"{current_metrics.get('sessions', 0)} sessions",
            why_it_matters=(
                "Small samples can produce unstable percentage changes and "
                "misleading conversion comparisons."
            ),
            recommendation=(
                f"Wait for at least {MIN_TREND_SESSIONS} sessions before "
                "using trend-based recommendations."
            ),
            confidence="High",
            confidence_basis=(
                f"Minimum period-comparison sample is {MIN_TREND_SESSIONS} sessions."
            ),
            source="Website analytics",
        ))

    return {
        "engine": "evidence_rules",
        "external_ai_used": False,
        "minimum_samples": {
            "traffic_period": MIN_TREND_SESSIONS,
            "page_or_channel": MIN_PAGE_SESSIONS,
            "quote_starts": MIN_FORM_STARTS,
            "campaign_conversions": MIN_CAMPAIGN_CONVERSIONS,
        },
        "findings": findings,
        "opportunities": opportunities,
        "warnings": warnings,
        "recommended_actions": findings + opportunities,
    }


def build_period_executive_summary(
    period_type,
    start_date,
    end_date,
    current_metrics,
    previous_metrics,
    insights,
    acquisition_sources,
    local_seo_report,
    search_console_report,
    google_ads_report,
):
    period_name = "Weekly" if period_type == "weekly" else "Monthly"
    visitors = int(current_metrics.get("visitors", 0))
    sessions = int(current_metrics.get("sessions", 0))
    page_views = int(current_metrics.get("page_views", 0))
    enquiries = int(current_metrics.get("enquiries", 0))
    previous_sessions = int(previous_metrics.get("sessions", 0))
    session_change = _relative_change(sessions, previous_sessions)
    if session_change is None:
        traffic_summary = (
            f"{sessions:,} human sessions; no percentage comparison is "
            "available from a zero-session prior period."
        )
    else:
        traffic_summary = (
            f"{sessions:,} human sessions, {session_change:+.1f}% versus "
            "the previous equivalent period."
        )

    return {
        "period_type": period_type,
        "period_name": period_name,
        "period_start": start_date.isoformat(),
        "period_end": end_date.isoformat(),
        "generated_by": "evidence_rules",
        "external_ai_used": False,
        "executive_summary": (
            f"{period_name} website intelligence for {start_date:%d %b %Y} "
            f"to {end_date:%d %b %Y}: {visitors:,} unique human visitors, "
            f"{traffic_summary} {page_views:,} page views and "
            f"{enquiries:,} tracked quote/booking request submissions."
        ),
        "traffic_performance": {
            "visitors": visitors,
            "sessions": sessions,
            "page_views": page_views,
            "returning_visitors": int(
                current_metrics.get("returning_visitors", 0)
            ),
            "previous": previous_metrics,
            "session_change_percent": session_change,
        },
        "acquisition_performance": acquisition_sources,
        "lead_conversions": {
            "enquiries": enquiries,
            "quote_starts": int(current_metrics.get("quote_starts", 0)),
            "quote_submissions": int(
                current_metrics.get("quote_submissions", 0)
            ),
            "booking_request_completions": int(
                current_metrics.get("booking_completions", 0)
            ),
            "quote_conversion_rate": current_metrics.get(
                "quote_conversion_rate"
            ),
        },
        "top_service_pages": [
            {
                "path": page.get("path", ""),
                "service": page.get("service", ""),
                "suburb": page.get("suburb", ""),
                "sessions": int(page.get("sessions", 0)),
                "page_views": int(page.get("page_views", 0)),
                "enquiries": int(page.get("enquiries", 0)),
                "conversion_rate": page.get("conversion_rate"),
            }
            for page in local_seo_report.get("pages", [])[:10]
        ],
        "suburb_performance": local_seo_report.get("suburbs", [])[:20],
        "marketing_performance": {
            "search_console": {
                "status": search_console_report.get("status", "unavailable"),
                "clicks": search_console_report.get("clicks"),
                "impressions": search_console_report.get("impressions"),
                "ctr_percent": search_console_report.get("ctr_percent"),
                "average_position": search_console_report.get(
                    "average_position"
                ),
                "data_source": "Google Search Console · provider reported",
            },
            "google_ads": {
                "status": google_ads_report.get("status", "unavailable"),
                "metrics": google_ads_report.get("metrics", {}),
                "campaigns": [
                    {
                        "campaign_name": campaign.get("campaign_name", ""),
                        "clicks": int(campaign.get("clicks", 0)),
                        "impressions": int(campaign.get("impressions", 0)),
                        "cost": float(campaign.get("cost", 0)),
                        "conversions": float(
                            campaign.get("conversions", 0)
                        ),
                        "currency_code": campaign.get("currency_code", ""),
                    }
                    for campaign in google_ads_report.get("campaigns", [])[:20]
                ],
                "data_source": "Google Ads · platform reported",
            },
        },
        "major_changes": insights["findings"],
        "opportunities": insights["opportunities"],
        "warnings": insights["warnings"],
        "recommended_actions": insights["recommended_actions"],
        "confidence_policy": (
            "Changes are rule-generated from stored aggregate analytics. "
            "Low-sample observations are marked insufficient; staff review "
            "is required before taking action."
        ),
    }
