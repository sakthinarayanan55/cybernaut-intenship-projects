"""Phase 4 & 5 tests: auto-expiry (36h tomato, idempotent, sold untouched), waste sorting, compost safety, manure orders, photo uploads."""
import base64
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Role, UserProfile, Vegetable
from core.uploads import encode_uploaded_photo
from market.models import Listing, ListingStatus, QualityGrade
from market.services import place_order
from waste.models import (
    FarmRequestStatus,
    ManureListing,
    ManureOrder,
    ManureType,
    WasteDisposition,
    WasteLot,
    WasteStatus,
)
from waste.services import (
    expire_overdue_listings,
    place_manure_order,
    request_waste_feed,
    sort_waste_lot,
    transition_farm_request,
    transition_manure_order,
)


class Phase5WasteManureTests(TestCase):
    def setUp(self):
        self.tomato = Vegetable.objects.create(
            code="tomato",
            name_en="Tomato",
            name_ta="தக்காளி",
            shelf_life_hours=36,
            image_path="images/vegetables/tomato.jpg",
        )
        self.farmer = self._make_user("f1", Role.FARMER, "Thondamuthur")
        self.buyer = self._make_user("b1", Role.BUYER, "Gandhipuram")
        self.waste_mgr = self._make_user("w1", Role.WASTE_MANAGER, "Vellalore")
        self.farm_owner = self._make_user("fo1", Role.FARM_OWNER, "Kinathukadavu", "cattle")

    def _make_user(self, username, role, village, animal=""):
        u = User.objects.create_user(username=username, password="Password@123", first_name=username)
        UserProfile.objects.create(
            user=u, role=role, village_area=village, farm_animal_type=animal, is_verified=True
        )
        return u

    def test_tomato_expires_at_36_hours_and_reserved_stock_not_moved(self):
        listing = Listing.objects.create(
            farmer=self.farmer,
            vegetable=self.tomato,
            grade=QualityGrade.A,
            price_per_kg=Decimal("30.00"),
            initial_qty_kg=Decimal("50.00"),
            available_qty_kg=Decimal("50.00"),
            village_area="Thondamuthur",
            expires_at=timezone.now() + timedelta(hours=36),
        )
        # Buyer reserves 20 kg (unsold remains 30 kg)
        place_order(
            listing_id=listing.pk,
            buyer=self.buyer,
            qty_kg=Decimal("20.00"),
            drop_area="Gandhipuram",
            idempotency_key="reserve-before-exp",
        )
        # Advance past 36h expiry
        Listing.objects.filter(pk=listing.pk).update(expires_at=timezone.now() - timedelta(minutes=1))

        moved = expire_overdue_listings()
        self.assertEqual(moved, 1)

        # Running twice is strictly idempotent (0 duplicates!)
        moved_again = expire_overdue_listings()
        self.assertEqual(moved_again, 0)
        self.assertEqual(WasteLot.objects.filter(listing=listing).count(), 1)

        lot = WasteLot.objects.get(listing=listing)
        self.assertEqual(lot.qty_kg, Decimal("30.00"))
        listing.refresh_from_db()
        self.assertEqual(listing.reserved_qty_kg, Decimal("20.00"))
        self.assertEqual(listing.available_qty_kg, Decimal("0.00"))
        self.assertEqual(listing.status, ListingStatus.EXPIRED)

    def test_compost_only_lot_cannot_be_requested_as_feed(self):
        listing = Listing.objects.create(
            farmer=self.farmer,
            vegetable=self.tomato,
            grade=QualityGrade.C,
            price_per_kg=Decimal("10.00"),
            initial_qty_kg=Decimal("20.00"),
            available_qty_kg=Decimal("0.00"),
            village_area="Thondamuthur",
            expires_at=timezone.now() - timedelta(hours=1),
            waste_moved=True,
            status=ListingStatus.EXPIRED,
        )
        lot = WasteLot.objects.create(
            listing=listing,
            source="expiry",
            vegetable=self.tomato,
            qty_kg=Decimal("20.00"),
            available_qty_kg=Decimal("20.00"),
            grade_from_listing="C",
            village_area="Vellalore",
        )
        sort_waste_lot(
            lot_id=lot.pk,
            actor=self.waste_mgr,
            disposition=WasteDisposition.COMPOST_ONLY,
            mark_composted=True,
        )
        with self.assertRaises(ValidationError):
            request_waste_feed(
                lot_id=lot.pk,
                requester=self.farm_owner,
                qty_kg=Decimal("5.00"),
                drop_area="Kinathukadavu",
                idempotency_key="bad-compost-req",
            )

    def test_everyone_can_view_waste_store_and_request_feed_safe(self):
        listing = Listing.objects.create(
            farmer=self.farmer,
            vegetable=self.tomato,
            grade=QualityGrade.C,
            price_per_kg=Decimal("12.00"),
            initial_qty_kg=Decimal("30.00"),
            available_qty_kg=Decimal("0.00"),
            village_area="Thondamuthur",
            expires_at=timezone.now() - timedelta(hours=1),
            waste_moved=True,
            status=ListingStatus.EXPIRED,
        )
        lot = WasteLot.objects.create(
            listing=listing,
            source="expiry",
            vegetable=self.tomato,
            qty_kg=Decimal("30.00"),
            available_qty_kg=Decimal("30.00"),
            grade_from_listing="C",
            village_area="Vellalore",
        )
        sort_waste_lot(
            lot_id=lot.pk,
            actor=self.waste_mgr,
            disposition=WasteDisposition.FEED_SAFE,
            suitable_animals=["cattle", "goat"],
        )
        self.client.force_login(self.buyer)
        self.assertEqual(self.client.get(reverse("waste:store")).status_code, 200)
        fr, created = request_waste_feed(
            lot_id=lot.pk,
            requester=self.buyer,
            qty_kg=Decimal("10.00"),
            drop_area="Gandhipuram",
            idempotency_key="open-feed-req-1",
        )
        self.assertTrue(created)
        transition_farm_request(req_id=fr.pk, actor=self.waste_mgr, new_status=FarmRequestStatus.APPROVED)
        fr.refresh_from_db()
        self.assertEqual(fr.status, FarmRequestStatus.APPROVED)

    def test_manure_listing_order_and_reject_returns_stock(self):
        ml = ManureListing.objects.create(
            farm_owner=self.farm_owner,
            manure_type=ManureType.CATTLE,
            price_per_kg=Decimal("8.00"),
            initial_qty_kg=Decimal("100.00"),
            available_qty_kg=Decimal("100.00"),
            village_area="Kinathukadavu",
        )
        order, created = place_manure_order(
            manure_listing_id=ml.pk,
            buyer=self.farmer,
            qty_kg=Decimal("25.00"),
            drop_area="Thondamuthur",
            idempotency_key="manure-key-1",
        )
        self.assertTrue(created)
        ml.refresh_from_db()
        self.assertEqual(ml.available_qty_kg, Decimal("75.00"))
        transition_manure_order(order_id=order.pk, actor=self.farm_owner, new_status="rejected")
        ml.refresh_from_db()
        self.assertEqual(ml.available_qty_kg, Decimal("100.00"))

    def test_photo_upload_validates_magic_bytes(self):
        # Fake PNG header should be rejected
        bad_url = "data:image/png;base64," + base64.b64encode(b"not-a-real-image").decode("ascii")
        with self.assertRaises(ValidationError):
            encode_uploaded_photo(resized_data_url=bad_url)

        # Real minimal JPEG magic bytes pass
        good_url = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0demo").decode("ascii")
        encoded = encode_uploaded_photo(resized_data_url=good_url)
        self.assertTrue(encoded.startswith("data:image/jpeg;base64,"))

    def test_poll_endpoint_returns_live_counts(self):
        resp = self.client.get(reverse("api_poll"))
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertIn("market_count", data)
        self.assertIn("waste_count", data)
        self.assertIn("manure_count", data)
