from django.urls import path

from . import views

urlpatterns = [
    path("reports/daily-sales/", views.DailySalesView.as_view()),
    path("reconciliation/tanks/", views.TankReconciliationView.as_view()),
    path("reconciliation/cash/", views.CashReconciliationView.as_view()),
    path("reports/attendants/", views.AttendantReportView.as_view()),
    path("reports/dip-history/", views.TankHistoryView.as_view()),
    path("reports/dip-history/export/", views.DipExportView.as_view()),
    path("reports/accounting-pack/", views.AccountingPackView.as_view()),
    path("reports/daily/", views.DailyReportView.as_view()),
    path("reports/days/", views.DaysReportView.as_view()),
    path("reports/pumps/", views.PumpReportView.as_view()),
    path("reports/day-log/", views.DayLogView.as_view()),
    path("reports/fuel/", views.FuelReportView.as_view()),
    path("reports/fuel/export/", views.FuelReportExportView.as_view()),
    path("reports/fuel/start/", views.FuelReportStartView.as_view()),
]
