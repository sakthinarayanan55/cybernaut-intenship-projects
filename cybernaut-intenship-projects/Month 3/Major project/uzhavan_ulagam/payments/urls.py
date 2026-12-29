from django.urls import path

from payments import views

app_name = "payments"

urlpatterns = [
    path("checkout/<str:tx_type>/<int:object_id>/", views.checkout_view, name="checkout"),
    path("verify/<int:payment_id>/", views.verify_payment_view, name="verify"),
    path("fail/<int:payment_id>/", views.fail_payment_view, name="fail"),
    path("refund/<int:payment_id>/", views.refund_payment_view, name="refund"),
    path("webhook/<str:gateway>/", views.webhook_view, name="webhook"),
    path("history/", views.payment_history_view, name="history"),
    path("invoices/", views.invoices_list_view, name="invoices_list"),
    path("invoices/<int:pk>/", views.invoice_detail_view, name="invoice_detail"),
    path("invoices/<int:pk>/pdf/", views.invoice_pdf_download_view, name="invoice_pdf"),
    path("invoices/<int:pk>/status/", views.invoice_status_api, name="invoice_status"),
]
