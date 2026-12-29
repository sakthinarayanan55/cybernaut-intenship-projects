"""Tests for strict Farmer-only Irrigation section: privacy, role blocks, navbar tab, CRUD, motor ON/OFF toggle."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from core.models import Role, UserProfile
from irrigation.models import (
    CropCultivation,
    CultivationStatus,
    FarmLand,
    IrrigationMethod,
    IrrigationMotor,
    MotorType,
    WaterSource,
)


class IrrigationFarmerOnlyTests(TestCase):
    def setUp(self):
        self.farmer1 = self._make_user("irr_f1", Role.FARMER, "Thondamuthur")
        self.farmer2 = self._make_user("irr_f2", Role.FARMER, "Pollachi")
        self.buyer = self._make_user("irr_b1", Role.BUYER, "Gandhipuram")
        self.farm_owner = self._make_user("irr_fo1", Role.FARM_OWNER, "Annur", "poultry")
        self.waste_mgr = self._make_user("irr_wm1", Role.WASTE_MANAGER, "Vellalore")
        self.transporter = self._make_user("irr_tr1", Role.TRANSPORTER, "Ukkadam")
        self.admin = self._make_user("irr_admin", Role.ADMIN, "Coimbatore")

        self.land1 = FarmLand.objects.create(
            farmer=self.farmer1,
            name="North Borewell Plot",
            area_acres=Decimal("3.50"),
            village_area="Thondamuthur",
            soil_type="Red Loam",
            water_source=WaterSource.BOREWELL,
        )
        self.motor1 = IrrigationMotor.objects.create(
            farmer=self.farmer1,
            land=self.land1,
            name="Pump #1",
            motor_type=MotorType.SUBMERSIBLE,
            hp_rating=Decimal("5.00"),
            is_running=False,
        )
        self.cult1 = CropCultivation.objects.create(
            farmer=self.farmer1,
            land=self.land1,
            crop_name="Tomato",
            area_acres=Decimal("1.50"),
            irrigation_method=IrrigationMethod.DRIP,
            planted_date=date.today(),
            status=CultivationStatus.GROWING,
        )

    def _make_user(self, username, role, village, animal=""):
        u = User.objects.create_user(username=username, password="Password@123", first_name=username)
        UserProfile.objects.create(user=u, role=role, village_area=village, farm_animal_type=animal, is_verified=True)
        return u

    def test_guest_redirected_and_tab_hidden(self):
        resp_home = self.client.get(reverse("core:landing"))
        self.assertNotContains(resp_home, reverse("irrigation:dashboard"))
        resp_irr = self.client.get(reverse("irrigation:dashboard"))
        self.assertEqual(resp_irr.status_code, 302)
        self.assertIn("/login/", resp_irr["Location"])

    def test_non_farmer_roles_blocked_403_and_tab_hidden(self):
        for user in (self.buyer, self.farm_owner, self.waste_mgr, self.transporter, self.admin):
            self.client.force_login(user)
            resp_home = self.client.get(reverse("core:landing"))
            self.assertNotContains(resp_home, reverse("irrigation:dashboard"))
            resp_irr = self.client.get(reverse("irrigation:dashboard"))
            self.assertEqual(resp_irr.status_code, 403, f"Expected 403 for role={user.profile.role}")

    def test_farmer_sees_tab_and_own_dashboard(self):
        self.client.force_login(self.farmer1)
        resp = self.client.get(reverse("irrigation:dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, reverse("irrigation:dashboard"))
        self.assertContains(resp, "North Borewell Plot")
        self.assertContains(resp, "Pump #1")
        self.assertContains(resp, "Tomato")
        self.assertContains(resp, "3.50")

    def test_farmer_cannot_see_or_toggle_another_farmers_motor(self):
        self.client.force_login(self.farmer2)
        resp_dash = self.client.get(reverse("irrigation:dashboard"))
        self.assertEqual(resp_dash.status_code, 200)
        self.assertNotContains(resp_dash, "North Borewell Plot")
        self.assertNotContains(resp_dash, "Pump #1")

        resp_toggle = self.client.post(reverse("irrigation:toggle_motor", args=[self.motor1.pk]))
        self.assertEqual(resp_toggle.status_code, 403)
        self.motor1.refresh_from_db()
        self.assertFalse(self.motor1.is_running)

    def test_farmer_toggle_motor_and_add_records(self):
        self.client.force_login(self.farmer1)
        resp_on = self.client.post(reverse("irrigation:toggle_motor", args=[self.motor1.pk]), follow=True)
        self.assertEqual(resp_on.status_code, 200)
        self.motor1.refresh_from_db()
        self.assertTrue(self.motor1.is_running)

        resp_land = self.client.post(
            reverse("irrigation:add_land"),
            {
                "name": "South Solar Field",
                "area_acres": "2.00",
                "village_area": "Thondamuthur",
                "soil_type": "Black Soil",
                "water_source": WaterSource.OPEN_WELL,
                "notes": "Demo",
            },
            follow=True,
        )
        self.assertEqual(resp_land.status_code, 200)
        self.assertTrue(FarmLand.objects.filter(farmer=self.farmer1, name="South Solar Field").exists())
