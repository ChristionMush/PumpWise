from django.urls import path

from .views import AuditLogListView, PlatformAuditListView, SupportActivityView

urlpatterns = [
    path("audit/", AuditLogListView.as_view(), name="audit-log"),
    path("support-activity/", SupportActivityView.as_view(), name="support-activity"),
    path("platform/audit/", PlatformAuditListView.as_view(), name="platform-audit"),
]
