"""End-to-end tests for unified payments, webhooks, sequential invoices/PDF, transport filters & booking, and dashboards."""
import hashlib
import hmac
import json
from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Role, UserProfile, Vegetable
from market.models import Listing, Order, OrderStatus, PaymentState, QualityGrade
from market.services import place_order, transition_order
from payments.gateways import get_gateway
from payments.invoices import InvoiceService, amount_to_words_inr
from payments.models import Invoice, InvoiceStatus, InvoiceType, Payment, PaymentStatus, TransactionType
from payments.services import initiate_payment, mark_payment_failed, refund_payment, verify_payment
from transport.models import Vehicle, VehicleBooking, VehicleBookingStatus, VehicleType
from waste.models import ManureListing, ManureType
from waste.services import place_manure_order


class PaymentsInvoicesTransportTests(TestCase):
    def setUp(self):
        self.veg = Vegetable.objects.create(
            code="tomato",
            name_en="Tomato",
            name_ta="தக்காளி",
            shelf_life_hours=36,
            image_path="images/vegetables/tomato.jpg",
        )
        self.farmer = self._make_user("f_pay", Role.FARMER, "Thondamuthur", "98765-11111")
        self.buyer = self._make_user("b_pay", Role.BUYER, "Gandhipuram", "98765-22222", gstin="33AABCB1234D1Z5")
        self.buyer_b2c = self._make_user("b_b2c", Role.BUYER, "RS Puram", "98765-22223")
        self.driver = self._make_user("t_pay", Role.TRANSPORTER, "Ukkadam Hub", "98765-33333", gstin="33AABCT9999E1Z1")
        self.farm_owner = self._make_user("fo_pay", Role.FARM_OWNER, "Pollachi", "98765-44444", animal="cattle")
        self.admin = self._make_user("a_pay", Role.ADMIN, "Central", "98765-00001", is_super=True)

        self.listing = Listing.objects.create(
            farmer=self.farmer,
            vegetable=self.veg,
            grade=QualityGrade.A,
            price_per_kg=Decimal("50.00"),
            initial_qty_kg=Decimal("100.00"),
            available_qty_kg=Decimal("100.00"),
            village_area="Thondamuthur",
            expires_at=timezone.now() + timedelta(hours=36),
        )
        self.manure = ManureListing.objects.create(
            farm_owner=self.farm_owner,
            manure_type=ManureType.CATTLE,
            price_per_kg=Decimal("10.00"),
            initial_qty_kg=Decimal("200.00"),
            available_qty_kg=Decimal("200.00"),
            village_area="Pollachi",
        )
        self.tractor = Vehicle.objects.create(
            transporter=self.driver,
            name="Mahindra Tractor",
            vehicle_number="TN-38-TR-1001",
            vehicle_type=VehicleType.TRACTOR,
            capacity_kg=Decimal("2000.00"),
            rent_per_10km=Decimal("400.00"),
            base_fare=Decimal("250.00"),
            location="Ukkadam Hub",
            is_available=True,
            is_active=True,
        )
        self.busy_harvester = Vehicle.objects.create(
            transporter=self.driver,
            name="Busy Harvester",
            vehicle_number="TN-38-HR-9999",
            vehicle_type=VehicleType.HARVESTER,
            capacity_kg=Decimal("3500.00"),
            rent_per_10km=Decimal("900.00"),
            base_fare=Decimal("1000.00"),
            location="Pollachi",
            is_available=False,
            is_active=True,
        )

    def _make_user(self, username, role, village, phone, gstin="", animal="", is_super=False):
        u = User.objects.create_user(
            username=username,
            password="Password@123",
            first_name=username,
            is_staff=is_super,
            is_superuser=is_super,
        )
        UserProfile.objects.create(
            user=u,
            role=role,
            village_area=village,
            contact_phone=phone,
            gstin=gstin,
            farm_animal_type=animal,
            is_verified=True,
        )
        return u

    def test_payment_verify_idempotent_and_invoice_b2b(self):
        order, _ = place_order(
            listing_id=self.listing.pk,
            buyer=self.buyer,
            qty_kg=Decimal("10.00"),
            drop_area="Gandhipuram",
            idempotency_key="pay-test-ord-1",
        )
        pay1 = initiate_payment(user=self.buyer, target=order, tx_type=TransactionType.VEG_ORDER)
        pay2 = initiate_payment(user=self.buyer, target=order, tx_type=TransactionType.VEG_ORDER)
        self.assertEqual(pay1.pk, pay2.pk)
        self.assertEqual(pay1.amount, Decimal("500.00"))  # server computed 10 * 50

        gw = get_gateway(pay1.gateway)
        sig = gw.expected_signature(pay1.gateway_order_id, "sbx_pay_001")
        p_ok, inv1 = verify_payment(
            payment_id=pay1.pk,
            actor=self.buyer,
            gateway_payment_id="sbx_pay_001",
            gateway_signature=sig,
            method="upi",
            async_invoice_pdf=False,
        )
        self.assertEqual(p_ok.status, PaymentStatus.SUCCESS)
        self.assertIsNotNone(inv1)
        self.assertTrue(inv1.invoice_no.startswith(f"INV-{timezone.now().year}-"))
        self.assertTrue(inv1.is_b2b)
        self.assertEqual(inv1.buyer_snapshot["gstin"], "33AABCB1234D1Z5")
        self.assertEqual(inv1.status, InvoiceStatus.ISSUED)
        self.assertTrue(bool(inv1.file))

        # Re-verifying is idempotent and does NOT create duplicate invoice
        p_dup, inv_dup = verify_payment(
            payment_id=pay1.pk,
            actor=self.buyer,
            gateway_payment_id="sbx_pay_001",
            gateway_signature=sig,
            method="upi",
            async_invoice_pdf=False,
        )
        self.assertEqual(inv1.pk, inv_dup.pk)
        self.assertEqual(Invoice.objects.filter(payment=pay1).count(), 1)

        order.refresh_from_db()
        self.assertTrue(order.is_paid)
        self.assertEqual(order.payment_status, PaymentState.PAID)
        self.assertEqual(order.status, OrderStatus.PAID)

        # Immutable invoice_no check
        orig_no = inv1.invoice_no
        inv1.invoice_no = "TAMPERED-0001"
        inv1.save()
        inv1.refresh_from_db()
        self.assertEqual(inv1.invoice_no, orig_no)

        # PDF download endpoint returns real PDF bytes
        self.client.force_login(self.buyer)
        pdf_resp = self.client.get(reverse("payments:invoice_pdf", args=[inv1.pk]))
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(pdf_resp["Content-Type"], "application/pdf")
        body = b"".join(pdf_resp.streaming_content) if pdf_resp.streaming else pdf_resp.content
        self.assertTrue(body.startswith(b"%PDF-"))

    def test_bad_signature_fails_and_retry_works(self):
        order, _ = place_order(
            listing_id=self.listing.pk,
            buyer=self.buyer_b2c,
            qty_kg=Decimal("4.00"),
            drop_area="RS Puram",
            idempotency_key="bad-sig-ord",
        )
        pay = initiate_payment(user=self.buyer_b2c, target=order, tx_type=TransactionType.VEG_ORDER)
        with self.assertRaises(ValidationError):
            verify_payment(
                payment_id=pay.pk,
                actor=self.buyer_b2c,
                gateway_payment_id="sbx_bad",
                gateway_signature="forged-signature",
                async_invoice_pdf=False,
            )
        pay.refresh_from_db()
        self.assertEqual(pay.status, PaymentStatus.FAILED)

        # Retry succeeds with new payment
        pay_retry = initiate_payment(user=self.buyer_b2c, target=order, tx_type=TransactionType.VEG_ORDER)
        self.assertNotEqual(pay_retry.pk, pay.pk)
        gw = get_gateway(pay_retry.gateway)
        sig = gw.expected_signature(pay_retry.gateway_order_id, "sbx_retry_ok")
        p_ok, inv = verify_payment(
            payment_id=pay_retry.pk,
            actor=self.buyer_b2c,
            gateway_payment_id="sbx_retry_ok",
            gateway_signature=sig,
            async_invoice_pdf=False,
        )
        self.assertEqual(p_ok.status, PaymentStatus.SUCCESS)
        self.assertFalse(inv.is_b2b)

    def test_webhook_signature_verification_and_deduplication(self):
        order, _ = place_order(
            listing_id=self.listing.pk,
            buyer=self.buyer,
            qty_kg=Decimal("5.00"),
            drop_area="Gandhipuram",
            idempotency_key="wh-ord-1",
        )
        pay = initiate_payment(user=self.buyer, target=order, tx_type=TransactionType.VEG_ORDER)
        body = json.dumps({
            "event_id": "evt_unique_1001",
            "event": "payment.captured",
            "payload": {"payment": {"entity": {"order_id": pay.gateway_order_id, "id": "pay_wh_1", "method": "upi"}}},
        }).encode("utf-8")

        # Invalid signature blocked
        bad_resp = self.client.post(
            reverse("payments:webhook", args=["sandbox"]),
            data=body,
            content_type="application/json",
            HTTP_X_WEBHOOK_SIGNATURE="invalid",
        )
        self.assertEqual(bad_resp.status_code, 403)

        # Valid signature succeeds
        valid_sig = hmac.new(settings.RAZORPAY_WEBHOOK_SECRET.encode("utf-8"), body, hashlib.sha256).hexdigest()
        ok_resp = self.client.post(
            reverse("payments:webhook", args=["sandbox"]),
            data=body,
            content_type="application/json",
            HTTP_X_WEBHOOK_SIGNATURE=valid_sig,
        )
        self.assertEqual(ok_resp.status_code, 200)
        pay.refresh_from_db()
        self.assertEqual(pay.status, PaymentStatus.SUCCESS)
        self.assertTrue(Invoice.objects.filter(payment=pay).exists())

        # Duplicate webhook event is safely ignored
        dup_resp = self.client.post(
            reverse("payments:webhook", args=["sandbox"]),
            data=body,
            content_type="application/json",
            HTTP_X_WEBHOOK_SIGNATURE=valid_sig,
        )
        self.assertEqual(dup_resp.status_code, 200)
        self.assertTrue(dup_resp.json().get("duplicate"))

    def test_refund_permissions_and_state(self):
        mo, _ = place_manure_order(
            manure_listing_id=self.manure.pk,
            buyer=self.farmer,
            qty_kg=Decimal("20.00"),
            drop_area="Thondamuthur",
            idempotency_key="rfnd-mo-1",
        )
        pay = initiate_payment(user=self.farmer, target=mo, tx_type=TransactionType.MANURE_ORDER)
        # 20 * 10 = 200 + 5% GST (10) = 210
        self.assertEqual(pay.tax_amount, Decimal("10.00"))
        self.assertEqual(pay.amount, Decimal("210.00"))
        gw = get_gateway(pay.gateway)
        sig = gw.expected_signature(pay.gateway_order_id, "sbx_rfnd_1")
        verify_payment(
            payment_id=pay.pk,
            actor=self.farmer,
            gateway_payment_id="sbx_rfnd_1",
            gateway_signature=sig,
            async_invoice_pdf=False,
        )

        # Outsider buyer cannot refund
        with self.assertRaises(PermissionDenied):
            refund_payment(payment_id=pay.pk, actor=self.buyer)

        # Seller can refund
        refund_payment(payment_id=pay.pk, actor=self.farm_owner, reason="Customer requested")
        pay.refresh_from_db()
        mo.refresh_from_db()
        self.assertEqual(pay.status, PaymentStatus.REFUNDED)
        self.assertEqual(mo.payment_status, PaymentState.REFUNDED)
        self.assertEqual(Invoice.objects.get(payment=pay).status, InvoiceStatus.REFUNDED)

    def test_transport_filters_and_booking_payment_invoice(self):
        self.client.force_login(self.buyer)
        # Default shows ONLY available vehicles
        resp_default = self.client.get(reverse("transport:directory"))
        self.assertContains(resp_default, "TN-38-TR-1001")
        self.assertNotContains(resp_default, "TN-38-HR-9999")

        # All toggle includes busy harvester
        resp_all = self.client.get(reverse("transport:directory"), {"availability": "all"})
        self.assertContains(resp_all, "TN-38-TR-1001")
        self.assertContains(resp_all, "TN-38-HR-9999")

        # Filter by type + capacity + max price
        resp_filt = self.client.get(reverse("transport:directory"), {"type": "tractor", "min_cap": "1500", "max_price": "500"})
        self.assertContains(resp_filt, "TN-38-TR-1001")

        # Book vehicle -> creates VehicleBooking -> payment -> transport invoice with route/vehicle details
        book_resp = self.client.post(
            reverse("transport:book_vehicle", args=[self.tractor.pk]),
            {
                "pickup_location": "Ukkadam Hub",
                "drop_location": "Gandhipuram",
                "distance_km": "20",
                "booking_date": str(date.today()),
                "duration_days": "1",
                "cargo_description": "Tomato crates",
                "idempotency_key": "vbk-test-1",
            },
        )
        self.assertEqual(book_resp.status_code, 302)
        vbk = VehicleBooking.objects.get(idempotency_key="vbk-test-1")
        # 20km / 10km * 400 = 800 base fare
        self.assertEqual(vbk.total_price, Decimal("800.00"))

        pay = initiate_payment(user=self.buyer, target=vbk, tx_type=TransactionType.TRANSPORT_BOOKING)
        # 800 + 5% GST (40) = 840
        self.assertEqual(pay.amount, Decimal("840.00"))
        gw = get_gateway(pay.gateway)
        sig = gw.expected_signature(pay.gateway_order_id, "sbx_vbk_1")
        _p, inv = verify_payment(
            payment_id=pay.pk,
            actor=self.buyer,
            gateway_payment_id="sbx_vbk_1",
            gateway_signature=sig,
            async_invoice_pdf=False,
        )
        self.assertEqual(inv.invoice_type, InvoiceType.TRANSPORT_BOOKING)
        self.assertEqual(inv.meta["vehicle_number"], "TN-38-TR-1001")
        self.assertEqual(inv.meta["pickup_location"], "Ukkadam Hub")
        self.assertEqual(inv.meta["drop_location"], "Gandhipuram")

    def test_order_filters_pagination_and_dashboards(self):
        # Paid order transition check
        o1, _ = place_order(
            listing_id=self.listing.pk,
            buyer=self.buyer,
            qty_kg=Decimal("5.00"),
            drop_area="Gandhipuram",
            idempotency_key="dash-ord-1",
        )
        transition_order(order_id=o1.pk, actor=self.farmer, new_status=OrderStatus.ACCEPTED)
        # Check orders list filter & search
        self.client.force_login(self.farmer)
        resp = self.client.get(reverse("market:orders_list"), {"status": "accepted", "q": o1.readable_id})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, o1.readable_id)

        # Check all role dashboards render cleanly with aggregates
        for user, url_name in [
            (self.buyer, "core:buyer_home"),
            (self.farmer, "core:farmer_home"),
            (self.driver, "core:transporter_home"),
            (self.admin, "core:admin_home"),
        ]:
            self.client.force_login(user)
            r = self.client.get(reverse(url_name))
            self.assertEqual(r.status_code, 200, f"Dashboard failed: {url_name}")

        self.assertEqual(amount_to_words_inr(Decimal("1250.50")), "Rupees One Thousand Two Hundred Fifty and Fifty Paise Only")
