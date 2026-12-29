"""Tests for private per-farm-owner Farm Operations Management (sheds, animal/bird/fish counts, auto feeders, ON/OFF toggle)."""
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from core.models import AnimalType, Role, UserProfile
from farm_ops.models import EquipmentType, FarmEquipment, FarmUnit, HealthStatus, LivestockBatch, UnitType


class FarmOpsManagementTests(TestCase):
    def setUp(self):
        cache.clear()
        self.chicken = self._make_user("fo_chicken", Role.FARM_OWNER, AnimalType.POULTRY)
        self.goat = self._make_user("fo_goat", Role.FARM_OWNER, AnimalType.GOAT)
        self.fish = self._make_user("fo_fish", Role.FARM_OWNER, AnimalType.FISH)
        self.cow = self._make_user("fo_cow", Role.FARM_OWNER, AnimalType.CATTLE)
        self.duck = self._make_user("fo_duck", Role.FARM_OWNER, AnimalType.DUCK)
        self.farmer = self._make_user("f_only", Role.FARMER)
        self.buyer = self._make_user("b_only", Role.BUYER)
        self.admin = self._make_user("a_only", Role.ADMIN, is_super=True)

        self.c_unit = FarmUnit.objects.create(
            owner=self.chicken, farm_type="poultry", name="Chicken Shed A",
            unit_type=UnitType.COOP, capacity=500, area_sqft=Decimal("1500.00"), village_area="Annur",
        )
        LivestockBatch.objects.create(
            owner=self.chicken, unit=self.c_unit, batch_name="Laying Hens",
            count=350, daily_feed_kg=Decimal("40.00"), health_status=HealthStatus.HEALTHY,
        )
        self.c_feeder = FarmEquipment.objects.create(
            owner=self.chicken, unit=self.c_unit, name="Auto Food Distributor #1",
            equipment_type=EquipmentType.AUTO_FEEDER, quantity=4, capacity_label="50 kg hopper", is_running=True,
        )

    def _make_user(self, username, role, animal="", is_super=False):
        u = User.objects.create_user(
            username=username, password="Password@123", first_name=username,
            is_staff=is_super, is_superuser=is_super,
        )
        UserProfile.objects.create(
            user=u, role=role, village_area="Demo Village", farm_animal_type=animal, is_verified=True
        )
        return u

    def test_strict_farm_owner_only_privacy(self):
        # Guest redirected to login
        resp = self.client.get(reverse("farm_ops:dashboard"))
        self.assertEqual(resp.status_code, 302)

        # Farmer, Buyer, AND Admin all strictly blocked (403)
        for u in (self.farmer, self.buyer, self.admin):
            self.client.force_login(u)
            r = self.client.get(reverse("farm_ops:dashboard"))
            self.assertEqual(r.status_code, 403, f"{u.username} should be blocked from /farm-manage/")

    def test_my_farm_tab_visible_only_to_farm_owners(self):
        self.client.force_login(self.chicken)
        resp_fo = self.client.get(reverse("core:farm_home"))
        self.assertContains(resp_fo, reverse("farm_ops:dashboard"))

        self.client.force_login(self.farmer)
        resp_f = self.client.get(reverse("core:farmer_home"))
        self.assertNotContains(resp_f, reverse("farm_ops:dashboard"))

        self.client.force_login(self.buyer)
        resp_b = self.client.get(reverse("core:buyer_home"))
        self.assertNotContains(resp_b, reverse("farm_ops:dashboard"))

    def test_chicken_owner_sees_hens_and_auto_feeders_and_can_toggle(self):
        self.client.force_login(self.chicken)
        resp = self.client.get(reverse("farm_ops:dashboard"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "My Chicken Farm Management")
        self.assertContains(resp, "Auto Food Distributor #1")
        self.assertContains(resp, "Laying Hens")
        self.assertEqual(resp.context["stats"]["total_stock"], 350)
        self.assertEqual(resp.context["stats"]["total_equip_units"], 4)
        self.assertEqual(resp.context["stats"]["running_equip_units"], 4)

        # Toggle OFF
        self.client.post(reverse("farm_ops:toggle_equipment", args=[self.c_feeder.pk]))
        self.c_feeder.refresh_from_db()
        self.assertFalse(self.c_feeder.is_running)

    def test_cross_owner_equipment_and_unit_isolation(self):
        # Goat owner cannot see or toggle Chicken owner's equipment
        self.client.force_login(self.goat)
        resp = self.client.get(reverse("farm_ops:dashboard"))
        self.assertContains(resp, "My Goat Farm Management")
        self.assertNotContains(resp, "Auto Food Distributor #1")
        self.assertNotContains(resp, "Chicken Shed A")

        toggle_resp = self.client.post(reverse("farm_ops:toggle_equipment", args=[self.c_feeder.pk]))
        self.assertEqual(toggle_resp.status_code, 403)
        del_resp = self.client.post(reverse("farm_ops:delete_unit", args=[self.c_unit.pk]))
        self.assertEqual(del_resp.status_code, 403)

    def test_all_five_farm_types_render_tailored_dashboards(self):
        expected = [
            (self.chicken, "My Chicken Farm Management", "poultry-feeder.jpg"),
            (self.goat, "My Goat Farm Management", "goat-shed.jpg"),
            (self.fish, "My Fish Farm Management", "fish-aerator.jpg"),
            (self.cow, "My Cow Farm Management", "dairy-milking.jpg"),
            (self.duck, "My Duck Farm Management", "live-duck.jpg"),
        ]
        for owner, title, photo in expected:
            self.client.force_login(owner)
            resp = self.client.get(reverse("farm_ops:dashboard"))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, title)
            self.assertContains(resp, photo)

    def test_equipment_photos_never_show_wrong_species(self):
        fish_pond = FarmUnit.objects.create(
            owner=self.fish, farm_type="fish", name="Pond 1",
            unit_type=UnitType.POND, capacity=1000, area_sqft=Decimal("2000.00"), village_area="Aliyar",
        )
        fish_feeder = FarmEquipment.objects.create(
            owner=self.fish, unit=fish_pond, name="Auto Fish Feeder",
            equipment_type=EquipmentType.AUTO_FEEDER, quantity=2,
        )
        self.assertIn("fish-aerator.jpg", fish_feeder.photo_url)
        self.assertNotIn("poultry-feeder.jpg", fish_feeder.photo_url)

        duck_pond = FarmUnit.objects.create(
            owner=self.duck, farm_type="duck", name="Duck Pond 1",
            unit_type=UnitType.POND, capacity=300, area_sqft=Decimal("1000.00"), village_area="Sulur",
        )
        duck_feeder = FarmEquipment.objects.create(
            owner=self.duck, unit=duck_pond, name="Duck Auto Feeder",
            equipment_type=EquipmentType.AUTO_FEEDER, quantity=1,
        )
        duck_inc = FarmEquipment.objects.create(
            owner=self.duck, unit=duck_pond, name="Duck Incubator",
            equipment_type=EquipmentType.INCUBATOR, quantity=1,
        )
        self.assertIn("live-duck.jpg", duck_feeder.photo_url)
        self.assertIn("duck-eggs.jpg", duck_inc.photo_url)
        self.assertNotIn("poultry-feeder.jpg", duck_feeder.photo_url)
