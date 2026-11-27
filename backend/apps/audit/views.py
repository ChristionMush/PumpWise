from django.conf import settings
from rest_framework.generics import ListAPIView
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsOwner, IsPlatformAdmin

from .models import AuditLog
from .serializers import AuditLogSerializer, PlatformAuditSerializer


class AuditLogListView(ListAPIView):
    """An owner reads their own tenant's audit trail. Scoping is done by RLS."""

    permission_classes = [IsOwner]
    serializer_class = AuditLogSerializer
    queryset = AuditLog.objects.select_related("actor").all()


SUPPORT_WORDS = {
    "support_viewed": "Opened your business's support page",
    "support_password_reset": "Gave {person} a new temporary password",
    "support_signed_out": "Signed {person} out of every phone",
    "owner_password_reset": "Gave the owner a new temporary password",
}


class SupportActivityView(APIView):
    """The owner sees everything platform staff looked at or did in their business, newest first."""

    permission_classes = [IsOwner]

    def get(self, request):
        rows = AuditLog.objects.filter(via_platform=True).order_by("-created_at")[:50]
        return Response([{
            "at": r.created_at,
            "who": settings.BUILT_BY,
            "what": SUPPORT_WORDS.get(r.action, r.action.replace("_", " ").capitalize()).format(person=(r.changes or {}).get("person") or "someone"),
        } for r in rows])


class PlatformAuditListView(ListAPIView):
    """Platform staff's own actions (RLS lets the platform see rows flagged via_platform plus platform-level rows)."""

    permission_classes = [IsPlatformAdmin]
    serializer_class = PlatformAuditSerializer
    queryset = AuditLog.objects.select_related("actor", "tenant").all()
