"""Tests for Weather helper, Daily Market Price Board, Verified Star Reviews, and Role-scoped CSV Exports."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Review, Role, UserProfile, Vegetable
from irrigation.weather import _with_hint, get_farm_weather
from market.models import Listing, Order, OrderStatus, QualityGrade
from waste.models import WasteLot


class NewVivaFeaturesTests(TestCase):
    def setUp(self):
        self.tomato = Vegetable.objects.create(
            code="tomato", name_en="Tomato", name_ta="தக்காளி", shelf_life_hours=36, image_path="images/vegetables/tomato.jpg"
        )
        self.farmer = self._make_user("nf_farmer", Role.FARMER, "Thondamuthur")
        self.buyer = self._make_user("nf_buyer", Role.BUYER, "Gandhipuram")
        self.waste_mgr = self._make_user("nf_waste", Role.WASTE_MANAGER, "Vellalore")
        self.admin = self._make_user("nf_admin", Role.ADMIN, "Coimbatore")

        self.listing1 = Listing.objects.create(
            farmer=self.farmer, vegetable=self.tomato, grade=QualityGrade.A,
            price_per_kg=Decimal("30.00"), initial_qty_kg=Decimal("50.00"), available_qty_kg=Decimal("50.00"),
            village_area="Thondamuthur", expires_at=timezone.now() + timedelta(hours=36),
        )
        self.listing2 = Listing.objects.create(
            farmer=self.farmer, vegetable=self.tomato, grade=QualityGrade.B,
            price_per_kg=Decimal("40.00"), initial_qty_kg=Decimal("30.00"), available_qty_kg=Decimal("30.00"),
            village_area="Thondamuthur", expires_at=timezone.now() + timedelta(hours=36),
        )
        self.order = Order.objects.create(
            listing=self.listing1, buyer=self.buyer, qty_kg=Decimal("5.00"),
            unit_price=Decimal("30.00"), total_price=Decimal("150.00"),
            drop_area="Gandhipuram", status=OrderStatus.DELIVERED, idempotency_key="nf-ord-1",
        )

    def _make_user(self, username, role, village):
        u = User.objects.create_user(username=username, password="Password@123", first_name=username)
        UserProfile.objects.create(user=u, role=role, village_area=village, is_verified=True)
        return u

    def test_price_board_live_min_avg_max(self):
        resp = self.client.get(reverse("market:price_board"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Tomato")
        self.assertContains(resp, "30.00")
        self.assertContains(resp, "35.00")
        self.assertContains(resp, "40.00")

    def test_weather_hint_and_offline_fallback(self):
        rain_hint = _with_hint({"available": True, "temp_c": 26, "rain_chance": 80, "precip_mm": 2.0})
        self.assertEqual(rain_hint["hint_level"], "rain")
        hot_hint = _with_hint({"available": True, "temp_c": 37, "rain_chance": 10, "precip_mm": 0})
        self.assertEqual(hot_hint["hint_level"], "hot")
        with patch("irrigation.weather.urlopen", side_effect=OSError("offline")):
            fb = get_farm_weather(11.0, 76.9)
            self.assertFalse(fb["available"])
            self.assertEqual(fb["hint_level"], "neutral")

    def test_verified_review_updates_seller_rating_and_blocks_invalid(self):
        # Farmer cannot review own order
        self.client.force_login(self.farmer)
        r_deny = self.client.post(reverse("market:submit_review", args=[self.order.pk]), {"rating": "5"})
        self.assertEqual(r_deny.status_code, 403)

        # Buyer reviews delivered order -> updates farmer rating
        self.client.force_login(self.buyer)
        r_ok = self.client.post(
            reverse("market:submit_review", args=[self.order.pk]),
            {"rating": "4", "comment": "Very fresh tomatoes!"},
            follow=True,
        )
        self.assertEqual(r_ok.status_code, 200)
        self.assertTrue(Review.objects.filter(order=self.order, reviewer=self.buyer, rating=4).exists())
        self.farmer.profile.refresh_from_db()
        self.assertEqual(float(self.farmer.profile.rating), 4.0)

        # Duplicate review ignored
        self.client.post(reverse("market:submit_review", args=[self.order.pk]), {"rating": "1"})
        self.assertEqual(Review.objects.filter(order=self.order).count(), 1)

    def test_csv_exports_utf8_bom_and_strict_role_privacy(self):
        # Buyer cannot download farmer or admin CSV
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(reverse("core:export_csv", args=["farmer_sales"])).status_code, 403)
        self.assertEqual(self.client.get(reverse("core:export_csv", args=["admin_revenue"])).status_code, 403)
        self.assertEqual(self.client.get(reverse("core:export_csv", args=["waste_lots"])).status_code, 403)

        # Farmer gets own sales CSV with UTF-8 BOM
        self.client.force_login(self.farmer)
        rf = self.client.get(reverse("core:export_csv", args=["farmer_sales"]))
        self.assertEqual(rf.status_code, 200)
        self.assertTrue(rf.content.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"Tomato", rf.content)
        self.assertEqual(self.client.get(reverse("core:export_csv", args=["admin_revenue"])).status_code, 403)

        # Waste manager gets waste CSV
        WasteLot.objects.create(listing=self.listing1, vegetable=self.tomato, qty_kg=Decimal("5.00"), available_qty_kg=Decimal("5.00"), village_area="Vellalore", source="expiry")
        self.client.force_login(self.waste_mgr)
        rw = self.client.get(reverse("core:export_csv", args=["waste_lots"]))
        self.assertEqual(rw.status_code, 200)
        self.assertIn(b"Vellalore", rw.content)

        # Admin gets revenue CSV
        self.client.force_login(self.admin)
        ra = self.client.get(reverse("core:export_csv", args=["admin_revenue"]))
        self.assertEqual(ra.status_code, 200)
        self.assertTrue(ra.content.startswith(b"\xef\xbb\xbf"))
