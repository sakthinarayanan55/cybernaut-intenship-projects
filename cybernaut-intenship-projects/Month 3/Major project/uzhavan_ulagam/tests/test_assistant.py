"""Tests for upgraded Uzhavan Mini AI (EN/TA/Tanglish, fuzzy typos, village filter, irrigation privacy, click-only nav)."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import Role, UserProfile, Vegetable
from irrigation.models import FarmLand, IrrigationMotor, MotorType, WaterSource
from market.models import Listing, QualityGrade
from transport.models import Vehicle, VehicleType
from waste.models import ManureListing, ManureType


class AssistantAITests(TestCase):
    def setUp(self):
        self.tomato = Vegetable.objects.create(
            code="tomato", name_en="Tomato", name_ta="தக்காளி", shelf_life_hours=36, image_path="images/vegetables/tomato.jpg"
        )
        self.farmer = User.objects.create_user("f_ai", password="Password@123", first_name="Kumar")
        UserProfile.objects.create(user=self.farmer, role=Role.FARMER, village_area="Thondamuthur", contact_phone="98765-10001", is_verified=True)
        Listing.objects.create(
            farmer=self.farmer,
            vegetable=self.tomato,
            grade=QualityGrade.A,
            price_per_kg=Decimal("32.00"),
            initial_qty_kg=Decimal("80.00"),
            available_qty_kg=Decimal("80.00"),
            village_area="Thondamuthur",
            expires_at=timezone.now() + timedelta(hours=36),
        )
        self.buyer = User.objects.create_user("b_ai", password="Password@123", first_name="Karthik")
        UserProfile.objects.create(user=self.buyer, role=Role.BUYER, village_area="Gandhipuram", is_verified=True)
        self.farm = User.objects.create_user("fo_ai", password="Password@123", first_name="Anitha")
        UserProfile.objects.create(user=self.farm, role=Role.FARM_OWNER, village_area="Kinathukadavu", farm_animal_type="cattle", is_verified=True)
        ManureListing.objects.create(
            farm_owner=self.farm, manure_type=ManureType.CATTLE, price_per_kg=Decimal("8.00"),
            initial_qty_kg=Decimal("200.00"), available_qty_kg=Decimal("200.00"), village_area="Kinathukadavu"
        )
        self.driver = User.objects.create_user("tr_ai", password="Password@123", first_name="Ravi")
        UserProfile.objects.create(user=self.driver, role=Role.TRANSPORTER, village_area="Ukkadam", contact_phone="98765-20001", is_verified=True)
        Vehicle.objects.create(
            transporter=self.driver, vehicle_number="TN-38-AI-1001", vehicle_type=VehicleType.TRACTOR,
            capacity_kg=Decimal("2000.00"), rent_per_10km=Decimal("350.00"), is_available=True, is_active=True,
        )
        self.land = FarmLand.objects.create(
            farmer=self.farmer, name="North Plot", area_acres=Decimal("4.00"),
            village_area="Thondamuthur", water_source=WaterSource.BOREWELL,
        )
        IrrigationMotor.objects.create(
            farmer=self.farmer, land=self.land, name="Pump 1", motor_type=MotorType.SUBMERSIBLE,
            hp_rating=Decimal("5.00"), is_running=True,
        )

    def test_tomato_price_live_analysis_english_tamil_tanglish(self):
        r_en = self.client.get(reverse("api_assistant"), {"q": "what is tomato price?", "lang": "en"})
        d_en = r_en.json()
        self.assertIn("₹32", d_en["reply"])
        self.assertIn("Tomato", d_en["understood"])
        self.assertFalse(d_en["auto_navigate"])

        r_ta = self.client.get(reverse("api_assistant"), {"q": "தக்காளி விலை என்ன?", "lang": "ta"})
        self.assertIn("தக்காளி", r_ta.json()["reply"])
        self.assertFalse(r_ta.json()["auto_navigate"])

        r_tg = self.client.get(reverse("api_assistant"), {"q": "thakkali vilai enna?", "lang": "en"})
        self.assertIn("irukku", r_tg.json()["reply"])
        self.assertIn("₹32", r_tg.json()["reply"])
        self.assertFalse(r_tg.json()["auto_navigate"])

    def test_typo_and_village_filter_understood(self):
        r_typo = self.client.get(reverse("api_assistant"), {"q": "tomto price in thondamuthur", "lang": "en"})
        d = r_typo.json()
        self.assertEqual(d["intent"], "vegetable_price")
        self.assertIn("Thondamuthur", d["understood"])
        self.assertIn("₹32", d["reply"])

    def test_irrigation_strict_farmer_only_privacy(self):
        # Guest blocked
        r_guest = self.client.get(reverse("api_assistant"), {"q": "how many motors running?", "lang": "en"})
        self.assertEqual(r_guest.json()["intent"], "irrigation_denied")
        self.assertNotIn("4.00", r_guest.json()["reply"])

        # Buyer blocked
        self.client.force_login(self.buyer)
        r_buyer = self.client.get(reverse("api_assistant"), {"q": "my land motors", "lang": "en"})
        self.assertEqual(r_buyer.json()["intent"], "irrigation_denied")

        # Farmer gets live land & running motor stats
        self.client.force_login(self.farmer)
        r_farmer = self.client.get(reverse("api_assistant"), {"q": "en land-la ethana motor oduthu?", "lang": "en"})
        d_f = r_farmer.json()
        self.assertEqual(d_f["intent"], "irrigation")
        self.assertIn("4.00", d_f["reply"])
        self.assertEqual(d_f["navigate_url"], "/irrigation/")

    def test_green_waste_never_auto_navigates_without_click(self):
        r = self.client.get(reverse("api_assistant"), {"q": "open green waste", "lang": "en"})
        d = r.json()
        self.assertEqual(d["navigate_url"], "/waste/")
        self.assertIn("Green Waste", d["reply"])
        self.assertFalse(d["auto_navigate"])

    def test_cheapest_manure_and_transport_rates(self):
        r_c = self.client.get(reverse("api_assistant"), {"q": "kammiana vilai ethu?", "lang": "en"})
        self.assertIn("Tomato", r_c.json()["reply"])
        r_m = self.client.get(reverse("api_assistant"), {"q": "uram vilai enna?", "lang": "en"})
        self.assertIn("₹8", r_m.json()["reply"])
        r_t = self.client.get(reverse("api_assistant"), {"q": "transport rent rate?", "lang": "en"})
        self.assertIn("₹350", r_t.json()["reply"])

    def test_orders_privacy_when_logged_out(self):
        r = self.client.get(reverse("api_assistant"), {"q": "my orders count", "lang": "en"})
        self.assertIn("sign in", r.json()["reply"].lower())
