from django.urls import path

from . import marketing_views, views


app_name = "analytics"


urlpatterns = [
    path(
        "integrations/google/<str:provider>/connect/",
        marketing_views.google_marketing_connect,
        name="google_marketing_connect",
    ),
    path(
        "integrations/google/callback/",
        marketing_views.google_marketing_callback,
        name="google_marketing_callback",
    ),

    path(
        "track/",
        views.track_event,
        name="track_event",
    ),

    path(
        "track/search/",
        views.track_search,
        name="track_search",
    ),

    path(
        "dashboard/",
        views.analytics_dashboard,
        name="dashboard",
    ),
    path(
        "dashboard/local-seo/export/",
        views.local_seo_export,
        name="local_seo_export",
    ),
]