"""Management command to seed safe fake demo data for all 6 roles, vegetables, listings, waste lots, manure, and vehicles."""
import os
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.models import AnimalType, Role, UserProfile, Vegetable
from core.services import notify
from market.models import Listing, ListingStatus, QualityGrade
from transport.models import Vehicle, VehicleType
from waste.models import (
    ManureListing,
    ManureType,
    WasteDisposition,
    WasteLot,
    WasteStatus,
)

VEGETABLES = [
    ("tomato", "Tomato", "தக்காளி", 36, "images/vegetables/tomato.jpg"),
    ("onion", "Onion", "வெங்காயம்", 168, "images/vegetables/onion.jpg"),
    ("brinjal", "Brinjal", "கத்திரிக்காய்", 48, "images/vegetables/brinjal.jpg"),
    ("potato", "Potato", "உருளைக்கிழங்கு", 240, "images/vegetables/potato.jpg"),
    ("carrot", "Carrot", "கேரட்", 120, "images/vegetables/carrot.jpg"),
    ("chilli", "Green Chilli", "பச்சை மிளகாய்", 72, "images/vegetables/chilli.jpg"),
    ("ladies-finger", "Ladies Finger", "வெண்டைக்காய்", 36, "images/vegetables/ladies-finger.jpg"),
    ("cabbage", "Cabbage", "முட்டைக்கோஸ்", 96, "images/vegetables/cabbage.jpg"),
    ("beetroot", "Beetroot", "பீட்ரூட்", 120, "images/vegetables/beetroot.jpg"),
    ("pumpkin", "Pumpkin", "பூசணிக்காய்", 240, "images/vegetables/pumpkin.jpg"),
]

DEMO_USERS = [
    ("farmer_kumar", "Kumar (Demo)", Role.FARMER, "Thondamuthur Village", AnimalType.NONE, "98765-10001", "11.006900", "76.842100"),
    ("farmer_malar", "Malar (Demo)", Role.FARMER, "Pollachi North", AnimalType.NONE, "98765-10002", "10.660900", "77.004800"),
    ("buyer_karthik", "Karthik (Demo)", Role.BUYER, "Gandhipuram Market", AnimalType.NONE, "98765-20001", "11.016844", "76.955832"),
    ("buyer_divya", "Divya (Demo)", Role.BUYER, "RS Puram Point", AnimalType.NONE, "98765-20002", "11.008500", "76.948200"),
    ("transporter_ravi", "Ravi Transport (Demo)", Role.TRANSPORTER, "Ukkadam Hub", AnimalType.NONE, "98765-30001", "10.990200", "76.961400"),
    ("transporter_siva", "Siva Cargo (Demo)", Role.TRANSPORTER, "Singanallur Hub", AnimalType.NONE, "98765-30002", "11.001200", "77.028500"),
    ("waste_selvam", "Selvam (Demo)", Role.WASTE_MANAGER, "Vellalore Wastage Store", AnimalType.NONE, "98765-40001", "10.975600", "77.007900"),
    ("farm_anitha", "Anitha Dairy Farm (Demo)", Role.FARM_OWNER, "Kinathukadavu Farm", AnimalType.CATTLE, "98765-50001", "10.822600", "77.018500"),
    ("farm_murugan", "Murugan Poultry (Demo)", Role.FARM_OWNER, "Annur Poultry Point", AnimalType.POULTRY, "98765-50002", "11.233600", "77.105900"),
    ("farm_raja", "Raja Goat Farm (Demo)", Role.FARM_OWNER, "Udumalpet Goat Farm", AnimalType.GOAT, "98765-50003", "10.588100", "77.247800"),
    ("farm_karthi_fish", "Karthi Aqua Fish Farm (Demo)", Role.FARM_OWNER, "Aliyar Fish Pond", AnimalType.FISH, "98765-50004", "10.483500", "76.968200"),
    ("farm_velu_duck", "Velu Duck Farm (Demo)", Role.FARM_OWNER, "Sulur Duck Farm", AnimalType.DUCK, "98765-50005", "11.028900", "77.125400"),
    ("admin_uu", "Admin (Demo)", Role.ADMIN, "Central Office", AnimalType.NONE, "98765-00001", "11.016844", "76.955832"),
]

DEMO_LISTINGS = [
    ("farmer_kumar", "tomato", QualityGrade.A, "32.00", "80.00", "Thondamuthur Village", "Fresh morning harvest"),
    ("farmer_kumar", "tomato", QualityGrade.B, "22.00", "45.00", "Thondamuthur Village", "Great for cooking & sauce"),
    ("farmer_malar", "onion", QualityGrade.A, "40.00", "120.00", "Pollachi North", "Dry graded red onion"),
    ("farmer_malar", "carrot", QualityGrade.A, "48.00", "60.00", "Pollachi North", "Crisp sweet carrots"),
    ("farmer_kumar", "brinjal", QualityGrade.B, "26.00", "35.00", "Thondamuthur Village", "Tender violet brinjal"),
    ("farmer_malar", "ladies-finger", QualityGrade.A, "38.00", "30.00", "Pollachi North", "Picked at sunrise"),
]

DEMO_MANURE = [
    ("farm_anitha", ManureType.CATTLE, "8.00", "250.00", "Kinathukadavu Farm", "Well-decomposed aged cow manure"),
    ("farm_murugan", ManureType.POULTRY, "12.00", "180.00", "Annur Poultry Point", "Rich nitrogen organic poultry manure"),
    ("farm_anitha", ManureType.VERMICOMPOST, "15.00", "120.00", "Kinathukadavu Farm", "Premium screened vermicompost"),
]


class Command(BaseCommand):
    help = "Seed idempotent fake demo users, realistic vegetables, listings, waste lots, manure, and vehicles."

    @transaction.atomic
    def handle(self, *args, **options):
        password = os.environ.get("DEMO_USER_PASSWORD", "Demo@Uzhavan2026")

        veg_map = {}
        for code, name_en, name_ta, shelf_hours, img_path in VEGETABLES:
            veg, _c = Vegetable.objects.update_or_create(
                code=code,
                defaults={
                    "name_en": name_en,
                    "name_ta": name_ta,
                    "shelf_life_hours": shelf_hours,
                    "image_path": img_path,
                    "is_active": True,
                },
            )
            veg_map[code] = veg

        created_users = {}
        for username, display_name, role, village, animal_type, phone, lat, lng in DEMO_USERS:
            user, created = User.objects.get_or_create(
                username=username,
                defaults={
                    "first_name": display_name,
                    "is_staff": role == Role.ADMIN,
                    "is_superuser": role == Role.ADMIN,
                },
            )
            if created:
                user.set_password(password)
                user.save()
            UserProfile.objects.update_or_create(
                user=user,
                defaults={
                    "role": role,
                    "village_area": village,
                    "contact_phone": phone,
                    "base_lat": Decimal(lat),
                    "base_lng": Decimal(lng),
                    "farm_animal_type": animal_type,
                    "is_verified": True,
                },
            )
            if created:
                notify(user, "welcome", {"name": display_name})
            created_users[username] = user

        now = timezone.now()
        if not Listing.objects.exists():
            for farmer_uname, veg_code, grade, price, qty, area, note in DEMO_LISTINGS:
                veg = veg_map[veg_code]
                Listing.objects.create(
                    farmer=created_users[farmer_uname],
                    vegetable=veg,
                    grade=grade,
                    price_per_kg=Decimal(price),
                    initial_qty_kg=Decimal(qty),
                    available_qty_kg=Decimal(qty),
                    reserved_qty_kg=Decimal("0.00"),
                    village_area=area,
                    notes=note,
                    expires_at=now + timedelta(hours=veg.shelf_life_hours),
                    status=ListingStatus.LISTED,
                )

        if not WasteLot.objects.exists():
            manager = created_users["waste_selvam"]
            farmer = created_users["farmer_kumar"]
            # Expired listing backing demo waste lots
            exp_tom = Listing.objects.create(
                farmer=farmer,
                vegetable=veg_map["tomato"],
                grade=QualityGrade.C,
                price_per_kg=Decimal("14.00"),
                initial_qty_kg=Decimal("40.00"),
                available_qty_kg=Decimal("0.00"),
                reserved_qty_kg=Decimal("0.00"),
                village_area="Thondamuthur Village",
                expires_at=now - timedelta(hours=4),
                waste_moved=True,
                status=ListingStatus.EXPIRED,
                notes="Expired demo batch",
            )
            WasteLot.objects.create(
                listing=exp_tom,
                source="expiry",
                vegetable=veg_map["tomato"],
                qty_kg=Decimal("40.00"),
                available_qty_kg=Decimal("40.00"),
                grade_from_listing=QualityGrade.C,
                disposition=WasteDisposition.FEED_SAFE,
                suitable_animals="cattle,goat,poultry,duck",
                village_area="Vellalore Wastage Store",
                status=WasteStatus.SORTED,
                sorted_by=manager,
                sorted_at=now - timedelta(hours=2),
                notes="Clean soft tomatoes checked safe for animal feed",
            )
            exp_car = Listing.objects.create(
                farmer=created_users["farmer_malar"],
                vegetable=veg_map["carrot"],
                grade=QualityGrade.C,
                price_per_kg=Decimal("18.00"),
                initial_qty_kg=Decimal("25.00"),
                available_qty_kg=Decimal("0.00"),
                reserved_qty_kg=Decimal("0.00"),
                village_area="Pollachi North",
                expires_at=now - timedelta(hours=2),
                waste_moved=True,
                status=ListingStatus.EXPIRED,
                notes="Expired carrot demo batch",
            )
            WasteLot.objects.create(
                listing=exp_car,
                source="expiry",
                vegetable=veg_map["carrot"],
                qty_kg=Decimal("25.00"),
                available_qty_kg=Decimal("25.00"),
                grade_from_listing=QualityGrade.C,
                disposition=WasteDisposition.UNSORTED,
                village_area="Vellalore Wastage Store",
                status=WasteStatus.IN_STORE,
                notes="Awaiting waste manager inspection",
            )
            exp_bri = Listing.objects.create(
                farmer=farmer,
                vegetable=veg_map["brinjal"],
                grade=QualityGrade.C,
                price_per_kg=Decimal("10.00"),
                initial_qty_kg=Decimal("15.00"),
                available_qty_kg=Decimal("0.00"),
                reserved_qty_kg=Decimal("0.00"),
                village_area="Thondamuthur Village",
                expires_at=now - timedelta(hours=10),
                waste_moved=True,
                status=ListingStatus.EXPIRED,
                notes="Bruised brinjal batch",
            )
            WasteLot.objects.create(
                listing=exp_bri,
                source="expiry",
                vegetable=veg_map["brinjal"],
                qty_kg=Decimal("15.00"),
                available_qty_kg=Decimal("15.00"),
                grade_from_listing=QualityGrade.C,
                disposition=WasteDisposition.COMPOST_ONLY,
                suitable_animals="",
                village_area="Vellalore Wastage Store",
                status=WasteStatus.COMPOSTED,
                sorted_by=manager,
                sorted_at=now - timedelta(hours=6),
                notes="Spoiled — strictly compost only, never animal feed",
            )

        # Ensure all Poultry, Goat & Fish farm product types exist (idempotent)
        from waste.models import PRODUCT_CATEGORY_MAP, ProductUnit

        extra_farm_products = [
            ("farm_murugan", ManureType.EGGS, ProductUnit.TRAY, "210.00", "40.00", "Annur Poultry Point", "Fresh farm brown & white eggs (30/tray)"),
            ("farm_murugan", ManureType.LIVE_CHICKEN, ProductUnit.KG, "165.00", "120.00", "Annur Poultry Point", "Healthy country live chicken"),
            ("farm_murugan", ManureType.CHICKEN_MEAT, ProductUnit.KG, "240.00", "80.00", "Annur Poultry Point", "Cleaned fresh farm chicken meat"),
            ("farm_raja", ManureType.LIVE_GOAT, ProductUnit.HEAD, "11500.00", "12.00", "Udumalpet Goat Farm", "Healthy pasture-raised live goats"),
            ("farm_raja", ManureType.MUTTON_MEAT, ProductUnit.KG, "780.00", "35.00", "Udumalpet Goat Farm", "Fresh tender mutton meat"),
            ("farm_raja", ManureType.GOAT, ProductUnit.KG, "10.00", "220.00", "Udumalpet Goat Farm", "Organic dry goat pellet manure"),
            ("farm_karthi_fish", ManureType.FISH_MEAT, ProductUnit.KG, "320.00", "65.00", "Aliyar Fish Pond", "Fresh cut pond fish meat"),
            ("farm_karthi_fish", ManureType.LIVE_FISH, ProductUnit.KG, "260.00", "90.00", "Aliyar Fish Pond", "Freshwater live tilapia & rohu fish"),
            ("farm_velu_duck", ManureType.DUCK_EGGS, ProductUnit.TRAY, "260.00", "25.00", "Sulur Duck Farm", "Fresh farm duck eggs (30/tray)"),
            ("farm_velu_duck", ManureType.LIVE_DUCK, ProductUnit.KG, "210.00", "60.00", "Sulur Duck Farm", "Healthy pasture-raised live farm ducks"),
            ("farm_velu_duck", ManureType.DUCK_MEAT, ProductUnit.KG, "290.00", "40.00", "Sulur Duck Farm", "Fresh cleaned farm duck meat"),
            ("farm_velu_duck", ManureType.DUCK, ProductUnit.KG, "11.00", "160.00", "Sulur Duck Farm", "Nutrient-rich organic duck manure"),
        ]
        # Clean up legacy generic 'eggs' row for Duck farm so Duck Eggs appears cleanly
        ManureListing.objects.filter(farm_owner=created_users["farm_velu_duck"], manure_type=ManureType.EGGS).delete()
        for owner_uname, ptype, unit, price, qty, area, note in extra_farm_products:
            owner = created_users[owner_uname]
            if not ManureListing.objects.filter(farm_owner=owner, manure_type=ptype).exists():
                ManureListing.objects.create(
                    farm_owner=owner,
                    category=PRODUCT_CATEGORY_MAP[ptype],
                    manure_type=ptype,
                    unit=unit,
                    price_per_kg=Decimal(price),
                    initial_qty_kg=Decimal(qty),
                    available_qty_kg=Decimal(qty),
                    village_area=area,
                    notes=note,
                    is_active=True,
                )

        if not ManureListing.objects.filter(manure_type=ManureType.CATTLE).exists():
            for owner_uname, mtype, price, qty, area, note in DEMO_MANURE:
                ManureListing.objects.create(
                    farm_owner=created_users[owner_uname],
                    manure_type=mtype,
                    price_per_kg=Decimal(price),
                    initial_qty_kg=Decimal(qty),
                    available_qty_kg=Decimal(qty),
                    village_area=area,
                    notes=note,
                    is_active=True,
                )

        transporter = created_users["transporter_ravi"]
        v1, _ = Vehicle.objects.update_or_create(
            vehicle_number="TN-01-UU-1001",
            defaults={
                "transporter": transporter,
                "name": "Tata Ace Gold Mini Truck",
                "vehicle_type": VehicleType.MINI_TRUCK,
                "capacity_kg": Decimal("1200.00"),
                "rent_per_10km": Decimal("350.00"),
                "base_fare": Decimal("200.00"),
                "location": "Ukkadam Hub",
                "is_available": True,
                "is_active": True,
            },
        )
        Vehicle.objects.update_or_create(
            vehicle_number="TN-38-UU-1088",
            defaults={
                "transporter": transporter,
                "name": "Mahindra 575 DI Tractor",
                "vehicle_type": VehicleType.TRACTOR,
                "capacity_kg": Decimal("2000.00"),
                "rent_per_10km": Decimal("450.00"),
                "base_fare": Decimal("300.00"),
                "location": "Thondamuthur Village",
                "is_available": True,
                "is_active": True,
            },
        )
        transporter2 = created_users["transporter_siva"]
        Vehicle.objects.update_or_create(
            vehicle_number="TN-38-UU-2042",
            defaults={
                "transporter": transporter2,
                "name": "Mahindra Bolero Pickup",
                "vehicle_type": VehicleType.PICKUP_VAN,
                "capacity_kg": Decimal("800.00"),
                "rent_per_10km": Decimal("280.00"),
                "base_fare": Decimal("150.00"),
                "location": "Singanallur Hub",
                "is_available": True,
                "is_active": True,
            },
        )
        Vehicle.objects.update_or_create(
            vehicle_number="TN-37-UU-3099",
            defaults={
                "transporter": transporter2,
                "name": "Heavy Agro Tractor Trailer",
                "vehicle_type": VehicleType.TRACTOR_TRAILER,
                "capacity_kg": Decimal("2500.00"),
                "rent_per_10km": Decimal("500.00"),
                "base_fare": Decimal("350.00"),
                "location": "Pollachi North",
                "is_available": True,
                "is_active": True,
            },
        )
        Vehicle.objects.update_or_create(
            vehicle_number="TN-37-UU-4120",
            defaults={
                "transporter": transporter2,
                "name": "John Deere Paddy Harvester",
                "vehicle_type": VehicleType.HARVESTER,
                "capacity_kg": Decimal("3000.00"),
                "rent_per_10km": Decimal("900.00"),
                "base_fare": Decimal("1200.00"),
                "location": "Pollachi North",
                "is_available": False,
                "is_active": True,
            },
        )
        Vehicle.objects.update_or_create(
            vehicle_number="TN-38-UU-5510",
            defaults={
                "transporter": transporter,
                "name": "Ashok Leyland 6-Wheeler Truck",
                "vehicle_type": VehicleType.TRUCK,
                "capacity_kg": Decimal("5000.00"),
                "rent_per_10km": Decimal("650.00"),
                "base_fare": Decimal("500.00"),
                "location": "Gandhipuram Market",
                "is_available": True,
                "is_active": True,
            },
        )

        # Add demo B2B GSTIN to one buyer and one farmer so B2B & B2C invoices can be tested
        UserProfile.objects.filter(user=created_users["buyer_karthik"]).update(
            business_name="Karthik Fresh Mart Pvt Ltd",
            gstin="33AABCK1234D1Z9",
        )
        UserProfile.objects.filter(user=created_users["transporter_ravi"]).update(
            business_name="Ravi Agro Logistics",
            gstin="33AABCR5678E1Z2",
            rating=Decimal("4.85"),
        )
        UserProfile.objects.filter(user=created_users["transporter_siva"]).update(
            business_name="Siva Cargo Services",
            rating=Decimal("4.65"),
        )

        # Seed demo paid order + paid vehicle booking + invoices (idempotent)
        from datetime import date
        from market.models import Order, OrderStatus
        from payments.gateways import get_gateway
        from payments.models import Payment, TransactionType
        from payments.services import initiate_payment, verify_payment
        from transport.models import VehicleBooking

        if not Order.objects.filter(idempotency_key="seed-ord-paid-1").exists():
            first_listing = Listing.objects.filter(status=ListingStatus.LISTED, available_qty_kg__gte=10).first()
            if first_listing:
                qty = Decimal("10.00")
                first_listing.available_qty_kg -= qty
                first_listing.reserved_qty_kg += qty
                first_listing.save(update_fields=["available_qty_kg", "reserved_qty_kg", "updated_at"])
                ord_obj = Order.objects.create(
                    listing=first_listing,
                    buyer=created_users["buyer_karthik"],
                    qty_kg=qty,
                    unit_price=first_listing.price_per_kg,
                    total_price=(qty * first_listing.price_per_kg).quantize(Decimal("0.01")),
                    drop_area="Gandhipuram Market",
                    status=OrderStatus.ORDERED,
                    idempotency_key="seed-ord-paid-1",
                )
                pay = initiate_payment(
                    user=created_users["buyer_karthik"],
                    target=ord_obj,
                    tx_type=TransactionType.VEG_ORDER,
                    idempotency_key="seed-pay-ord-1",
                )
                gw = get_gateway(pay.gateway)
                if pay.gateway == "sandbox":
                    sig = gw.expected_signature(pay.gateway_order_id, "sbx_seed_pay_1")
                    verify_payment(
                        payment_id=pay.pk,
                        actor=created_users["buyer_karthik"],
                        gateway_payment_id="sbx_seed_pay_1",
                        gateway_signature=sig,
                        method="upi",
                        async_invoice_pdf=False,
                    )

        # Seed a DELIVERED demo order so Buyer can immediately test Verified Star Ratings & Reviews
        if not Order.objects.filter(idempotency_key="seed-ord-delivered-review").exists():
            del_listing = (
                Listing.objects.filter(farmer=created_users["farmer_kumar"], vegetable__code="tomato").first()
                or Listing.objects.filter(farmer=created_users["farmer_kumar"]).first()
            )
            if del_listing:
                Order.objects.create(
                    listing=del_listing,
                    buyer=created_users["buyer_karthik"],
                    qty_kg=Decimal("5.00"),
                    unit_price=del_listing.price_per_kg,
                    total_price=(Decimal("5.00") * del_listing.price_per_kg).quantize(Decimal("0.01")),
                    drop_area="Gandhipuram Market",
                    status=OrderStatus.DELIVERED,
                    is_paid=True,
                    payment_status="paid",
                    paid_at=timezone.now() - timedelta(hours=4),
                    note="Demo delivered order — ready to rate & review",
                    idempotency_key="seed-ord-delivered-review",
                )

        if not VehicleBooking.objects.filter(idempotency_key="seed-vbk-1").exists():
            vbk = VehicleBooking.objects.create(
                vehicle=v1,
                renter=created_users["buyer_divya"],
                owner=transporter,
                pickup_location="Thondamuthur Village",
                drop_location="RS Puram Point",
                distance_km=Decimal("18.00"),
                booking_date=date.today(),
                duration_days=1,
                cargo_description="Fresh vegetable crates (demo)",
                unit_rate=v1.rent_per_10km,
                total_price=Decimal("630.00"),
                idempotency_key="seed-vbk-1",
            )
            pay2 = initiate_payment(
                user=created_users["buyer_divya"],
                target=vbk,
                tx_type=TransactionType.TRANSPORT_BOOKING,
                idempotency_key="seed-pay-vbk-1",
            )
            gw2 = get_gateway(pay2.gateway)
            if pay2.gateway == "sandbox":
                sig2 = gw2.expected_signature(pay2.gateway_order_id, "sbx_seed_pay_2")
                verify_payment(
                    payment_id=pay2.pk,
                    actor=created_users["buyer_divya"],
                    gateway_payment_id="sbx_seed_pay_2",
                    gateway_signature=sig2,
                    method="card",
                    async_invoice_pdf=False,
                )

        # Demo Farmer-only Irrigation data (private per farmer)
        from irrigation.models import (
            CropCultivation,
            CultivationStatus,
            FarmLand,
            IrrigationMethod,
            IrrigationMotor,
            MotorType,
            WaterSource,
        )

        farmer_k = created_users["farmer_kumar"]
        if not FarmLand.objects.filter(farmer=farmer_k).exists():
            now = timezone.now()
            k_land1 = FarmLand.objects.create(
                farmer=farmer_k,
                name="North Borewell Plot",
                area_acres=Decimal("3.50"),
                village_area="Thondamuthur Village",
                soil_type="Red Loam",
                water_source=WaterSource.BOREWELL,
                notes="Primary vegetable drip block",
            )
            k_land2 = FarmLand.objects.create(
                farmer=farmer_k,
                name="East Solar Field",
                area_acres=Decimal("2.00"),
                village_area="Thondamuthur Village",
                soil_type="Black Soil",
                water_source=WaterSource.OPEN_WELL,
                notes="Solar pump supported field",
            )
            IrrigationMotor.objects.create(
                farmer=farmer_k,
                land=k_land1,
                name="Borewell Pump #1",
                motor_type=MotorType.SUBMERSIBLE,
                hp_rating=Decimal("7.50"),
                is_running=True,
                last_started_at=now - timedelta(minutes=35),
            )
            IrrigationMotor.objects.create(
                farmer=farmer_k,
                land=k_land1,
                name="Centrifugal Booster #2",
                motor_type=MotorType.CENTRIFUGAL,
                hp_rating=Decimal("5.00"),
                is_running=False,
                last_stopped_at=now - timedelta(hours=3),
            )
            IrrigationMotor.objects.create(
                farmer=farmer_k,
                land=k_land2,
                name="Solar Field Pump #3",
                motor_type=MotorType.SOLAR,
                hp_rating=Decimal("5.00"),
                is_running=True,
                last_started_at=now - timedelta(minutes=50),
            )
            CropCultivation.objects.create(
                farmer=farmer_k,
                land=k_land1,
                crop_name="Tomato",
                area_acres=Decimal("2.00"),
                irrigation_method=IrrigationMethod.DRIP,
                planted_date=date.today() - timedelta(days=38),
                expected_harvest_date=date.today() + timedelta(days=22),
                status=CultivationStatus.FLOWERING,
            )
            CropCultivation.objects.create(
                farmer=farmer_k,
                land=k_land1,
                crop_name="Onion",
                area_acres=Decimal("1.50"),
                irrigation_method=IrrigationMethod.SPRINKLER,
                planted_date=date.today() - timedelta(days=25),
                expected_harvest_date=date.today() + timedelta(days=50),
                status=CultivationStatus.GROWING,
            )
            CropCultivation.objects.create(
                farmer=farmer_k,
                land=k_land2,
                crop_name="Sugarcane",
                area_acres=Decimal("2.00"),
                irrigation_method=IrrigationMethod.FLOOD,
                planted_date=date.today() - timedelta(days=120),
                expected_harvest_date=date.today() + timedelta(days=180),
                status=CultivationStatus.GROWING,
            )

        farmer_m = created_users["farmer_malar"]
        if not FarmLand.objects.filter(farmer=farmer_m).exists():
            now = timezone.now()
            m_land = FarmLand.objects.create(
                farmer=farmer_m,
                name="Pollachi Canal Plot",
                area_acres=Decimal("3.00"),
                village_area="Pollachi North",
                soil_type="Alluvial Soil",
                water_source=WaterSource.CANAL,
            )
            IrrigationMotor.objects.create(
                farmer=farmer_m,
                land=m_land,
                name="Canal Lift Motor #1",
                motor_type=MotorType.MONOBLOCK,
                hp_rating=Decimal("3.00"),
                is_running=True,
                last_started_at=now - timedelta(minutes=20),
            )
            CropCultivation.objects.create(
                farmer=farmer_m,
                land=m_land,
                crop_name="Brinjal",
                area_acres=Decimal("1.75"),
                irrigation_method=IrrigationMethod.DRIP,
                planted_date=date.today() - timedelta(days=45),
                expected_harvest_date=date.today() + timedelta(days=15),
                status=CultivationStatus.READY,
            )

        # Demo private Farm Management data for ALL 5 farm owners (Chicken, Goat, Fish, Cow, Duck)
        from farm_ops.models import EquipmentType, FarmEquipment, FarmUnit, HealthStatus, LivestockBatch, UnitType

        def _seed_farm(uname, ftype, units_spec):
            owner = created_users[uname]
            if FarmUnit.objects.filter(owner=owner).exists():
                return
            ts_now = timezone.now()
            for u_name, u_type, cap, sqft, village, batches, equips in units_spec:
                unit = FarmUnit.objects.create(
                    owner=owner, farm_type=ftype, name=u_name, unit_type=u_type,
                    capacity=cap, area_sqft=Decimal(sqft), village_area=village,
                )
                for b_name, cnt, feed, h_st in batches:
                    LivestockBatch.objects.create(
                        owner=owner, unit=unit, batch_name=b_name, count=cnt,
                        daily_feed_kg=Decimal(feed), health_status=h_st,
                    )
                for e_name, e_type, qty, cap_lbl, running in equips:
                    FarmEquipment.objects.create(
                        owner=owner, unit=unit, name=e_name, equipment_type=e_type,
                        quantity=qty, capacity_label=cap_lbl, is_running=running,
                        last_started_at=(ts_now - timedelta(minutes=25)) if running else None,
                        last_stopped_at=None if running else (ts_now - timedelta(hours=2)),
                    )

        _seed_farm("farm_murugan", "poultry", [
            ("Broiler Shed A", UnitType.COOP, 600, "1800", "Annur Poultry Point",
             [("Laying Hens", 420, "48.00", HealthStatus.HEALTHY), ("Country Chicks", 180, "14.00", HealthStatus.HEALTHY)],
             [("Auto Food Distributor Line A", EquipmentType.AUTO_FEEDER, 4, "50 kg hopper", True),
              ("Nipple Auto Drinker Line", EquipmentType.AUTO_DRINKER, 3, "200 L tank", True)]),
            ("Layer Shed B", UnitType.COOP, 400, "1200", "Annur Poultry Point",
             [("White Layer Hens", 250, "28.50", HealthStatus.READY)],
             [("Auto Food Distributor Line B", EquipmentType.AUTO_FEEDER, 2, "40 kg hopper", False),
              ("Cooling Fogger Fan", EquipmentType.COOLING_FAN, 2, "1.5 HP", True)]),
        ])
        _seed_farm("farm_raja", "goat", [
            ("Raised Slatted Pen #1", UnitType.PEN, 80, "950", "Udumalpet Goat Farm",
             [("Adult Does", 38, "34.00", HealthStatus.HEALTHY), ("Goat Kids", 18, "8.00", HealthStatus.HEALTHY)],
             [("Auto Trough Feeder", EquipmentType.AUTO_FEEDER, 3, "35 kg trough", True),
              ("Motorized Chaff Cutter", EquipmentType.CHAFF_CUTTER, 1, "3 HP", False)]),
            ("Breeding Pen #2", UnitType.PEN, 40, "600", "Udumalpet Goat Farm",
             [("Breeding Bucks", 12, "14.00", HealthStatus.HEALTHY)],
             [("Auto Water Drinker", EquipmentType.AUTO_DRINKER, 2, "100 L bowl", True)]),
        ])
        _seed_farm("farm_karthi_fish", "fish", [
            ("North Tilapia Pond", UnitType.POND, 5000, "4500", "Aliyar Fish Pond",
             [("Tilapia Stock", 2800, "42.00", HealthStatus.HEALTHY), ("Rohu Fingerlings", 1200, "12.00", HealthStatus.HEALTHY)],
             [("Paddlewheel Aerator #1", EquipmentType.AERATOR, 2, "2 HP", True),
              ("Auto Fish Feeder", EquipmentType.AUTO_FEEDER, 2, "60 kg hopper", True)]),
            ("South Rohu Pond", UnitType.POND, 3000, "3200", "Aliyar Fish Pond",
             [("Rohu & Catla", 1600, "24.00", HealthStatus.READY)],
             [("Pond Water Pump", EquipmentType.WATER_PUMP, 1, "5 HP", False)]),
        ])
        _seed_farm("farm_anitha", "cattle", [
            ("Main Dairy Barn", UnitType.BARN, 30, "2200", "Kinathukadavu Farm",
             [("HF Milking Cows", 16, "190.00", HealthStatus.HEALTHY), ("Calves", 6, "22.00", HealthStatus.HEALTHY)],
             [("Automatic Milking Machine", EquipmentType.MILKING_MACHINE, 2, "Double bucket", True),
              ("Barn Cooling Fan", EquipmentType.COOLING_FAN, 3, "2 HP", True),
              ("Chaff Cutter Unit", EquipmentType.CHAFF_CUTTER, 1, "5 HP", False)]),
        ])
        _seed_farm("farm_velu_duck", "duck", [
            ("East Duck Pond & Shed", UnitType.POND, 500, "2000", "Sulur Duck Farm",
             [("Khaki Campbell Laying Ducks", 260, "32.00", HealthStatus.HEALTHY), ("Ducklings", 90, "7.50", HealthStatus.HEALTHY)],
             [("Auto Food Distributor", EquipmentType.AUTO_FEEDER, 2, "45 kg hopper", True),
              ("Auto Water Drinker", EquipmentType.AUTO_DRINKER, 2, "150 L tank", True),
              ("Duck Egg Incubator", EquipmentType.INCUBATOR, 1, "300 eggs", False)]),
        ])

        self.stdout.write(self.style.SUCCESS("Seeded 10 vegetables, 10 accounts, listings, waste lots, manure, 6 vehicles, irrigation plots/motors, farm ops, demo payments & invoices."))
        self.stdout.write(f"Demo password: {password}")
