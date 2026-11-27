"""Platform staff helping a business: the support page and account fixes. See support.py for what is (not) shown."""
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.accounts.permissions import IsPlatformAdmin
from apps.accounts.utils import generate_temporary_password
from apps.audit import services as audit
from apps.core.db import tenant_scope

from . import support
from .views import _get_tenant


class PlatformSupportView(APIView):
    permission_classes = [IsPlatformAdmin]

    def get(self, request, pk):
        tenant = _get_tenant(pk)
        with tenant_scope(tenant.id):
            data = support.overview()
            support.log_view(actor=request.user, tenant_id=tenant.id, request=request)
        return Response({"tenant": {"id": str(tenant.id), "name": tenant.name, "status": tenant.status}, **data})


class PlatformSupportUserView(APIView):
    """POST .../support/users/<user_id>/reset-password/ or .../sign-out/. Only accounts the owner has left switched on:
    switching an account back on is the owner's decision."""

    permission_classes = [IsPlatformAdmin]
    ACTIONS = ("reset-password", "sign-out")

    def post(self, request, pk, user_id, action):
        if action not in self.ACTIONS:
            raise NotFound()
        tenant = _get_tenant(pk)
        with tenant_scope(tenant.id):
            try:
                user = User.objects.filter(pk=user_id, tenant_id=tenant.id).first()
            except Exception:  # malformed id
                user = None
            if user is None:
                raise NotFound("That person is not in this business.")
            if not user.is_active:
                raise ValidationError({"detail": f"The owner has switched {user.full_name}'s account off. Only the owner can switch it back on, in Settings."})
            if action == "sign-out":
                user.revoke_tokens()
                user.save(update_fields=["token_version", "updated_at"])
                audit.log("support_signed_out", actor=request.user, tenant_id=tenant.id, obj=user, changes={"person": user.full_name}, request=request)
                return Response({"signed_out": user.full_name})
            temporary_password = generate_temporary_password()
            user.set_password(temporary_password)
            user.must_change_password = True
            user.revoke_tokens()
            user.save(update_fields=["password", "must_change_password", "token_version", "updated_at"])
            audit.log("support_password_reset", actor=request.user, tenant_id=tenant.id, obj=user, changes={"person": user.full_name}, request=request)
        response = Response({"credentials": {"login": user.phone or user.email, "temporary_password": temporary_password}})
        response["Cache-Control"] = "no-store"
        return response
