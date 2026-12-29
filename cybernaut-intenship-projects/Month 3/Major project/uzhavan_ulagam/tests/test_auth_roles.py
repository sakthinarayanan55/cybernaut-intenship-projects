"""Phase 2 tests: auth, all 6 role dashboards, direct URL bypass, DB constraints, and EN/TA switch."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from core.models import AuditResult, Role, StatusHistory, UserProfile, Vegetable
from market.models import Listing, QualityGrade
from transport.models import Trip, TripServiceType, Vehicle, VehicleType


class Phase2CoreTests(TestCase):
    def setUp(self):
        self.password = "TestPass@123"
        self.tomato = Vegetable.objects.create(
            code="tomato",
            name_en="Tomato",
            name_ta="தக்காளி",
            shelf_life_hours=36,
            image_path="images/vegetables/tomato.svg",
        )
        self.users = {}
        for role_val, username in [
            (Role.FARMER, "f1"),
            (Role.BUYER, "b1"),
            (Role.TRANSPORTER, "t1"),
            (Role.WASTE_MANAGER, "w1"),
            (Role.FARM_OWNER, "fo1"),
            (Role.ADMIN, "a1"),
        ]:
            u = User.objects.create_user(
                username=username,
                password=self.password,
                first_name=f"User {username}",
                is_staff=(role_val == Role.ADMIN),
                is_superuser=(role_val == Role.ADMIN),
            )
            UserProfile.objects.create(
                user=u,
                role=role_val,
                village_area="Demo Village",
                farm_animal_type="cattle" if role_val == Role.FARM_OWNER else "",
                is_verified=True,
            )
            self.users[role_val] = u

    def test_each_role_opens_own_dashboard(self):
        url_map = {
            Role.FARMER: "core:farmer_home",
            Role.BUYER: "core:buyer_home",
            Role.TRANSPORTER: "core:transporter_home",
            Role.WASTE_MANAGER: "core:waste_home",
            Role.FARM_OWNER: "core:farm_home",
            Role.ADMIN: "core:admin_home",
        }
        for role_val, url_name in url_map.items():
            self.client.force_login(self.users[role_val])
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200, f"{role_val} failed own dashboard")
            self.assertContains(resp, "உழவன் உலகம்")

    def test_direct_url_bypass_blocked_and_logged(self):
        self.client.force_login(self.users[Role.BUYER])
        for forbidden in ["core:farmer_home", "core:waste_home", "core:farm_home", "core:audit_logs"]:
            resp = self.client.get(reverse(forbidden))
            self.assertEqual(resp.status_code, 403, f"Buyer should be denied {forbidden}")

        denied_count = StatusHistory.objects.filter(
            actor=self.users[Role.BUYER],
            result=AuditResult.DENIED,
        ).count()
        self.assertEqual(denied_count, 4)

    def test_language_switch_renders_tamil(self):
        resp = self.client.post(
            reverse("set_language"),
            {"language": "ta", "next": reverse("core:landing")},
            follow=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "தக்காளி")
        self.assertContains(resp, "உள்நுழை")
        self.assertEqual(self.client.cookies["uu_lang"].value, "ta")

    def test_negative_price_and_stock_rejected_by_db(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Listing.objects.create(
                    farmer=self.users[Role.FARMER],
                    vegetable=self.tomato,
                    grade=QualityGrade.A,
                    price_per_kg=Decimal("-10.00"),
                    initial_qty_kg=Decimal("20.00"),
                    available_qty_kg=Decimal("20.00"),
                    village_area="Demo Village",
                )

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Listing.objects.create(
                    farmer=self.users[Role.FARMER],
                    vegetable=self.tomato,
                    grade=QualityGrade.A,
                    price_per_kg=Decimal("30.00"),
                    initial_qty_kg=Decimal("10.00"),
                    available_qty_kg=Decimal("15.00"),
                    village_area="Demo Village",
                )

    def test_trip_requires_exactly_one_target(self):
        vehicle = Vehicle.objects.create(
            transporter=self.users[Role.TRANSPORTER],
            vehicle_number="TN-01-TEST-1",
            vehicle_type=VehicleType.MINI_TRUCK,
            capacity_kg=Decimal("500.00"),
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Trip.objects.create(
                    service_type=TripServiceType.VEG_ORDER,
                    transporter=self.users[Role.TRANSPORTER],
                    vehicle=vehicle,
                    pickup_area="A",
                    pickup_lat=Decimal("11.000000"),
                    pickup_lng=Decimal("76.950000"),
                    drop_area="B",
                    drop_lat=Decimal("11.020000"),
                    drop_lng=Decimal("76.970000"),
                )

    def test_register_cannot_pick_admin_role(self):
        resp = self.client.post(
            reverse("core:register"),
            {
                "username": "hacker_admin",
                "first_name": "Try Admin",
                "role": Role.ADMIN,
                "village_area": "Town",
                "password1": "StrongPass#2026",
                "password2": "StrongPass#2026",
            },
        )
        self.assertEqual(resp.status_code, 200)  # form validation error
        self.assertFalse(User.objects.filter(username="hacker_admin").exists())

    def test_farm_owner_register_requires_animal_type(self):
        resp = self.client.post(
            reverse("core:register"),
            {
                "username": "new_farm",
                "first_name": "Farm Demo",
                "role": Role.FARM_OWNER,
                "village_area": "Annur",
                "farm_animal_type": "",
                "password1": "StrongPass#2026",
                "password2": "StrongPass#2026",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(User.objects.filter(username="new_farm").exists())
