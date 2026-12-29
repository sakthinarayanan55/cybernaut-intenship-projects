"""Tests for strict per-farm-type isolation: Chicken (Poultry), Goat, Fish, Cow (Cattle)."""
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from core.models import AnimalType, Role, UserProfile, Vegetable
from market.models import Listing, ListingStatus, QualityGrade
from waste.forms import ManureListingForm
from waste.models import (
    ManureListing,
    ManureType,
    ProductCategory,
    ProductUnit,
    WasteDisposition,
    WasteLot,
    WasteStatus,
)


class FarmTypeIsolationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.chicken = self._make_user("f_chicken", Role.FARM_OWNER, "Annur", AnimalType.POULTRY)
        self.goat = self._make_user("f_goat", Role.FARM_OWNER, "Udumalpet", AnimalType.GOAT)
        self.fish = self._make_user("f_fish", Role.FARM_OWNER, "Aliyar", AnimalType.FISH)
        self.cow = self._make_user("f_cow", Role.FARM_OWNER, "Kinathukadavu", AnimalType.CATTLE)
        self.buyer = self._make_user("b_user", Role.BUYER, "Gandhipuram")

        self.egg_item = self._make_product(self.chicken, ManureType.EGGS, ProductUnit.TRAY, "200.00")
        self.chicken_manure = self._make_product(self.chicken, ManureType.POULTRY, ProductUnit.KG, "12.00")
        self.mutton_item = self._make_product(self.goat, ManureType.MUTTON_MEAT, ProductUnit.KG, "780.00")
        self.goat_manure = self._make_product(self.goat, ManureType.GOAT, ProductUnit.KG, "10.00")
        self.fish_item = self._make_product(self.fish, ManureType.FISH_MEAT, ProductUnit.KG, "320.00")
        self.cow_manure = self._make_product(self.cow, ManureType.CATTLE, ProductUnit.KG, "8.00")

        veg = Vegetable.objects.create(
            code="tomato", name_en="Tomato", name_ta="தக்காளி", shelf_life_hours=36, image_path="images/vegetables/tomato.jpg"
        )
        lst1 = Listing.objects.create(
            farmer=self.buyer, vegetable=veg, grade=QualityGrade.C, price_per_kg=Decimal("10.00"),
            initial_qty_kg=Decimal("20.00"), available_qty_kg=Decimal("0.00"), village_area="Annur",
            expires_at=timezone.now() - timedelta(hours=2), waste_moved=True, status=ListingStatus.EXPIRED,
        )
        lst2 = Listing.objects.create(
            farmer=self.buyer, vegetable=veg, grade=QualityGrade.C, price_per_kg=Decimal("10.00"),
            initial_qty_kg=Decimal("20.00"), available_qty_kg=Decimal("0.00"), village_area="Aliyar",
            expires_at=timezone.now() - timedelta(hours=2), waste_moved=True, status=ListingStatus.EXPIRED,
        )
        WasteLot.objects.create(
            listing=lst1, source="expiry", vegetable=veg, qty_kg=Decimal("20.00"), available_qty_kg=Decimal("20.00"),
            grade_from_listing="C", disposition=WasteDisposition.FEED_SAFE, suitable_animals="poultry",
            village_area="Vellalore", status=WasteStatus.SORTED,
        )
        WasteLot.objects.create(
            listing=lst2, source="expiry", vegetable=veg, qty_kg=Decimal("20.00"), available_qty_kg=Decimal("20.00"),
            grade_from_listing="C", disposition=WasteDisposition.FEED_SAFE, suitable_animals="fish",
            village_area="Vellalore", status=WasteStatus.SORTED,
        )

    def _make_user(self, username, role, village, animal=""):
        u = User.objects.create_user(username=username, password="Password@123", first_name=username)
        UserProfile.objects.create(
            user=u, role=role, village_area=village, farm_animal_type=animal, is_verified=True
        )
        return u

    def _make_product(self, owner, ptype, unit, price):
        return ManureListing.objects.create(
            farm_owner=owner,
            manure_type=ptype,
            unit=unit,
            price_per_kg=Decimal(price),
            initial_qty_kg=Decimal("50.00"),
            available_qty_kg=Decimal("50.00"),
            village_area=owner.profile.village_area,
            is_active=True,
        )

    def test_manure_listing_form_isolates_options_and_blocks_foreign_products(self):
        chicken_form = ManureListingForm(farm_animal_type=AnimalType.POULTRY)
        chicken_codes = [c for c, _ in chicken_form.manure_options]
        self.assertEqual(chicken_codes, [ManureType.EGGS, ManureType.LIVE_CHICKEN, ManureType.CHICKEN_MEAT, ManureType.POULTRY])
        self.assertNotIn(ManureType.MUTTON_MEAT, chicken_codes)
        self.assertNotIn(ManureType.FISH_MEAT, chicken_codes)
        self.assertNotIn(ManureType.CATTLE, chicken_codes)

        bad_form = ManureListingForm(
            data={
                "manure_type": ManureType.MUTTON_MEAT,
                "unit": ProductUnit.KG,
                "price_per_kg": "750.00",
                "initial_qty_kg": "10",
                "village_area": "Annur",
            },
            farm_animal_type=AnimalType.POULTRY,
        )
        self.assertFalse(bad_form.is_valid())
        self.assertIn("manure_type", bad_form.errors)

    def test_farm_dashboard_shows_only_own_farm_type_details_and_feed_count(self):
        self.client.force_login(self.chicken)
        resp = self.client.get(reverse("core:farm_home"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Chicken (Poultry) Farm Dashboard")
        self.assertEqual(resp.context["stats"]["feed_safe_available"], 1)  # only poultry lot, not fish lot
        self.assertNotContains(resp, "Mutton Meat")
        self.assertNotContains(resp, "Fish Meat")
        self.assertNotContains(resp, "Cow / Cattle Manure")

        self.client.force_login(self.fish)
        resp_fish = self.client.get(reverse("core:farm_home"))
        self.assertContains(resp_fish, "Fish Farm Dashboard")
        self.assertEqual(resp_fish.context["stats"]["feed_safe_available"], 1)
        self.assertNotContains(resp_fish, "Eggs")
        self.assertNotContains(resp_fish, "Live Goats")

    def test_meat_animals_and_manure_market_strictly_scoped_for_farm_owners_open_for_buyers(self):
        # Chicken owner sees ONLY poultry items on /meat-animals/
        self.client.force_login(self.chicken)
        resp = self.client.get(reverse("market:meat_animals"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Eggs")
        self.assertNotContains(resp, "Mutton Meat")
        self.assertNotContains(resp, "Fish Meat")

        # Cow owner sees NO meat/live animal items on /meat-animals/
        self.client.force_login(self.cow)
        resp_cow_meat = self.client.get(reverse("market:meat_animals"))
        self.assertEqual(list(resp_cow_meat.context["products"]), [])

        # Cow owner sees ONLY Cow manure on /waste/manure/
        resp_cow_manure = self.client.get(reverse("waste:manure_market"))
        self.assertContains(resp_cow_manure, "Cow / Cattle Manure")
        self.assertNotContains(resp_cow_manure, "Chicken Wastage")
        self.assertNotContains(resp_cow_manure, "Goat Wastage")

        # Buyer sees ALL categories on both pages
        self.client.force_login(self.buyer)
        resp_buyer_meat = self.client.get(reverse("market:meat_animals"))
        self.assertContains(resp_buyer_meat, "Eggs")
        self.assertContains(resp_buyer_meat, "Mutton Meat")
        self.assertContains(resp_buyer_meat, "Fish Meat")

        resp_buyer_manure = self.client.get(reverse("waste:manure_market"))
        self.assertContains(resp_buyer_manure, "Cow / Cattle Manure")
        self.assertContains(resp_buyer_manure, "Chicken Wastage")
        self.assertContains(resp_buyer_manure, "Goat Wastage")

    def test_manure_create_ignores_foreign_type_query_param(self):
        self.client.force_login(self.chicken)
        resp = self.client.get(reverse("waste:manure_create") + "?type=cattle")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "List Chicken (Poultry) Product")
        self.assertEqual(resp.context["form"].initial.get("manure_type"), None)

    def test_login_page_shows_separate_farm_demo_buttons(self):
        resp = self.client.get(reverse("core:login"))
        self.assertContains(resp, "Chicken Farm")
        self.assertContains(resp, "Goat Farm")
        self.assertContains(resp, "Fish Farm")
        self.assertContains(resp, "Cow Farm")
        self.assertContains(resp, "Duck Farm")

    def test_duck_farm_isolation_and_eggs_do_not_leak_chicken_eggs(self):
        duck_owner = self._make_user("f_duck", Role.FARM_OWNER, "Sulur", AnimalType.DUCK)
        self._make_product(duck_owner, ManureType.DUCK, ProductUnit.KG, "11.00")
        d_eggs = self._make_product(duck_owner, ManureType.DUCK_EGGS, ProductUnit.TRAY, "260.00")
        d_live = self._make_product(duck_owner, ManureType.LIVE_DUCK, ProductUnit.KG, "210.00")
        d_meat = self._make_product(duck_owner, ManureType.DUCK_MEAT, ProductUnit.KG, "290.00")

        self.client.force_login(duck_owner)
        resp_dash = self.client.get(reverse("core:farm_home"))
        self.assertContains(resp_dash, "Duck Farm Dashboard")
        self.assertContains(resp_dash, "Duck Eggs")
        self.assertContains(resp_dash, "Live Duck")
        self.assertContains(resp_dash, "Duck Meat")
        self.assertNotContains(resp_dash, "Mutton Meat")
        self.assertNotContains(resp_dash, "Fish Meat")
        self.assertNotContains(resp_dash, "Cow / Cattle Manure")

        resp_manure = self.client.get(reverse("waste:manure_market"))
        self.assertContains(resp_manure, "Duck manure")
        self.assertNotContains(resp_manure, "Cow / Cattle Manure")
        self.assertNotContains(resp_manure, "Chicken Wastage")

        resp_meat = self.client.get(reverse("market:meat_animals"))
        self.assertEqual(
            {p.pk for p in resp_meat.context["products"]},
            {d_eggs.pk, d_live.pk, d_meat.pk},
        )
        self.assertNotContains(resp_meat, "Mutton Meat")
        self.assertNotContains(resp_meat, "Chicken Meat")

