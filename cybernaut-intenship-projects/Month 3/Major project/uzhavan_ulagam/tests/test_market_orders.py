"""Phase 3 tests: farmer listings, explore hub, multi-role booking, transitions, stock return, idempotency."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Role, UserProfile, Vegetable
from market.models import Listing, ListingStatus, Order, OrderStatus, QualityGrade
from market.services import place_order, transition_order
from waste.models import WasteLot


class Phase3MarketTests(TestCase):
    def setUp(self):
        self.tomato = Vegetable.objects.create(
            code="tomato",
            name_en="Tomato",
            name_ta="தக்காளி",
            shelf_life_hours=36,
            image_path="images/vegetables/tomato.svg",
        )
        self.onion = Vegetable.objects.create(
            code="onion",
            name_en="Onion",
            name_ta="வெங்காயம்",
            shelf_life_hours=168,
            image_path="images/vegetables/onion.svg",
        )
        self.farmer1 = self._make_user("f1", Role.FARMER, "Thondamuthur")
        self.farmer2 = self._make_user("f2", Role.FARMER, "Pollachi")
        self.buyer = self._make_user("b1", Role.BUYER, "Gandhipuram")
        self.farm_owner = self._make_user("fo1", Role.FARM_OWNER, "Kinathukadavu", "cattle")

        self.listing = Listing.objects.create(
            farmer=self.farmer1,
            vegetable=self.tomato,
            grade=QualityGrade.A,
            price_per_kg=Decimal("32.00"),
            initial_qty_kg=Decimal("50.00"),
            available_qty_kg=Decimal("50.00"),
            village_area="Thondamuthur",
            expires_at=timezone.now() + timedelta(hours=36),
        )

    def _make_user(self, username, role, village, animal=""):
        u = User.objects.create_user(username=username, password="Password@123", first_name=username)
        UserProfile.objects.create(
            user=u, role=role, village_area=village, farm_animal_type=animal, is_verified=True
        )
        return u

    def test_farmer_creates_listing_with_own_price(self):
        self.client.force_login(self.farmer1)
        resp = self.client.post(
            reverse("market:listing_create"),
            {
                "vegetable_name": "Onion",
                "grade": QualityGrade.B,
                "price_per_kg": "41.50",
                "initial_qty_kg": "30.00",
                "village_area": "Thondamuthur",
                "notes": "Fresh harvest",
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        created = Listing.objects.get(vegetable=self.onion, farmer=self.farmer1)
        self.assertEqual(created.price_per_kg, Decimal("41.50"))
        self.assertEqual(created.available_qty_kg, Decimal("30.00"))

        # Custom typed vegetable name auto-creates a new Vegetable
        resp2 = self.client.post(
            reverse("market:listing_create"),
            {
                "vegetable_name": "Drumstick",
                "grade": QualityGrade.A,
                "price_per_kg": "55.00",
                "initial_qty_kg": "15.00",
                "village_area": "Mettupalayam",
                "notes": "Farm fresh",
            },
            follow=True,
        )
        self.assertEqual(resp2.status_code, 200)
        self.assertTrue(Vegetable.objects.filter(name_en="Drumstick").exists())

    def test_other_farmer_cannot_edit_listing(self):
        self.client.force_login(self.farmer2)
        resp = self.client.get(reverse("market:listing_edit", args=[self.listing.pk]))
        self.assertEqual(resp.status_code, 403)

    def test_animal_farm_owner_can_explore_and_book_vegetables(self):
        self.client.force_login(self.farm_owner)
        self.assertEqual(self.client.get(reverse("core:explore")).status_code, 200)
        self.assertEqual(self.client.get(reverse("market:browse")).status_code, 200)
        resp = self.client.post(
            reverse("market:listing_detail", args=[self.listing.pk]),
            {
                "qty_kg": "10.00",
                "drop_area": "Kinathukadavu Farm",
                "note": "Farm kitchen",
                "idempotency_key": "farm-book-key-1",
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.available_qty_kg, Decimal("40.00"))
        self.assertEqual(Order.objects.get(idempotency_key="farm-book-key-1").buyer, self.farm_owner)

    def test_farmer_cannot_book_own_listing(self):
        with self.assertRaises(ValidationError):
            place_order(
                listing_id=self.listing.pk,
                buyer=self.farmer1,
                qty_kg=Decimal("5.00"),
                drop_area="Thondamuthur",
                idempotency_key="self-buy-key",
            )

    def test_double_submit_idempotency_charges_stock_once(self):
        o1, c1 = place_order(
            listing_id=self.listing.pk,
            buyer=self.buyer,
            qty_kg=Decimal("10.00"),
            drop_area="Gandhipuram",
            idempotency_key="dup-key-123",
        )
        o2, c2 = place_order(
            listing_id=self.listing.pk,
            buyer=self.buyer,
            qty_kg=Decimal("10.00"),
            drop_area="Gandhipuram",
            idempotency_key="dup-key-123",
        )
        self.assertTrue(c1)
        self.assertFalse(c2)
        self.assertEqual(o1.pk, o2.pk)
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.available_qty_kg, Decimal("40.00"))

    def test_reject_before_expiry_returns_stock(self):
        order, _ = place_order(
            listing_id=self.listing.pk,
            buyer=self.buyer,
            qty_kg=Decimal("20.00"),
            drop_area="Gandhipuram",
            idempotency_key="rej-key-1",
        )
        transition_order(order_id=order.pk, actor=self.farmer1, new_status=OrderStatus.REJECTED)
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.available_qty_kg, Decimal("50.00"))
        self.assertEqual(self.listing.reserved_qty_kg, Decimal("0.00"))
        self.assertEqual(WasteLot.objects.count(), 0)

    def test_cancel_after_expiry_moves_stock_to_waste(self):
        order, _ = place_order(
            listing_id=self.listing.pk,
            buyer=self.buyer,
            qty_kg=Decimal("12.00"),
            drop_area="Gandhipuram",
            idempotency_key="exp-cancel-key",
        )
        # Simulate listing having expired after booking
        Listing.objects.filter(pk=self.listing.pk).update(expires_at=timezone.now() - timedelta(minutes=5))
        transition_order(order_id=order.pk, actor=self.buyer, new_status=OrderStatus.CANCELLED)
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.status, ListingStatus.EXPIRED)
        self.assertEqual(WasteLot.objects.filter(listing=self.listing, source="late_cancel").count(), 1)

    def test_invalid_state_transition_blocked(self):
        order, _ = place_order(
            listing_id=self.listing.pk,
            buyer=self.buyer,
            qty_kg=Decimal("5.00"),
            drop_area="Gandhipuram",
            idempotency_key="inv-state-key",
        )
        with self.assertRaises(ValidationError):
            transition_order(order_id=order.pk, actor=self.farmer1, new_status=OrderStatus.DELIVERED)
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.ORDERED)

    def test_price_and_qty_filter_and_privacy(self):
        self.client.force_login(self.buyer)
        resp = self.client.get(reverse("market:browse"), {"veg": "tomato", "max_price": "35"})
        self.assertContains(resp, "Tomato")
        resp_high = self.client.get(reverse("market:browse"), {"max_price": "10"})
        self.assertNotContains(resp_high, self.listing.readable_id)

        order, _ = place_order(
            listing_id=self.listing.pk,
            buyer=self.buyer,
            qty_kg=Decimal("5.00"),
            drop_area="Gandhipuram",
            idempotency_key="priv-key",
        )
        self.client.force_login(self.farmer2)
        self.assertEqual(self.client.get(reverse("market:order_detail", args=[order.pk])).status_code, 403)
