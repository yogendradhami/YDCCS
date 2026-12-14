(function () {


"use strict";

const TRACK_URL = "/analytics/track/";
const SEARCH_URL = "/analytics/track/search/";

/*
 * Do not track internal/admin/analytics pages.
 */
const EXCLUDED_PATHS = [
    "/analytics/",
    "/admin/",
    "/dashboard/"
];

function shouldTrack() {
    const path = window.location.pathname;

    return !EXCLUDED_PATHS.some(function (excludedPath) {
        return path.startsWith(excludedPath);
    });
}

if (!shouldTrack()) {
    return;
}

function getPageUrl() {
    return window.location.pathname;
}

function getAcquisitionData() {
    const params = new URLSearchParams(window.location.search);

    return {
        referrer: document.referrer || "",
        utm_source: cleanText(params.get("utm_source"), 255),
        utm_medium: cleanText(params.get("utm_medium"), 255),
        utm_campaign: cleanText(params.get("utm_campaign"), 255),
        visitor_id: getVisitorId()
    };
}

/*
 * Keep tracking requests in order. The first response sets visitor/session
 * cookies; serial requests prevent later events racing ahead without them.
 */
let trackingQueue = Promise.resolve();

function enqueueTrackingRequest(url, payload) {
    trackingQueue = trackingQueue
        .then(function () {
            return fetch(url, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
                credentials: "same-origin",
                body: JSON.stringify(payload),
                keepalive: true
            });
        })
        .then(function (response) {
            if (!response.ok) {
                return;
            }
            return response.json().then(function (result) {
                rememberVisitorId(result.visitor_id);
            });
        })
        .catch(function () {
            // Analytics must never interrupt normal website behaviour.
        });

    return trackingQueue;
}

function createEventId() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
        return window.crypto.randomUUID();
    }

    return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, function (char) {
        const random = Math.random() * 16 | 0;
        return (char === "x" ? random : (random & 3 | 8)).toString(16);
    });
}

function getVisitorId() {
    const storageKey = "ydAnalyticsVisitor";
    const maxAge = 365 * 24 * 60 * 60 * 1000;

    try {
        const stored = JSON.parse(localStorage.getItem(storageKey) || "null");
        const now = Date.now();
        if (
            stored &&
            /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(stored.id || "") &&
            Number.isFinite(stored.lastSeen) &&
            now - stored.lastSeen < maxAge
        ) {
            stored.lastSeen = now;
            localStorage.setItem(storageKey, JSON.stringify(stored));
            return stored.id;
        }

        const id = createEventId();
        localStorage.setItem(storageKey, JSON.stringify({
            id: id,
            lastSeen: now
        }));
        return id;
    } catch (error) {
        return "";
    }
}

function rememberVisitorId(visitorId) {
    if (!/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(visitorId || "")) {
        return;
    }

    try {
        localStorage.setItem("ydAnalyticsVisitor", JSON.stringify({
            id: visitorId,
            lastSeen: Date.now()
        }));
    } catch (error) {
        // The HttpOnly visitor cookie remains the primary identifier.
    }
}

function safePath(value) {
    try {
        const url = new URL(value, window.location.origin);
        if (url.protocol !== "http:" && url.protocol !== "https:") {
            return "";
        }
        return url.pathname;
    } catch (error) {
        return "";
    }
}

function hasSensitiveControls(form) {
    if (!form || !form.querySelectorAll) {
        return false;
    }

    return Array.from(form.querySelectorAll("input, textarea, select")).some(function (field) {
        const identity = [
            field.type,
            field.name,
            field.id,
            field.autocomplete
        ].join(" ").toLowerCase();
        return field.type === "password" ||
            /password|passwd|secret|credit.?card|cc-number|cc-exp|cc-csc|cvv|cvc|payment|bank.?account/.test(identity);
    });
}

function cleanText(value, maxLength) {
    return String(value || "")
        .trim()
        .replace(/\s+/g, " ")
        .substring(0, maxLength || 200);
}

function sendEvent(eventType, element, metadata, idempotencyKey) {

    const payload = Object.assign({
        event_type: eventType,
        page_url: getPageUrl(),
        element: cleanText(element, 500),
        metadata: metadata || {},
        idempotency_key: idempotencyKey || createEventId()
    }, getAcquisitionData());

    enqueueTrackingRequest(TRACK_URL, payload);
}

/*
 * =========================================================
 * SEARCH TRACKING
 * =========================================================
 */

function sendSearch(query) {

    query = cleanText(query, 500);

    if (!query) {
        return;
    }
    if (
        /\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b/.test(query) ||
        query.replace(/\D/g, "").length >= 13 ||
        (query.replace(/\D/g, "").length >= 8 &&
            query.replace(/\D/g, "").length / query.length >= 0.4)
    ) {
        return;
    }

    const now = Date.now();
    const lastSearch = lastTrackedSearch;
    if (
        lastSearch &&
        lastSearch.query === query &&
        lastSearch.pageUrl === getPageUrl() &&
        now - lastSearch.time < 500
    ) {
        return;
    }
    lastTrackedSearch = {
        query: query,
        pageUrl: getPageUrl(),
        time: now
    };

    enqueueTrackingRequest(SEARCH_URL, Object.assign({
        query: query,
        page_url: getPageUrl()
    }, getAcquisitionData()));
}

let lastTrackedSearch = null;

/*
 * Find a search input anywhere on the page.
 */
function getSearchInput(container) {

    if (!container || !container.querySelector) {
        return null;
    }

    const input = container.querySelector(
        'input[type="search"], ' +
        'input[name="q"], ' +
        'input[name="query"], ' +
        'input[name="search"], ' +
        'input[id*="search" i], ' +
        'input[class*="search" i]'
    );
    if (!input || hasSensitiveControls(input.form)) {
        return null;
    }
    return input;
}

/*
 * Track search forms.
 *
 * This works with normal HTML forms and also catches
 * search forms that do not have a specific form ID/name.
 */
function trackSearchForms() {

    document.addEventListener("submit", function (event) {

        const form = event.target;

        if (!form || form.tagName !== "FORM") {
            return;
        }

        const searchInput = getSearchInput(form);

        if (!searchInput) {
            return;
        }

        const query = searchInput.value;

        if (query) {
            sendSearch(query);
        }
    });

    /*
     * Also detect search buttons that may be handled
     * by JavaScript instead of normal form submission.
     */
    document.addEventListener("click", function (event) {

        const target = event.target.closest(
            'button, input[type="submit"], [type="submit"], ' +
            '[data-search], [data-search-submit], ' +
            '.search-button, .search-submit'
        );

        if (!target) {
            return;
        }

        const container =
            target.closest("form") ||
            target.closest(
                ".search, .search-box, .search-container, " +
                ".site-search, .header-search, .search-wrapper"
            ) ||
            target.parentElement;

        const searchInput = getSearchInput(container);

        if (!searchInput) {
            return;
        }

        const query = searchInput.value;

        if (query) {
            sendSearch(query);
        }
    });

    /*
     * Support search fields using Enter even when the
     * surrounding implementation prevents normal submit.
     */
    document.addEventListener("keydown", function (event) {

        if (event.key !== "Enter") {
            return;
        }

        const input = event.target;

        if (!input || !input.matches) {
            return;
        }

        if (
            !input.matches(
                'input[type="search"], ' +
                'input[name="q"], ' +
                'input[name="query"], ' +
                'input[name="search"], ' +
                'input[id*="search" i], ' +
                'input[class*="search" i]'
            )
        ) {
            return;
        }

        const query = input.value;

        if (query) {
            sendSearch(query);
        }
    });
}

/*
 * =========================================================
 * PAGE VIEW
 * =========================================================
 */

function trackPageView() {

    sendEvent("PAGE_VIEW", "", {
        title: document.title.substring(0, 300)
    });
}

/*
 * =========================================================
 * CLICK TRACKING
 * =========================================================
 */

function trackClicks() {

    document.addEventListener("click", function (event) {

        const target = event.target.closest(
            "a, button, [data-analytics]"
        );

        if (!target) {
            return;
        }

        const href = target.getAttribute("href") || "";

        if (hasSensitiveControls(target.closest("form"))) {
            return;
        }

        const analyticsValue =
            target.getAttribute("data-analytics") || "";

        const analyticsName =
            analyticsValue ||
            target.getAttribute("aria-label") ||
            target.getAttribute("title") ||
            target.innerText ||
            "";

        const text = cleanText(analyticsName, 200);

        let eventType = "CLICK";

        /*
         * Phone
         */
        if (href.toLowerCase().startsWith("tel:")) {

            eventType = "PHONE_CLICK";

        }

        /*
         * Email
         */
        else if (href.toLowerCase().startsWith("mailto:")) {

            eventType = "EMAIL_CLICK";

        }

        /*
         * Quote
         */
        else if (
            analyticsValue === "quote" ||
            analyticsValue === "quote-start" ||
            analyticsValue === "quote_start"
        ) {

            eventType = "CTA_CLICK";

        }

        /*
         * Booking
         */
        else if (
            analyticsValue === "booking" ||
            analyticsValue === "booking-start" ||
            analyticsValue === "booking_start"
        ) {

            eventType = "CTA_CLICK";

        }

        /*
         * CTA
         */
        else if (
            analyticsValue === "cta" ||
            analyticsValue === "cta-click" ||
            analyticsValue === "cta_click"
        ) {

            eventType = "CTA_CLICK";

        }

        /*
         * FAQ
         */
        else if (
            target.matches(
                "details summary, .faq-question, [data-faq]"
            )
        ) {

            eventType = "FAQ_OPEN";

        }

        /*
         * Gallery
         */
        else if (
            target.matches(
                "[data-gallery], .gallery-item, .gallery-image"
            )
        ) {

            eventType = "GALLERY_VIEW";

        }

        /*
         * Downloads
         */
        else if (
            href &&
            /\.(pdf|doc|docx|xls|xlsx|csv|zip)$/i.test(href)
        ) {

            eventType = "DOWNLOAD";

        }

        sendEvent(
            eventType,
            text,
            {
                href: safePath(href)
            }
        );
    });
}

/*
 * =========================================================
 * FORM DETECTION
 * =========================================================
 */

function getFormType(form) {

    const value = (
        form.getAttribute("data-analytics-form") ||
        form.getAttribute("data-form-type") ||
        form.id ||
        form.name ||
        form.action ||
        form.className ||
        ""
    ).toLowerCase();

    if (
        value.includes("quote") ||
        value.includes("enquiry") ||
        value.includes("inquiry")
    ) {
        return "quote";
    }

    if (
        value.includes("booking") ||
        value.includes("book")
    ) {
        return "booking";
    }

    if (value.includes("contact")) {
        return "contact";
    }

    return null;
}

function trackForms() {

    const startedForms = new WeakMap();

    function sendFormStart(form, formType) {
        const workflowField = form.elements.namedItem("workflow_key");
        const workflowKey = workflowField && workflowField.value;
        if (startedForms.get(form) === (workflowKey || "")) {
            return;
        }
        startedForms.set(form, workflowKey || "");

        const eventKey = workflowKey &&
            (formType === "quote" || formType === "booking")
            ? formType + ":" + workflowKey
            : "";
        const metadata = {
            form_type: formType,
            form_id: cleanText(form.id || "", 100),
            action: safePath(form.getAttribute("action") || window.location.pathname)
        };

        sendEvent(
            "FORM_START",
            formType,
            metadata,
            eventKey ? eventKey + ":form-start" : ""
        );
        if (formType === "quote") {
            sendEvent(
                "QUOTE_START",
                "quote",
                metadata,
                eventKey ? eventKey + ":start" : ""
            );
        } else if (formType === "booking") {
            sendEvent(
                "BOOKING_START",
                "booking",
                metadata,
                eventKey ? eventKey + ":start" : ""
            );
        }
    }

    document.addEventListener("focusin", function (event) {

        const input = event.target;

        if (!input || !input.closest) {
            return;
        }

        const form = input.closest("form");

        if (!form) {
            return;
        }

        const formType = getFormType(form);

        if (!formType) {
            return;
        }

        sendFormStart(form, formType);
    });

    document.addEventListener("submit", function (event) {

        const form = event.target;

        if (!form || form.tagName !== "FORM") {
            return;
        }

        /*
         * Search forms are handled by trackSearchForms().
         */
        const searchInput = getSearchInput(form);

        if (searchInput) {
            return;
        }

        const formType = getFormType(form);

        if (!formType) {
            return;
        }

        sendFormStart(form, formType);

        const metadata = {
            form_type: formType,
            form_id: cleanText(form.id || "", 100),
            action: safePath(form.getAttribute("action") || window.location.pathname)
        };

        sendEvent("FORM_SUBMIT", formType, metadata);

        if (formType === "booking") {
            const workflowField = form.elements.namedItem("workflow_key");
            const workflowKey = workflowField && workflowField.value;
            if (workflowKey) {
                try {
                    sessionStorage.setItem("ydAnalyticsPendingBooking", JSON.stringify({
                        idempotencyKey: "booking:" + workflowKey,
                        sourcePath: window.location.pathname,
                        createdAt: Date.now()
                    }));
                } catch (error) {
                    // Analytics storage is optional and must not interrupt submission.
                }
            }
        }
    });
}

function trackConfirmedConversions() {
    document.addEventListener("ydAnalyticsConversion", function (event) {
        const detail = event.detail || {};
        if (detail.eventType !== "QUOTE_SUBMIT" || !detail.idempotencyKey) {
            return;
        }
        sendEvent(
            detail.eventType,
            "quote",
            { form_type: "quote" },
            detail.idempotencyKey
        );
    });

    const confirmation = document.querySelector(".analytics-booking-success");
    if (!confirmation) {
        return;
    }

    try {
        const pending = JSON.parse(
            sessionStorage.getItem("ydAnalyticsPendingBooking") || "null"
        );
        sessionStorage.removeItem("ydAnalyticsPendingBooking");
        if (
            pending &&
            pending.idempotencyKey &&
            pending.sourcePath !== window.location.pathname &&
            Date.now() - pending.createdAt < 5 * 60 * 1000
        ) {
            sendEvent(
                "BOOKING_COMPLETE",
                "booking",
                { form_type: "booking" },
                pending.idempotencyKey
            );
        }
    } catch (error) {
        // Analytics storage is optional and must not interrupt page rendering.
    }
}

/*
 * =========================================================
 * SCROLL DEPTH
 * =========================================================
 */

function trackScrollDepth() {

    const milestones = [25, 50, 75, 90];

    const tracked = {};

    function checkScroll() {

        const documentHeight =
            document.documentElement.scrollHeight -
            window.innerHeight;

        if (documentHeight <= 0) {
            return;
        }

        const percentage = Math.round(
            (window.scrollY / documentHeight) * 100
        );

        milestones.forEach(function (milestone) {

            if (
                percentage >= milestone &&
                !tracked[milestone]
            ) {

                tracked[milestone] = true;

                sendEvent(
                    "SCROLL_DEPTH",
                    milestone + "%",
                    {
                        depth: milestone
                    }
                );
            }
        });
    }

    window.addEventListener(
        "scroll",
        checkScroll,
        {
            passive: true
        }
    );
}

/*
 * =========================================================
 * INITIALISE
 * =========================================================
 */

function initialiseAnalytics() {

    trackConfirmedConversions();
    trackPageView();
    trackClicks();
    trackForms();
    trackSearchForms();
    trackScrollDepth();
}

if (document.readyState === "loading") {

    document.addEventListener(
        "DOMContentLoaded",
        initialiseAnalytics
    );

} else {

    initialiseAnalytics();

}


})();
