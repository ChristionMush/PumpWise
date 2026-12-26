"""Platform staff correct a business's meter and dip readings, add missing or old ones, and import old shifts for it.

Unlike the support page (support.py), these screens show the business's numbers: a reading can't be corrected without
seeing it. So each look is written to the business's audit log (once per half hour), and so is every change, with
its reason; the owner sees both under support activity. The work itself is in apps/operations/corrections.py.
"""
from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.http import HttpResponse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from rest_framework import status
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsPlatformAdmin
from apps.core.db import tenant_scope
from apps.operations import corrections, imports
from apps.operations.dayclose import correct_close
from apps.operations.models import DayClose, PumpMeterReading, Shift, TankReading
from apps.stations.models import Nozzle, Station, Tank

from . import support
from .views import _get_tenant


def _get(source, pk, what):
    """One row of the business (a model or a queryset), or 404: RLS keeps another business's rows out of sight."""
    rows = source.objects.all() if hasattr(source, "objects") else source
    try:
        obj = rows.filter(pk=pk).first() if pk else None
    except (DjangoValidationError, ValueError):
        obj = None
    if obj is None:
        raise NotFound(f"No such {what} at this business.")
    return obj


def _decimal(data, key, *, required=False):
    value = data.get(key)
    if value in (None, ""):
        if required:
            raise ValidationError({key: "Enter a number."})
        return None
    try:
        number = Decimal(str(value).replace(",", ""))
    except InvalidOperation:
        raise ValidationError({key: "Enter a number."}) from None
    if not number.is_finite():
        raise ValidationError({key: "Enter a number."})
    return number


def _moment(data, key, *, required=False):
    """A time as the business keeps it: a naive '2026-12-20T14:30' is local time (Harare), as the screen shows."""
    value = data.get(key)
    if value in (None, ""):
        if required:
            raise ValidationError({key: "Enter the date and time."})
        return None
    parsed = parse_datetime(str(value))
    if parsed is None:
        raise ValidationError({key: "Enter the date and time."})
    return timezone.make_aware(parsed) if timezone.is_naive(parsed) else parsed


def _range(params):
    today = timezone.localdate()
    first = parse_date(params.get("from") or "") or today - timedelta(days=6)
    last = parse_date(params.get("to") or "") or today
    if last < first:
        raise ValidationError({"to": "The last day is before the first."})
    if (last - first).days >= corrections.MAX_DAYS:
        raise ValidationError({"to": f"Look at {corrections.MAX_DAYS} days or fewer at a time."})
    start = timezone.make_aware(datetime.combine(first, time.min))
    return first, last, start, start + timedelta(days=(last - first).days + 1)


class _Scoped(APIView):
    """Runs the request inside one business's database context, all or nothing."""

    permission_classes = [IsPlatformAdmin]

    def scoped(self, pk, work):
        tenant = _get_tenant(pk)
        with transaction.atomic(), tenant_scope(tenant.id):
            return work(tenant)


class PlatformReadingsView(_Scoped):
    """GET ?station=&from=YYYY-MM-DD&to=YYYY-MM-DD: every shift's meter numbers, the dips and the day closes at a
    station over up to 31 days (default: the last 7). Without a station, the first one."""

    def get(self, request, pk):
        def work(tenant):
            stations = list(Station.objects.order_by("name"))
            data = {"tenant": {"id": str(tenant.id), "name": tenant.name}, "stations": [{"id": str(s.pk), "name": s.name} for s in stations]}
            if not stations:
                return Response({**data, "station": None})
            wanted = request.query_params.get("station")
            station = _get(Station, wanted, "station") if wanted else stations[0]
            first, last, start, end = _range(request.query_params)
            support.log_view(actor=request.user, tenant_id=tenant.id, request=request, action="readings_viewed")
            return Response({**data, "station": str(station.pk), "from": first.isoformat(), "to": last.isoformat(),
                             **corrections.readings(station, start, end)})

        return self.scoped(pk, work)


class PlatformMeterAddView(_Scoped):
    """POST {shift, nozzle, kind: start|end, reading, reading_at?, reason}: a meter number that was never entered."""

    def post(self, request, pk):
        def work(tenant):
            d = request.data
            shift = _get(Shift, d.get("shift"), "shift")
            nozzle = _get(Nozzle.objects.select_related("pump"), d.get("nozzle"), "pump nozzle")
            row = corrections.add_meter(actor=request.user, shift=shift, nozzle=nozzle, kind=d.get("kind"), value=_decimal(d, "reading", required=True),
                                        at=_moment(d, "reading_at"), reason=d.get("reason"), request=request)
            return Response({"id": str(row.pk), "reading": str(row.reading)}, status=status.HTTP_201_CREATED)

        return self.scoped(pk, work)


class PlatformMeterFixView(_Scoped):
    """PATCH {reading, reason}: correct a start, handover or end number."""

    def patch(self, request, pk, reading_id):
        def work(tenant):
            row = _get(PumpMeterReading.objects.select_related("shift__station", "nozzle__pump"), reading_id, "meter reading")
            row = corrections.fix_meter(actor=request.user, reading=row, value=_decimal(request.data, "reading", required=True),
                                        reason=request.data.get("reason"), request=request)
            return Response({"id": str(row.pk), "reading": str(row.reading)})

        return self.scoped(pk, work)


class PlatformDipAddView(_Scoped):
    """POST {tank, dip_mm?, litres?, reading_at, reason}: a dip that was never entered. With only dip_mm, the tank's
    chart gives the litres."""

    def post(self, request, pk):
        def work(tenant):
            d = request.data
            tank = _get(Tank.objects.select_related("station"), d.get("tank"), "tank")
            row = corrections.add_dip(actor=request.user, tank=tank, dip_mm=_decimal(d, "dip_mm"), litres=_decimal(d, "litres"),
                                      at=_moment(d, "reading_at", required=True), reason=d.get("reason"), request=request)
            return Response({"id": str(row.pk), "litres": str(row.litres)}, status=status.HTTP_201_CREATED)

        return self.scoped(pk, work)


class PlatformDipFixView(_Scoped):
    """PATCH {dip_mm?, litres?, reading_at?, reason}: correct a dip. POST .../remove/ {reason}: take it away."""

    def patch(self, request, pk, dip_id):
        def work(tenant):
            d = request.data
            dip = _get(TankReading.objects.select_related("tank__station"), dip_id, "dip")
            dip = corrections.fix_dip(actor=request.user, dip=dip, dip_mm=_decimal(d, "dip_mm"), litres=_decimal(d, "litres"),
                                      at=_moment(d, "reading_at"), reason=d.get("reason"), request=request)
            return Response({"id": str(dip.pk), "litres": str(dip.litres)})

        return self.scoped(pk, work)

    def post(self, request, pk, dip_id):
        def work(tenant):
            dip = _get(TankReading.objects.select_related("tank__station"), dip_id, "dip")
            corrections.remove_dip(actor=request.user, dip=dip, reason=request.data.get("reason"), request=request)
            return Response(status=status.HTTP_204_NO_CONTENT)

        return self.scoped(pk, work)


class PlatformDayCloseFixView(_Scoped):
    """PATCH {meters: [{nozzle, reading}], dips: [{tank, dip_mm?, litres?}], reason}: correct any day's close."""

    def patch(self, request, pk, close_id):
        def work(tenant):
            d = request.data
            close = _get(DayClose.objects.select_related("station"), close_id, "day close")
            meters = [{"nozzle": _get(Nozzle, m.get("nozzle"), "pump nozzle"), "reading": _decimal(m, "reading", required=True)}
                      for m in d.get("meters") or []]
            dips = [{"tank": _get(Tank, x.get("tank"), "tank"), "dip_mm": _decimal(x, "dip_mm"), "litres": _decimal(x, "litres")}
                    for x in d.get("dips") or []]
            correct_close(user=request.user, close=close, dips=dips, meters=meters, note=d.get("reason") or "", request=request, platform=True)
            return Response({"id": str(close.pk)})

        return self.scoped(pk, work)


class PlatformImportView(_Scoped):
    """POST multipart {meters, cash?, commit, reason}: the owner's old-shift import (imports.py), done for the business.
    Without commit it only checks the files. The reason is needed to save."""

    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, pk):
        if "meters" not in request.FILES:
            return Response({"errors": [{"file": "meters", "row": None, "message": "Choose the meters file."}]}, status=status.HTTP_400_BAD_REQUEST)
        commit = str(request.data.get("commit", "")).lower() in ("1", "true", "yes")
        reason = (request.data.get("reason") or "").strip()[:500]
        if commit and not reason:
            raise ValidationError({"reason": "Say why: the owner sees it beside the import."})

        def work(tenant):
            try:
                summary = imports.import_shifts(user=request.user, meters=request.FILES["meters"], cash=request.FILES.get("cash"), commit=commit,
                                                request=request, tenant_id=tenant.id, reason=reason)
            except imports.ImportProblems as problems:
                return Response({"errors": problems.items}, status=status.HTTP_400_BAD_REQUEST)
            return Response(summary, status=status.HTTP_201_CREATED if commit else status.HTTP_200_OK)

        return self.scoped(pk, work)


class PlatformImportTemplateView(_Scoped):
    """GET ?file=meters|cash: the import templates, with the business's stations, pumps and nozzles."""

    def get(self, request, pk):
        kind = "cash" if request.query_params.get("file") == "cash" else "meters"

        def work(tenant):
            resp = HttpResponse(imports.template_csv(kind), content_type="text/csv; charset=utf-8")
            resp["Content-Disposition"] = f'attachment; filename="{kind}-template.csv"'
            return resp

        return self.scoped(pk, work)
