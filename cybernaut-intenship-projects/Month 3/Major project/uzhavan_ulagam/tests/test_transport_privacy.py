"""Phase 6 tests: transport directory for all roles, contact numbers, trip privacy, status sync, and live pings."""
import json
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Role, UserProfile, Vegetable
from market.models import Listing, OrderStatus, QualityGrade
from market.services import place_order, transition_order
from transport.models import TripStatus, Vehicle, VehicleType
from transport.services import assign_trip, record_location_ping, update_trip_status


class Phase6TransportTests(TestCase):
    def setUp(self):
        self.tomato = Vegetable.objects.create(
            code="tomato",
            name_en="Tomato",
            name_ta="தக்காளி",
            shelf_life_hours=36,
            image_path="images/vegetables/tomato.jpg",
        )
        self.farmer = self._make_user("f1", Role.FARMER, "Thondamuthur", "98765-10001")
        self.buyer = self._make_user("b1", Role.BUYER, "Gandhipuram", "98765-20001")
        self.outsider = self._make_user("b2", Role.BUYER, "RS Puram", "98765-20002")
        self.driver = self._make_user("t1", Role.TRANSPORTER, "Ukkadam Hub", "98765-30001")
        self.farm_owner = self._make_user("fo1", Role.FARM_OWNER, "Kinathukadavu", "98765-50001", "cattle")

        self.vehicle = Vehicle.objects.create(
            transporter=self.driver,
            vehicle_number="TN-01-UU-1001",
            vehicle_type=VehicleType.MINI_TRUCK,
            capacity_kg=Decimal("1000.00"),
        )
        self.listing = Listing.objects.create(
            farmer=self.farmer,
            vegetable=self.tomato,
            grade=QualityGrade.A,
            price_per_kg=Decimal("30.00"),
            initial_qty_kg=Decimal("40.00"),
            available_qty_kg=Decimal("40.00"),
            village_area="Thondamuthur",
            expires_at=timezone.now() + timedelta(hours=36),
        )

    def _make_user(self, username, role, village, phone, animal=""):
        u = User.objects.create_user(username=username, password="Password@123", first_name=username)
        UserProfile.objects.create(
            user=u, role=role, village_area=village, contact_phone=phone, farm_animal_type=animal, is_verified=True
        )
        return u

    def test_all_roles_can_view_transport_directory_and_contacts(self):
        for user in (self.farmer, self.buyer, self.farm_owner):
            self.client.force_login(user)
            resp = self.client.get(reverse("transport:directory"))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, "98765-30001")
            self.assertContains(resp, "TN-01-UU-1001")

    def test_trip_privacy_status_sync_and_gps_ping(self):
        order, _ = place_order(
            listing_id=self.listing.pk,
            buyer=self.buyer,
            qty_kg=Decimal("10.00"),
            drop_area="Gandhipuram",
            idempotency_key="trp-order-1",
        )
        transition_order(order_id=order.pk, actor=self.farmer, new_status=OrderStatus.ACCEPTED)
        trip = assign_trip(actor=self.farmer, service_type="veg_order", target_id=order.pk, vehicle_id=self.vehicle.pk)

        # Outsider blocked (403)
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(reverse("transport:trip_detail", args=[trip.pk])).status_code, 403)

        # Buyer & driver allowed, see phone numbers
        self.client.force_login(self.buyer)
        resp = self.client.get(reverse("transport:trip_detail", args=[trip.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "98765-30001")
        self.assertContains(resp, "98765-10001")

        # Driver advances full trip -> syncs Order to Delivered and closes reserved stock
        update_trip_status(trip_id=trip.pk, actor=self.driver, new_status=TripStatus.PICKED_UP)
        update_trip_status(trip_id=trip.pk, actor=self.driver, new_status=TripStatus.IN_TRANSIT)
        update_trip_status(trip_id=trip.pk, actor=self.driver, new_status=TripStatus.DELIVERED)
        order.refresh_from_db()
        self.listing.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.DELIVERED)
        self.assertEqual(self.listing.reserved_qty_kg, Decimal("0.00"))

        # Driver ping updates live coordinates
        self.client.force_login(self.driver)
        ping_resp = self.client.post(
            reverse("transport:trip_ping", args=[trip.pk]),
            data=json.dumps({"lat": 11.0123, "lng": 76.9654, "source": "simulation"}),
            content_type="application/json",
        )
        self.assertEqual(ping_resp.status_code, 200)
        self.driver.profile.refresh_from_db()
        self.assertAlmostEqual(float(self.driver.profile.base_lat), 11.0123, places=3)

    def test_add_vehicle_with_rent_per_10km(self):
        self.client.force_login(self.driver)
        resp = self.client.post(
            reverse("transport:add_vehicle"),
            {
                "vehicle_number": "TN-38-RENT-99",
                "vehicle_type": VehicleType.MINI_TRUCK,
                "capacity_kg": "1500",
                "rent_per_10km": "420",
            },
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        v = Vehicle.objects.get(vehicle_number="TN-38-RENT-99")
        self.assertEqual(v.rent_per_10km, Decimal("420.00"))
        self.assertContains(resp, "420")

        # Negative rent must be rejected
        self.client.post(
            reverse("transport:add_vehicle"),
            {
                "vehicle_number": "TN-38-BAD-01",
                "vehicle_type": VehicleType.PICKUP_VAN,
                "capacity_kg": "500",
                "rent_per_10km": "-50",
            },
        )
        self.assertFalse(Vehicle.objects.filter(vehicle_number="TN-38-BAD-01").exists())
