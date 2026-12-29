"""
Uzhavan Mini AI — Smart Live Data Analyst & Voice Navigator (English + Tamil + Tanglish).

Key capabilities:
- Fuzzy typo matching (stdlib difflib) so casual spelling / voice-recognition errors work cleanly.
- Detects BOTH entity + intent (e.g. "Thondamuthur la tomato evlo?" filters Tomato IN Thondamuthur).
- Full ecosystem coverage: Vegetables, Meat/Eggs/Live Animals, Green Wastage, Organic Manure,
  Transport + lowest 10km rates, My Orders, Invoices/Payments (private), and Farmer-only Irrigation.
- Returns structured fields: reply, understood (what AI detected), intent, cards, follow_ups,
  navigate_url, action_label, auto_navigate=False (ALWAYS waits for user click).
"""
from decimal import Decimal
import difflib
import re

from django.contrib.auth.models import User
from django.db.models import Avg, Count, Max, Min, Sum
from django.utils import timezone

from core.i18n_names import localize_text
from core.models import Role, Vegetable
from core.permissions import get_user_role
from market.models import Listing, ListingStatus, Order
from transport.models import Trip, Vehicle
from waste.models import (
    FarmRequest,
    MEAT_ANIMAL_PRODUCT_TYPES,
    MANURE_PRODUCT_TYPES,
    ManureListing,
    ManureOrder,
    WasteDisposition,
    WasteLot,
)

VEG_SYNONYMS = {
    "tomato": ["தக்காளி", "thakkali", "thakali", "takkali", "tomato", "tamato", "tomoto"],
    "onion": ["வெங்காயம்", "vengayam", "vengaym", "vengaiyam", "onion", "onions", "onin"],
    "brinjal": ["கத்திரிக்காய்", "கத்தரிக்காய்", "kathirikkai", "katharikai", "kathirikai", "kathiri", "brinjal", "eggplant"],
    "potato": ["உருளைக்கிழங்கு", "உருளை", "urulai", "urulaikizhangu", "urulakizhangu", "potato", "potatoes", "poteto"],
    "carrot": ["கேரட்", "kerat", "carrot", "carrots", "carot"],
    "chilli": ["மிளகாய்", "milagai", "milaga", "chilli", "chili", "chillies", "green chilli"],
    "ladies-finger": ["வெண்டைக்காய்", "வெண்டை", "vendakkai", "vendakai", "vendai", "ladies finger", "lady finger", "okra", "bhindi"],
    "cabbage": ["முட்டைக்கோஸ்", "muttaikose", "muttaikos", "cabbage", "cabage"],
    "beetroot": ["பீட்ரூட்", "beetroot", "beet"],
    "pumpkin": ["பூசணிக்காய்", "பூசணி", "poosani", "poosanikkai", "pumpkin"],
}

MEAT_SYNONYMS = {
    "eggs": ["முட்டை", "muttai", "mutai", "egg", "eggs"],
    "chicken": ["கோழி", "kozhi", "koli", "chicken", "broiler", "poultry meat"],
    "goat": ["ஆடு", "ஆட்டிறைச்சி", "aadu", "aatu", "mutton", "goat"],
    "fish": ["மீன்", "meen", "fish", "tilapia", "rohu"],
    "general": ["இறைச்சி", "கறி", "meat", "kari", "non veg", "nonveg", "live animal"],
}

VILLAGE_SYNONYMS = {
    "Thondamuthur": ["thondamuthur", "தொண்டாமுத்தூர்", "thondamuthor"],
    "Pollachi": ["pollachi", "பொள்ளாச்சி", "polachi"],
    "Gandhipuram": ["gandhipuram", "காந்திபுரம்", "gandipuram"],
    "RS Puram": ["rs puram", "rspuram", "ஆர்.எஸ். புரம்"],
    "Ukkadam": ["ukkadam", "உக்கடம்", "ukadam"],
    "Singanallur": ["singanallur", "சிங்காநல்லூர்"],
    "Vellalore": ["vellalore", "வெள்ளலூர்", "velalore"],
    "Kinathukadavu": ["kinathukadavu", "கிணத்துக்கடவு"],
    "Annur": ["annur", "அன்னூர்"],
    "Mettupalayam": ["mettupalayam", "மேட்டுப்பாளையம்"],
    "Udumalpet": ["udumalpet", "உடுமலை", "udumalai"],
    "Aliyar": ["aliyar", "ஆழியாறு"],
    "Sulur": ["sulur", "சூலூர்"],
    "Avinashi": ["avinashi", "அவிநாசி"],
    "Salem": ["salem", "சேலம்"],
}

TANGLISH_MARKERS = {
    "enna", "evlo", "evvalavu", "ethana", "ethanai", "iruku", "irukka", "irukku", "irukaa",
    "venum", "sollu", "sollunga", "kammi", "kuraivu", "vilai", "kaikari", "santhai",
    "thakkali", "takkali", "vengayam", "kathiri", "kathirikkai", "urulai", "milagai", "vendakkai",
    "poosani", "uram", "eru", "kazhivu", "vandi", "vaganam", "otunar", "thira", "ponga",
    "po", "kaatu", "kaattu", "vivaram", "moththa", "ennoda", "enoda", "namba", "inga",
    "epdi", "eppadi", "yaaru", "yaar", "enga", "mathu", "podu", "kudu", "kudunga",
    "paakanum", "paaka", "paaru", "virkanum", "vaanganum", "vanakkam", "kari", "kozhi",
    "aadu", "meen", "muttai", "thanni", "nilam", "acre", "motor", "oduthu", "panam",
    "billu", "la", "ku", "mudiyum", "ethu", "edhu", "kammiana", "athiga",
}

FUZZY_KEYWORDS = {
    "tomato": "tomato",
    "onion": "onion",
    "brinjal": "brinjal",
    "potato": "potato",
    "carrot": "carrot",
    "chilli": "chilli",
    "cabbage": "cabbage",
    "beetroot": "beetroot",
    "pumpkin": "pumpkin",
    "manure": "manure",
    "vermicompost": "manure",
    "transport": "transport",
    "vehicle": "transport",
    "tractor": "transport",
    "irrigation": "irrigation",
    "motor": "irrigation",
    "cultivation": "irrigation",
    "invoice": "invoice",
    "payment": "invoice",
    "orders": "orders",
    "summary": "summary",
    "cheapest": "cheapest",
    "expiring": "expiring",
    "chicken": "chicken",
    "mutton": "goat",
    "wastage": "waste",
}


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-zA-Z\u0b80-\u0bff]+", text.lower())


def _has_any(text: str, words: list[str]) -> bool:
    return any(w.lower() in text for w in words)


def _fuzzy_hits(text: str) -> set[str]:
    """Catch minor spelling typos using difflib (e.g. 'tomto' -> 'tomato', 'irigation' -> 'irrigation')."""
    hits = set()
    for tok in _tokens(text):
        if len(tok) < 4:
            continue
        match = difflib.get_close_matches(tok, list(FUZZY_KEYWORDS.keys()), n=1, cutoff=0.78)
        if match:
            hits.add(FUZZY_KEYWORDS[match[0]])
    return hits


def _detect_mode(text: str, lang: str) -> str:
    if any("\u0b80" <= ch <= "\u0bff" for ch in text):
        return "ta"
    toks = set(_tokens(text))
    if toks & TANGLISH_MARKERS:
        return "tanglish"
    if (lang or "en").lower().startswith("ta"):
        return "ta"
    return "en"


def _detect_veg(text: str, fuzzy: set[str]) -> str | None:
    for code, words in VEG_SYNONYMS.items():
        if _has_any(text, words):
            return code
    for code in VEG_SYNONYMS:
        if code in fuzzy:
            return code
    return None


def _detect_village(text: str) -> str | None:
    for canonical, words in VILLAGE_SYNONYMS.items():
        if _has_any(text, words):
            return canonical
    return None


def _detect_meat(text: str, fuzzy: set[str]) -> str | None:
    for key, words in MEAT_SYNONYMS.items():
        if _has_any(text, words):
            return key
    for key in ("chicken", "goat", "fish", "eggs"):
        if key in fuzzy:
            return key
    return None


def _pick(mode: str, en: str, ta: str, tanglish: str) -> str:
    if mode == "ta":
        return ta
    if mode == "tanglish":
        return tanglish
    return en


def _default_follow_ups(mode: str, user=None) -> list[dict]:
    role = get_user_role(user) if (user and user.is_authenticated) else None
    items = [
        {"label": _pick(mode, "Tomato price", "தக்காளி விலை", "Thakkali vilai"), "q": _pick(mode, "Tomato price?", "தக்காளி விலை என்ன?", "thakkali vilai enna?")},
        {"label": _pick(mode, "Cheapest veg", "குறைந்த விலை", "Kammi vilai"), "q": _pick(mode, "Which vegetable is cheapest?", "கம்மியான விலை எது?", "kammiana vilai ethu?")},
        {"label": _pick(mode, "Transport rates", "போக்குவரத்து கட்டணம்", "Transport rate"), "q": _pick(mode, "Transport details and lowest rate", "போக்குவரத்து விவரம் மற்றும் குறைந்த வாடகை", "transport rate enna?")},
        {"label": _pick(mode, "Green Wastage", "பசுமைக் கழிவு", "Green Wastage"), "q": _pick(mode, "Green Waste feed-safe stock?", "பசுமைக் கழிவு தீவன இருப்பு எவ்வளவு?", "waste stock evlo?")},
    ]
    if role == Role.FARMER:
        items.insert(0, {
            "label": _pick(mode, "My motors ON/OFF", "என் மோட்டார் நிலை", "En motor status"),
            "q": _pick(mode, "How many motors are running on my land?", "என் நிலத்தில் எத்தனை மோட்டார்கள் இயங்குகின்றன?", "en land-la ethana motor oduthu?"),
        })
    elif user and user.is_authenticated:
        items.insert(0, {
            "label": _pick(mode, "My invoices", "என் ரசீதுகள்", "En invoices"),
            "q": _pick(mode, "Show my invoices and payments", "என் ரசீது மற்றும் கட்டண விவரம்", "en invoice vivaram"),
        })
    return items[:4]


def _resp(
    reply: str,
    *,
    intent: str,
    understood: str = "",
    cards: list | None = None,
    navigate_url: str = "",
    action_label: str = "",
    follow_ups: list | None = None,
    theme_action: str = "",
    lang_action: str = "",
    confidence: str = "high",
) -> dict:
    payload = {
        "reply": reply,
        "intent": intent,
        "understood": understood,
        "confidence": confidence,
        "cards": cards or [],
        "navigate_url": navigate_url,
        "action_label": action_label,
        "follow_ups": follow_ups or [],
        "auto_navigate": False,
    }
    if theme_action:
        payload["theme_action"] = theme_action
    if lang_action:
        payload["lang_action"] = lang_action
    return payload


def answer_query(raw_query: str, *, user=None, lang: str = "en") -> dict:
    """
    Analyze live DB records in English, Tamil, or Tanglish.
    ALWAYS returns auto_navigate=False so Mini AI finishes speaking and waits for user click.
    """
    clean = (raw_query or "").strip()
    text = clean.lower()
    mode = _detect_mode(text, lang)
    fuzzy = _fuzzy_hits(text)
    now = timezone.now()
    role = get_user_role(user) if (user and user.is_authenticated) else None

    if not clean:
        return _resp(
            _pick(
                mode,
                "Hi! Ask me anything about live prices, transport rates, manure, meat & eggs, wastage stock, orders, invoices, or irrigation.",
                "வணக்கம்! நேரடி காய்கறி விலை, போக்குவரத்து வாடகை, உரம், இறைச்சி, கழிவு இருப்பு, ஆர்டர்கள், ரசீதுகள் அல்லது நீர்ப்பாசனம் பற்றி கேளுங்கள்.",
                "Vanakkam! Live veg vilai, transport rate, uram, kari, waste stock, orders, invoice illa irrigation pathi enna venalum kelunga.",
            ),
            intent="greeting",
            understood=_pick(mode, "Ready to help", "உதவத் தயார்", "Ready"),
            follow_ups=_default_follow_ups(mode, user),
        )

    # 0. Greeting / Help
    if _has_any(text, ["hi", "hello", "hey", "vanakkam", "வணக்கம்", "help", "உதவி", "what can you do", "ena panna mudiyum", "enna panna mudiyum", "guide"]):
        if len(clean.split()) <= 5:
            return _resp(
                _pick(
                    mode,
                    "Vanakkam! I am Uzhavan Mini AI. I can analyze live vegetable prices by village, find cheapest deals, check meat/eggs & organic manure, check Green Wastage feed-safe stock, compare transport 10km rates, summarize your orders & invoices, and (for Farmers) check land & running motors.",
                    "வணக்கம்! நான் உழவன் மினி AI. காய்கறி விலை, குறைந்த விலை விற்பனையாளர், இறைச்சி/முட்டை, இயற்கை உரம், பசுமைக் கழிவு இருப்பு, போக்குவரத்து வாடகை, ஆர்டர்கள், ரசீதுகள் மற்றும் விவசாயி நீர்ப்பாசன மோட்டார் நிலையை உடனுக்குடன் சொல்வேன்.",
                    "Vanakkam! Naan Uzhavan Mini AI. Live veg vilai, village-wise rates, kammi vilai farmer, kari/muttai, uram, Green Wastage stock, transport 10km rate, orders, invoices, and farmers-ku motor ON/OFF status ellam live-aa solluren!",
                ),
                intent="greeting",
                understood=_pick(mode, "Greeting & Help", "வணக்கம் & உதவி", "Greeting & Help"),
                follow_ups=_default_follow_ups(mode, user),
            )

    # 1. Theme & Language quick controls
    if _has_any(text, ["இருள்", "கருப்பு", "dark mode", "dark theme", "night mode", "dark podu", "irul"]):
        return _resp(
            _pick(mode, "Dark mode enabled!", "இருள் பயன்முறை இயக்கப்பட்டது!", "Dark mode on pannitten!"),
            intent="theme",
            understood=_pick(mode, "Theme → Dark", "தீம் → இருள்", "Theme → Dark"),
            theme_action="dark",
        )
    if _has_any(text, ["வெளிச்சம்", "வெள்ளை", "light mode", "light theme", "day mode", "light podu", "velicham"]):
        return _resp(
            _pick(mode, "Light mode enabled!", "ஒளி பயன்முறை இயக்கப்பட்டது!", "Light mode on pannitten!"),
            intent="theme",
            understood=_pick(mode, "Theme → Light", "தீம் → ஒளி", "Theme → Light"),
            theme_action="light",
        )
    if _has_any(text, ["switch to tamil", "tamil mode", "தமிழ்ல", "தமிழில்", "tamil la mathu", "tamil mathu"]):
        return _resp(
            _pick(mode, "Click the button below to switch the website to Tamil.", "தமிழுக்கு மாற கீழே உள்ள பொத்தானைத் தட்டவும்.", "Tamil-ku maara keezha irukura button click pannunga."),
            intent="language",
            understood=_pick(mode, "Language → Tamil", "மொழி → தமிழ்", "Language → Tamil"),
            lang_action="ta",
            action_label="தமிழுக்கு மாற்று",
        )
    if _has_any(text, ["switch to english", "english mode", "ஆங்கிலம்", "ஆங்கிலத்தில்", "english la mathu", "english mathu"]):
        return _resp(
            _pick(mode, "Click the button below to switch the website to English.", "ஆங்கிலத்திற்கு மாற கீழே உள்ள பொத்தானைத் தட்டவும்.", "English-ku maara keezha irukura button click pannunga."),
            intent="language",
            understood=_pick(mode, "Language → English", "மொழி → English", "Language → English"),
            lang_action="en",
            action_label="Switch to English",
        )

    veg_code = _detect_veg(text, fuzzy)
    village = _detect_village(text)
    meat_key = _detect_meat(text, fuzzy)

    active_listings = Listing.objects.filter(
        status=ListingStatus.LISTED, available_qty_kg__gt=0, expires_at__gt=now
    ).select_related("vegetable", "farmer", "farmer__profile")

    # 2. Farmer-only Irrigation & Motor Status (STRICTLY private to Farmers!)
    if _has_any(text, ["irrigation", "நீர்ப்பாசனம்", "motor", "மோட்டார்", "pump", "பம்ப்", "land", "நிலம்", "acre", "ஏக்கர்", "cultivation", "சாகுபடி", "borewell", "thanni", "nilam", "oduthu", "payir"]) or "irrigation" in fuzzy:
        if not (user and user.is_authenticated) or role != Role.FARMER:
            return _resp(
                _pick(
                    mode,
                    "Irrigation land & motor details are strictly private and visible only to logged-in Farmers.",
                    "நீர்ப்பாசனம், நில அளவு மற்றும் மோட்டார் விவரங்கள் உள்நுழைந்த விவசாயிகளுக்கு மட்டுமே காட்டப்படும்.",
                    "Irrigation land & motor details Farmer login panna mattum tha kaatum — vera yaarum paakka mudiyathu.",
                ),
                intent="irrigation_denied",
                understood=_pick(mode, "Irrigation (Private)", "நீர்ப்பாசனம் (தனிப்பட்டது)", "Irrigation (Farmer Only)"),
                navigate_url="/login/" if not (user and user.is_authenticated) else "",
                action_label=_pick(mode, "Sign in as Farmer", "விவசாயியாக உள்நுழை", "Farmer Login") if not (user and user.is_authenticated) else "",
                follow_ups=_default_follow_ups(mode, user),
            )
        from irrigation.models import CropCultivation, CultivationStatus, FarmLand, IrrigationMotor

        lands = FarmLand.objects.filter(farmer=user)
        motors = IrrigationMotor.objects.filter(farmer=user)
        cults = CropCultivation.objects.filter(farmer=user).exclude(status=CultivationStatus.HARVESTED)
        total_acres = lands.aggregate(s=Sum("area_acres"))["s"] or Decimal("0.00")
        total_m = motors.count()
        on_m = motors.filter(is_running=True).count()
        off_m = total_m - on_m
        crop_names = ", ".join(list(cults.values_list("crop_name", flat=True)[:5])) or "-"
        cards = [
            {"label": _pick(mode, "Total Land Area", "மொத்த நிலப் பரப்பு", "Motha Nilam"), "value": f"{total_acres:.2f} " + _pick(mode, "acres", "ஏக்கர்", "acres")},
            {"label": _pick(mode, "Motors Running / Total", "இயங்கும் / மொத்த மோட்டார்கள்", "Odura / Motha Motor"), "value": f"{on_m} ON / {off_m} OFF ({total_m})"},
            {"label": _pick(mode, "Active Cultivations", "தற்போதைய சாகுபடிகள்", "Active Payir"), "value": f"{cults.count()} ({crop_names})"},
        ]
        reply = _pick(
            mode,
            f"You have {total_acres:.2f} acres across {lands.count()} plots. {on_m} of {total_m} motors are currently RUNNING (ON), and {off_m} are stopped. Active crops: {crop_names}.",
            f"உங்களுக்கு {lands.count()} பகுதிகளில் மொத்தம் {total_acres:.2f} ஏக்கர் நிலம் உள்ளது. {total_m} மோட்டார்களில் {on_m} இப்போது இயங்குகிறது (ON), {off_m} நிறுத்தப்பட்டுள்ளது. சாகுபடி: {crop_names}.",
            f"Unga land {lands.count()} plots-la {total_acres:.2f} acres irukku. {total_m} motors-la {on_m} ippo ON-la oduthu, {off_m} OFF-la irukku. Active payir: {crop_names}.",
        )
        return _resp(
            reply,
            intent="irrigation",
            understood=_pick(mode, "Irrigation · Land & Motors", "நீர்ப்பாசனம் · நிலம் & மோட்டார்", "Irrigation · Motors"),
            cards=cards,
            navigate_url="/irrigation/",
            action_label=_pick(mode, "Open Irrigation", "நீர்ப்பாசனம் திற", "Irrigation Open"),
            follow_ups=[
                {"label": _pick(mode, "Sell vegetable", "காய்கறி விற்க", "Kaikari virka"), "q": _pick(mode, "Create vegetable listing", "காய்கறி விற்க", "kaikari virkanum")},
                {"label": _pick(mode, "Manure price", "உரம் விலை", "Uram vilai"), "q": _pick(mode, "Manure price?", "இயற்கை உரம் விலை என்ன?", "uram vilai enna?")},
            ],
        )

    # 3. Specific Vegetable Live Analysis (supports combined Village filter!)
    if veg_code:
        veg = Vegetable.objects.filter(code=veg_code).first()
        veg_en = veg.name_en if veg else veg_code.title()
        veg_ta = veg.name_ta if veg else veg_en
        qs = active_listings.filter(vegetable__code=veg_code)
        village_note = None
        if village:
            qs_v = qs.filter(village_area__icontains=village)
            if qs_v.exists():
                qs = qs_v
            else:
                village_note = village
                village = None

        agg = qs.aggregate(
            cnt=Count("id"),
            total_kg=Sum("available_qty_kg"),
            min_p=Min("price_per_kg"),
            max_p=Max("price_per_kg"),
            avg_p=Avg("price_per_kg"),
        )
        loc_display = localize_text(village) if village else ""
        if agg["cnt"]:
            top = qs.order_by("price_per_kg").first()
            hrs_left = max(0, int((top.expires_at - now).total_seconds() // 3600)) if top else 0
            cards = [
                {"label": _pick(mode, "Live Listings", "பட்டியல்கள்", "Live Listings"), "value": str(agg["cnt"])},
                {"label": _pick(mode, "Total Stock", "மொத்த இருப்பு", "Motha Iruppu"), "value": f"{agg['total_kg']:.0f} kg"},
                {"label": _pick(mode, "Price Range", "விலை வரம்பு", "Vilai Range"), "value": f"₹{agg['min_p']:.0f} – ₹{agg['max_p']:.0f}/kg"},
                {"label": _pick(mode, "Average Price", "சராசரி விலை", "Average Vilai"), "value": f"₹{agg['avg_p']:.0f}/kg"},
            ]
            if top:
                phone = top.farmer.profile.contact_phone if hasattr(top.farmer, "profile") else ""
                cards.append({
                    "label": _pick(mode, "Best Deal Seller", "குறைந்த விலை விவசாயி", "Best Deal Farmer"),
                    "value": f"{top.farmer.profile.display_name} ({localize_text(top.village_area)}) • {phone} • {hrs_left}h".strip(),
                })
            where_en = f" in {village}" if village else ""
            where_ta = f" ({loc_display})" if village else ""
            where_tg = f" {village}-la" if village else ""
            note_en = f" (No stock directly in {village_note}, showing all areas.)" if village_note else ""
            reply = _pick(
                mode,
                f"{veg_en}{where_en}: {agg['cnt']} listings with {agg['total_kg']:.0f} kg available. Prices range ₹{agg['min_p']:.0f}–₹{agg['max_p']:.0f}/kg (avg ₹{agg['avg_p']:.0f}/kg). Best deal is {top.farmer.profile.display_name} at ₹{top.price_per_kg:.0f}/kg.{note_en}",
                f"{veg_ta}{where_ta}: {agg['cnt']} பட்டியல்களில் {agg['total_kg']:.0f} கிலோ உள்ளது. விலை ₹{agg['min_p']:.0f}–₹{agg['max_p']:.0f}/கிலோ (சராசரி ₹{agg['avg_p']:.0f}). குறைந்த விலை: {top.farmer.profile.display_name} (₹{top.price_per_kg:.0f}/கிலோ).",
                f"{veg_en}{where_tg}: {agg['cnt']} listings-la {agg['total_kg']:.0f} kg irukku. Vilai ₹{agg['min_p']:.0f}–₹{agg['max_p']:.0f}/kg (avg ₹{agg['avg_p']:.0f}). Kammi vilai: {top.farmer.profile.display_name} ₹{top.price_per_kg:.0f}/kg-la tharanga!",
            )
        else:
            cards = []
            reply = _pick(
                mode,
                f"No active {veg_en} listings right now.",
                f"தற்போது {veg_ta} பட்டியல்கள் இல்லை.",
                f"Ippo {veg_en} listings ethuvum illa.",
            )
        nav = f"/market/?veg={veg_code}" + (f"&area={village}" if village else "")
        return _resp(
            reply,
            intent="vegetable_price",
            understood=_pick(
                mode,
                f"{veg_en}" + (f" · {village}" if village else "") + " · Live Price",
                f"{veg_ta}" + (f" · {loc_display}" if village else "") + " · நேரடி விலை",
                f"{veg_en}" + (f" · {village}" if village else "") + " · Vilai",
            ),
            cards=cards,
            navigate_url=nav,
            action_label=_pick(mode, f"Open {veg_en}", f"{veg_ta} சந்தை திற", f"{veg_en} Open Pannu"),
            follow_ups=[
                {"label": _pick(mode, "Cheapest overall", "மிகக் குறைந்த விலை", "Lowest overall"), "q": _pick(mode, "Cheapest vegetable?", "கம்மியான விலை எது?", "kammiana vilai ethu?")},
                {"label": _pick(mode, "Transport rates", "போக்குவரத்து வாடகை", "Transport rate"), "q": _pick(mode, "Transport details", "போக்குவரத்து விவரம்", "transport rate enna?")},
            ],
        )

    # 4. Meat, Eggs & Live Animals
    if meat_key and not _has_any(text, ["manure", "uram", "eru", "உரம்", "எரு", "கழிவு", "waste", "kazhivu"]):
        mqs = ManureListing.objects.filter(is_active=True, available_qty_kg__gt=0, manure_type__in=MEAT_ANIMAL_PRODUCT_TYPES).select_related("farm_owner__profile")
        type_filter = {
            "eggs": ["eggs"],
            "chicken": ["chicken_meat", "live_chicken"],
            "goat": ["mutton_meat", "live_goat"],
            "fish": ["fish_meat", "live_fish"],
        }.get(meat_key)
        if type_filter:
            mqs = mqs.filter(manure_type__in=type_filter)
        agg = mqs.aggregate(cnt=Count("id"), min_p=Min("price_per_kg"), max_p=Max("price_per_kg"))
        if agg["cnt"]:
            top_items = list(mqs.order_by("price_per_kg")[:4])
            cards = [
                {
                    "label": f"{x.get_manure_type_display()} • {localize_text(x.village_area)}",
                    "value": f"₹{x.price_per_kg:.0f} / {x.get_unit_display()} • {x.available_qty_kg:.0f}",
                }
                for x in top_items
            ]
            reply = _pick(
                mode,
                f"Found {agg['cnt']} farm-direct meat, egg & live animal listings starting from ₹{agg['min_p']:.0f} up to ₹{agg['max_p']:.0f}.",
                f"பண்ணையிலிருந்து நேரடியாக {agg['cnt']} இறைச்சி, முட்டை & உயிர் விலங்குப் பட்டியல்கள் உள்ளன (₹{agg['min_p']:.0f} முதல் ₹{agg['max_p']:.0f} வரை).",
                f"Direct farm-la {agg['cnt']} kari / muttai / live animal listings irukku (₹{agg['min_p']:.0f} lendhu ₹{agg['max_p']:.0f} varai).",
            )
        else:
            cards = []
            reply = _pick(mode, "No matching meat, egg or live animal listings right now.", "தற்போது அந்த இறைச்சி / முட்டைப் பட்டியல்கள் இல்லை.", "Ippo antha meat / muttai listings illa.")
        return _resp(
            reply,
            intent="meat_animals",
            understood=_pick(mode, "Meat, Eggs & Live Animals", "இறைச்சி, முட்டை & விலங்குகள்", "Meat & Animals"),
            cards=cards,
            navigate_url="/market/meat-animals/",
            action_label=_pick(mode, "Open Meat & Animals", "இறைச்சி & விலங்குகள் திற", "Meat & Animals Open"),
            follow_ups=_default_follow_ups(mode, user),
        )

    # 5. Invoices & Payments (privacy-checked!)
    if _has_any(text, ["invoice", "bill", "gst", "receipt", "payment", "paid", "refund", "ரசீது", "கட்டணம்", "பணம்", "billu", "panam"]) or "invoice" in fuzzy:
        if not (user and user.is_authenticated):
            return _resp(
                _pick(
                    mode,
                    "Please sign in first to view your private payments and GST invoices.",
                    "உங்கள் ரசீதுகள் மற்றும் கட்டணங்களைப் பார்க்க முதலில் உள்நுழையவும்.",
                    "Unga private invoices & payments paakka mudhal-la login pannunga.",
                ),
                intent="invoice_login",
                understood=_pick(mode, "Invoices (Login Required)", "ரசீதுகள் (உள்நுழைவு தேவை)", "Invoices (Login)"),
                navigate_url="/login/",
                action_label=_pick(mode, "Open Sign in", "உள்நுழை திற", "Login Open"),
            )
        from django.db.models import Q
        from payments.models import Invoice, Payment, PaymentStatus

        invs = Invoice.objects.filter(Q(buyer=user) | Q(seller=user)).order_by("-created_at")
        pays = Payment.objects.filter(payer=user)
        paid_sum = pays.filter(status=PaymentStatus.SUCCESS).aggregate(s=Sum("amount"))["s"] or Decimal("0.00")
        latest = invs.first()
        cards = [
            {"label": _pick(mode, "My Invoices", "என் ரசீதுகள்", "En Invoices"), "value": str(invs.count())},
            {"label": _pick(mode, "Total Paid", "மொத்தம் செலுத்தியது", "Total Paid"), "value": f"₹{paid_sum:.2f}"},
        ]
        if latest:
            cards.append({"label": _pick(mode, "Latest Invoice", "சமீபத்திய ரசீது", "Latest Invoice"), "value": f"{latest.invoice_no} • ₹{latest.total:.2f}"})
        reply = _pick(
            mode,
            f"You have {invs.count()} invoices and ₹{paid_sum:.2f} in successful payments." + (f" Latest invoice: {latest.invoice_no}." if latest else ""),
            f"உங்களுக்கு {invs.count()} ரசீதுகளும் ₹{paid_sum:.2f} வெற்றிகரமான கட்டணங்களும் உள்ளன." + (f" சமீபத்திய ரசீது: {latest.invoice_no}." if latest else ""),
            f"Ungalukku {invs.count()} invoices irukku, total paid ₹{paid_sum:.2f}." + (f" Latest: {latest.invoice_no}." if latest else ""),
        )
        return _resp(
            reply,
            intent="invoices",
            understood=_pick(mode, "Invoices & Payments", "ரசீதுகள் & கட்டணங்கள்", "Invoices & Payments"),
            cards=cards,
            navigate_url="/payments/invoices/",
            action_label=_pick(mode, "Open Invoices", "ரசீதுகளைத் திற", "Invoices Open"),
        )

    # 6. Cheapest / Highest price
    if _has_any(text, ["cheap", "lowest", "low price", "best price", "கம்மி", "குறைந்த", "மலிவு", "kammi", "kuraivu", "kammiana", "sasta"]) or "cheapest" in fuzzy:
        qs = active_listings.filter(village_area__icontains=village) if village else active_listings
        cheapest = list(qs.order_by("price_per_kg")[:3])
        if cheapest:
            c0 = cheapest[0]
            name0 = c0.vegetable.name_ta if mode == "ta" else c0.vegetable.name_en
            cards = [
                {
                    "label": f"{(x.vegetable.name_ta if mode == 'ta' else x.vegetable.name_en)} ({x.get_grade_display()})",
                    "value": f"₹{x.price_per_kg:.0f}/kg • {x.available_qty_kg:.0f} kg • {localize_text(x.village_area)}",
                }
                for x in cheapest
            ]
            reply = _pick(
                mode,
                f"Lowest priced listing right now is {name0} at ₹{c0.price_per_kg:.0f}/kg in {c0.village_area} ({c0.available_qty_kg:.0f} kg left).",
                f"மிகக் குறைந்த விலையில் {name0} ₹{c0.price_per_kg:.0f}/கிலோவுக்கு {localize_text(c0.village_area)}-இல் உள்ளது.",
                f"Romba kammi vilai-la {name0} ₹{c0.price_per_kg:.0f}/kg-ku {c0.village_area}-la irukku ({c0.available_qty_kg:.0f} kg).",
            )
        else:
            cards = []
            reply = _pick(mode, "No active listings right now.", "தற்போது பட்டியல்கள் இல்லை.", "Ippo listings ethuvum illa.")
        return _resp(
            reply,
            intent="cheapest",
            understood=_pick(mode, "Best Lowest Prices", "மிகக் குறைந்த விலைகள்", "Kammi Vilai"),
            cards=cards,
            navigate_url="/market/?sort=price_asc",
            action_label=_pick(mode, "View Lowest Prices", "குறைந்த விலை வரிசை", "Kammi Vilai Paaru"),
        )

    if _has_any(text, ["highest", "expensive", "max price", "costly", "அதிக விலை", "உயர்ந்த விலை", "athiga", "athigam", "adhigam"]):
        top = active_listings.order_by("-price_per_kg").first()
        cards = []
        if top:
            nm = top.vegetable.name_ta if mode == "ta" else top.vegetable.name_en
            cards.append({"label": nm, "value": f"₹{top.price_per_kg:.0f}/kg • {localize_text(top.village_area)}"})
            reply = _pick(
                mode,
                f"Highest priced listing is {nm} at ₹{top.price_per_kg:.0f}/kg.",
                f"அதிக விலை பட்டியல் {nm} ₹{top.price_per_kg:.0f}/கிலோ.",
                f"Athiga vilai listing {nm} ₹{top.price_per_kg:.0f}/kg-la irukku.",
            )
        else:
            reply = _pick(mode, "No active listings.", "பட்டியல்கள் இல்லை.", "Listings illa.")
        return _resp(
            reply,
            intent="highest_price",
            understood=_pick(mode, "Highest Prices", "அதிக விலைகள்", "Athiga Vilai"),
            cards=cards,
            navigate_url="/market/?sort=price_desc",
            action_label=_pick(mode, "View Highest Prices", "அதிக விலை வரிசை", "Athiga Vilai Paaru"),
        )

    # 7. Expiring soon
    if _has_any(text, ["expir", "soon", "spoil", "காலாவதி", "சீக்கிரம்", "kalavathi", "seekiram"]) or "expiring" in fuzzy:
        soon = list(active_listings.order_by("expires_at")[:3])
        cards = [
            {
                "label": f"{(x.vegetable.name_ta if mode == 'ta' else x.vegetable.name_en)} ({x.readable_id})",
                "value": f"{max(0, int((x.expires_at - now).total_seconds() // 3600))}h • {x.available_qty_kg:.0f} kg",
            }
            for x in soon
        ]
        reply = _pick(
            mode,
            f"Found {len(soon)} listings expiring soonest. Unsold stock moves automatically to Green Wastage after expiry.",
            f"விரைவில் காலாவதியாகும் {len(soon)} பட்டியல்கள் உள்ளன. விற்காத இருப்பு தானாக பசுமைக் கழிவுக்குச் செல்லும்.",
            f"Seekiram expire aagura {len(soon)} listings irukku. Sell aagadhathu auto-vaa Green Wastage-ku pogum.",
        )
        return _resp(
            reply,
            intent="expiring",
            understood=_pick(mode, "Expiring Soon Alerts", "காலாவதி எச்சரிக்கை", "Expiring Soon"),
            cards=cards,
            navigate_url="/market/?sort=expiring",
            action_label=_pick(mode, "View Expiring Soon", "காலாவதி பட்டியல்", "Expiring Soon Paaru"),
        )

    # 8. Sell / Create actions
    if _has_any(text, ["காய்கறி விற்க", "விற்கணும்", "விற்க", "புதிய பட்டியல்", "sell veg", "sell vegetable", "add vegetable", "create listing", "new listing", "virkanum", "kaikari virka"]):
        return _resp(
            _pick(mode, "Ready to open Create Vegetable Listing. Click below when ready.", "புதிய காய்கறிப் பட்டியல் பக்கத்தைத் திறக்கக் கீழே தட்டவும்.", "Pudhu vegetable list poda page ready-aa irukku. Keezha click pannunga."),
            intent="navigate_sell_veg",
            understood=_pick(mode, "Action → Sell Vegetable", "செயல் → காய்கறி விற்க", "Sell Vegetable"),
            navigate_url="/market/listings/new/",
            action_label=_pick(mode, "Sell Vegetable", "காய்கறி விற்க", "Kaikari Virka Open"),
        )
    if _has_any(text, ["உரம் விற்க", "உரம் சேர்", "sell manure", "add manure", "list manure", "uram virka"]):
        return _resp(
            _pick(mode, "Ready to open List Natural Manure. Click below.", "இயற்கை உரம் பட்டியல் பக்கத்தைத் திறக்க கீழே தட்டவும்.", "Manure list poda page ready. Keezha click pannunga."),
            intent="navigate_sell_manure",
            understood=_pick(mode, "Action → List Manure", "செயல் → உரம் விற்க", "List Manure"),
            navigate_url="/waste/manure/new/",
            action_label=_pick(mode, "List Manure", "உரம் விற்க", "Uram Virka Open"),
        )

    # 9. Organic Manure live analytics (strictly manure products only)
    if _has_any(text, ["இயற்கை உரம்", "உரம்", "எரு", "மண்புழு", "uram", "eru", "manure", "vermicompost", "fertilizer"]) or "manure" in fuzzy:
        mqs = ManureListing.objects.filter(is_active=True, available_qty_kg__gt=0, manure_type__in=MANURE_PRODUCT_TYPES)
        agg = mqs.aggregate(cnt=Count("id"), kg=Sum("available_qty_kg"), min_p=Min("price_per_kg"), max_p=Max("price_per_kg"))
        if agg["cnt"]:
            cards = [
                {"label": _pick(mode, "Manure Listings", "உரப் பட்டியல்கள்", "Uram Listings"), "value": str(agg["cnt"])},
                {"label": _pick(mode, "Total Stock", "மொத்த இருப்பு", "Motha Iruppu"), "value": f"{agg['kg']:.0f} kg"},
                {"label": _pick(mode, "Price Range", "விலை வரம்பு", "Vilai Range"), "value": f"₹{agg['min_p']:.0f} – ₹{agg['max_p']:.0f}/kg"},
            ]
            reply = _pick(
                mode,
                f"Organic Manure market has {agg['cnt']} listings totaling {agg['kg']:.0f} kg, priced ₹{agg['min_p']:.0f} to ₹{agg['max_p']:.0f}/kg.",
                f"இயற்கை உரம் சந்தையில் {agg['cnt']} பட்டியல்கள், மொத்தம் {agg['kg']:.0f} கிலோ உள்ளது (₹{agg['min_p']:.0f}–₹{agg['max_p']:.0f}/கிலோ).",
                f"Iyarkai uram {agg['cnt']} listings-la motham {agg['kg']:.0f} kg irukku. Vilai ₹{agg['min_p']:.0f} lendhu ₹{agg['max_p']:.0f}/kg varai.",
            )
        else:
            cards = []
            reply = _pick(mode, "No manure listings right now.", "தற்போது உரப் பட்டியல்கள் இல்லை.", "Ippo uram listings illa.")
        return _resp(
            reply,
            intent="manure",
            understood=_pick(mode, "Organic Manure Market", "இயற்கை உரச் சந்தை", "Manure Market"),
            cards=cards,
            navigate_url="/waste/manure/",
            action_label=_pick(mode, "Open Manure Market", "உர சந்தை திற", "Manure Open Pannu"),
        )

    # 10. Green Wastage live analytics
    if _has_any(text, ["green waste", "green wastage", "பசுமைக் கழிவு", "பசுமை கழிவு", "கழிவு", "தீவனம்", "பழைய காய்கறி", "kazhivu", "waste", "wastage", "feed", "compost"]) or "waste" in fuzzy:
        total_lots = WasteLot.objects.count()
        fs_kg = WasteLot.objects.filter(disposition=WasteDisposition.FEED_SAFE, available_qty_kg__gt=0).aggregate(s=Sum("available_qty_kg"))["s"] or Decimal("0")
        unsorted = WasteLot.objects.filter(disposition=WasteDisposition.UNSORTED).count()
        compost = WasteLot.objects.filter(disposition=WasteDisposition.COMPOST_ONLY).count()
        cards = [
            {"label": _pick(mode, "Total Lots", "மொத்த தொகுதிகள்", "Motha Lots"), "value": str(total_lots)},
            {"label": _pick(mode, "Feed-safe Stock", "தீவன இருப்பு", "Feed-safe Iruppu"), "value": f"{fs_kg:.0f} kg"},
            {"label": _pick(mode, "Unsorted Lots", "பிரிக்காதவை", "Unsorted Lots"), "value": str(unsorted)},
            {"label": _pick(mode, "Compost Only", "உரத்திற்கு மட்டும்", "Compost Only"), "value": str(compost)},
        ]
        reply = _pick(
            mode,
            f"Green Waste has {total_lots} lots total: {fs_kg:.0f} kg feed-safe stock ready for animal farms, {unsorted} unsorted lots, and {compost} compost-only lots.",
            f"பசுமைக் கழிவில் மொத்தம் {total_lots} தொகுதிகள்: பாதுகாப்பான தீவனம் {fs_kg:.0f} கிலோ, பிரிக்காதவை {unsorted}, உரத்திற்கு மட்டும் {compost}.",
            f"Green Waste-la motham {total_lots} lots: Feed-safe {fs_kg:.0f} kg ready-aa irukku, {unsorted} unsorted, {compost} compost-only.",
        )
        return _resp(
            reply,
            intent="green_waste",
            understood=_pick(mode, "Green Wastage · Feed Safety", "பசுமைக் கழிவு · தீவன பாதுகாப்பு", "Green Wastage"),
            cards=cards,
            navigate_url="/waste/",
            action_label=_pick(mode, "Open Green Waste", "பசுமைக் கழிவு திற", "Green Waste Open"),
        )

    # 11. Transport live analytics (drivers, vehicles, lowest 10km rate!)
    if _has_any(text, ["போக்குவரத்து", "லாரி", "வண்டி", "வாகனம்", "டிராக்டர்", "ஓட்டுநர்", "வாடகை", "transport", "truck", "lorry", "tractor", "van", "vehicle", "driver", "map", "vandi", "vaganam", "otunar", "rent"]) or "transport" in fuzzy:
        drivers = User.objects.filter(profile__role=Role.TRANSPORTER).select_related("profile")
        vehs = Vehicle.objects.filter(is_active=True)
        avail_cnt = vehs.filter(is_available=True).count()
        min_rent = vehs.filter(rent_per_10km__gt=0).aggregate(m=Min("rent_per_10km"))["m"] or Decimal("0")
        cheapest_v = vehs.filter(rent_per_10km__gt=0).order_by("rent_per_10km").first()
        cards = [
            {"label": _pick(mode, "Available Vehicles", "கிடைக்கும் வாகனங்கள்", "Available Vandi"), "value": f"{avail_cnt} / {vehs.count()}"},
        ]
        if cheapest_v:
            cards.append({
                "label": _pick(mode, "Lowest 10 km Rent", "குறைந்த 10 கிமீ வாடகை", "Lowest 10km Rate"),
                "value": f"₹{min_rent:.0f}/10 km • {cheapest_v.vehicle_number} ({cheapest_v.get_vehicle_type_display()})",
            })
        for d in drivers[:3]:
            cards.append({"label": d.profile.display_name, "value": f"{d.profile.contact_phone or '-'} • {localize_text(d.profile.village_area)}"})
        reply = _pick(
            mode,
            f"{avail_cnt} of {vehs.count()} vehicles are available across {drivers.count()} transporters." + (f" Lowest rate starts at ₹{min_rent:.0f} per 10 km." if cheapest_v else ""),
            f"{drivers.count()} ஓட்டுநர்களிடம் {vehs.count()} வாகனங்களில் {avail_cnt} இப்போது கிடைக்கின்றன." + (f" குறைந்த வாடகை ₹{min_rent:.0f}/10 கிமீ." if cheapest_v else ""),
            f"Ippo {drivers.count()} transporters-kitta {avail_cnt}/{vehs.count()} vandi available-aa irukku." + (f" Lowest rent ₹{min_rent:.0f}/10 km!" if cheapest_v else ""),
        )
        return _resp(
            reply,
            intent="transport",
            understood=_pick(mode, "Transport · Fleet & 10 km Rates", "போக்குவரத்து · வாகனம் & வாடகை", "Transport · Rates"),
            cards=cards,
            navigate_url="/transport/",
            action_label=_pick(mode, "Open Transport", "போக்குவரத்து திற", "Transport Open"),
        )

    # 12. My Orders / Bookings
    if _has_any(text, ["ஆர்டர்", "முன்பதிவு", "order", "orders", "booking", "bookings", "ennoda order"]) or "orders" in fuzzy:
        if user and user.is_authenticated:
            my_o = Order.objects.filter(buyer=user).count()
            inc_o = Order.objects.filter(listing__farmer=user).count()
            my_m = ManureOrder.objects.filter(farmer_buyer=user).count()
            my_f = FarmRequest.objects.filter(farm_owner=user).count()
            cards = [
                {"label": _pick(mode, "My Veg Bookings", "என் காய்கறி ஆர்டர்கள்", "En Veg Orders"), "value": str(my_o)},
                {"label": _pick(mode, "Incoming Orders", "வந்த ஆர்டர்கள்", "Vandha Orders"), "value": str(inc_o)},
                {"label": _pick(mode, "Manure Orders", "உர ஆர்டர்கள்", "Uram Orders"), "value": str(my_m)},
                {"label": _pick(mode, "Feed Requests", "தீவனக் கோரிக்கைகள்", "Feed Requests"), "value": str(my_f)},
            ]
            reply = _pick(
                mode,
                f"You have {my_o} vegetable bookings, {inc_o} incoming orders, {my_m} manure orders, and {my_f} feed requests.",
                f"உங்களுக்கு {my_o} காய்கறி முன்பதிவுகள், {inc_o} வந்த ஆர்டர்கள், {my_m} உர ஆர்டர்கள் உள்ளன.",
                f"Ungalukku {my_o} veg bookings, {inc_o} vandha orders, {my_m} uram orders irukku.",
            )
            url = "/market/orders/"
            lbl = _pick(mode, "Open Orders", "ஆர்டர்களைத் திற", "Orders Open Pannu")
        else:
            cards = []
            reply = _pick(mode, "Please sign in first to view your personal orders.", "உங்கள் ஆர்டர்களைப் பார்க்க முதலில் உள்நுழையவும்.", "Unga orders paakka mudhal-la login pannunga.")
            url = "/login/"
            lbl = _pick(mode, "Open Sign in", "உள்நுழை திற", "Login Open Pannu")
        return _resp(reply, intent="orders", understood=_pick(mode, "My Orders & Bookings", "என் ஆர்டர்கள்", "Orders"), cards=cards, navigate_url=url, action_label=lbl)

    # 13. Direct page shortcuts
    SIMPLE_PAGES = [
        (["அனைத்து பிரிவு", "பார்வையிடு", "எல்லாம்", "explore", "all sections", "ellam"], "/explore/", "Explore", "அனைத்துப் பிரிவுகள்", "Ellam Paaru"),
        (["கட்டுப்பாட்டு", "பலகை", "dashboard"], "/dashboard/", "Dashboard", "கட்டுப்பாட்டுப் பலகை", "Dashboard Open"),
        (["அறிவிப்பு", "செய்தி", "alerts", "alert", "notification"], "/notifications/", "Notifications", "அறிவிப்புகள்", "Alerts Open"),
        (["சுயவிவரம்", "profile"], "/profile/", "Profile", "சுயவிவரம்", "Profile Open"),
        (["தணிக்கை", "audit"], "/audit-logs/", "Audit Logs", "தணிக்கைப் பதிவுகள்", "Audit Logs"),
        (["உள்நுழை", "லாகின்", "login", "sign in"], "/login/", "Sign in", "உள்நுழை", "Login Open"),
        (["பதிவு", "register", "sign up"], "/register/", "Register", "பதிவு செய்", "Register Open"),
        (["முகப்பு", "ஹோம்", "home"], "/", "Home", "முகப்பு", "Home Open"),
        (["என் பட்டியல்", "my listings"], "/market/my-listings/", "My Listings", "என் பட்டியல்கள்", "My Listings"),
    ]
    for keys, url, lbl_en, lbl_ta, lbl_tg in SIMPLE_PAGES:
        if _has_any(text, keys):
            return _resp(
                _pick(mode, f"{lbl_en} is ready. Click below to open it.", f"{lbl_ta} பக்கம் தயாராக உள்ளது. திறக்க கீழே தட்டவும்.", f"{lbl_en} page ready-aa irukku. Open panna keezha click pannunga."),
                intent="shortcut",
                understood=_pick(mode, f"Open → {lbl_en}", f"திற → {lbl_ta}", f"Open → {lbl_en}"),
                navigate_url=url,
                action_label=_pick(mode, f"Open {lbl_en}", f"{lbl_ta} திற", lbl_tg),
            )

    # 14. Live Full Website Summary
    if _has_any(text, ["summary", "overview", "stats", "status", "report", "detail", "how many", "total", "market", "santhai", "சந்தை", "சுருக்கம்", "மொத்தம்", "விவரம்", "எத்தனை", "நிலை", "moththa", "vivaram", "evlo", "ethana"]) or "summary" in fuzzy:
        veg_agg = active_listings.aggregate(cnt=Count("id"), kg=Sum("available_qty_kg"))
        veg_cnt = veg_agg["cnt"] or 0
        veg_kg = veg_agg["kg"] or Decimal("0")
        manure_cnt = ManureListing.objects.filter(is_active=True, available_qty_kg__gt=0, manure_type__in=MANURE_PRODUCT_TYPES).count()
        meat_cnt = ManureListing.objects.filter(is_active=True, available_qty_kg__gt=0, manure_type__in=MEAT_ANIMAL_PRODUCT_TYPES).count()
        fs_lots = WasteLot.objects.filter(disposition=WasteDisposition.FEED_SAFE, available_qty_kg__gt=0).count()
        veh_cnt = Vehicle.objects.filter(is_active=True, is_available=True).count()
        cards = [
            {"label": _pick(mode, "Vegetables", "காய்கறிகள்", "Vegetables"), "value": f"{veg_cnt} ({veg_kg:.0f} kg)"},
            {"label": _pick(mode, "Meat, Eggs & Animals", "இறைச்சி & விலங்குகள்", "Meat & Animals"), "value": str(meat_cnt)},
            {"label": _pick(mode, "Green Waste Feed-safe", "பசுமைக் கழிவு தீவனம்", "Green Waste Lots"), "value": str(fs_lots)},
            {"label": _pick(mode, "Organic Manure", "இயற்கை உரம்", "Manure Listings"), "value": str(manure_cnt)},
            {"label": _pick(mode, "Available Vehicles", "கிடைக்கும் வாகனங்கள்", "Available Vandi"), "value": str(veh_cnt)},
        ]
        reply = _pick(
            mode,
            f"Live summary: {veg_cnt} vegetable listings ({veg_kg:.0f} kg), {meat_cnt} meat/egg listings, {fs_lots} feed-safe Green Waste lots, {manure_cnt} manure listings, and {veh_cnt} available vehicles.",
            f"நேரடி சுருக்கம்: {veg_cnt} காய்கறிப் பட்டியல்கள் ({veg_kg:.0f} கிலோ), {meat_cnt} இறைச்சி/முட்டை, {fs_lots} பசுமைக் கழிவு தீவனத் தொகுதிகள், {manure_cnt} உரம், {veh_cnt} வாகனங்கள்.",
            f"Live summary: {veg_cnt} veg ({veg_kg:.0f} kg), {meat_cnt} meat/muttai, {fs_lots} Green Waste feed lots, {manure_cnt} uram, and {veh_cnt} vandi available-aa irukku!",
        )
        return _resp(
            reply,
            intent="summary",
            understood=_pick(mode, "Full Platform Summary", "முழுத் தள சுருக்கம்", "Full Summary"),
            cards=cards,
            navigate_url="/market/",
            action_label=_pick(mode, "Open Market", "சந்தை திற", "Santhai Open Pannu"),
        )

    # 15. Smart Village / Farmer Search Fallback + Helpful Suggestions
    search_term = village or clean
    matches = active_listings.filter(village_area__icontains=search_term) | active_listings.filter(farmer__first_name__icontains=search_term)
    cnt = matches.count()
    if cnt:
        cards = [
            {
                "label": f"{(m.vegetable.name_ta if mode == 'ta' else m.vegetable.name_en)} • {localize_text(m.village_area)}",
                "value": f"₹{m.price_per_kg:.0f}/kg • {m.available_qty_kg:.0f} kg",
            }
            for m in matches[:4]
        ]
        reply = _pick(
            mode,
            f"Found {cnt} live listings matching '{search_term}'. Click below to view them.",
            f"'{localize_text(search_term)}' பகுதியில் {cnt} பட்டியல்கள் கிடைத்துள்ளன. பார்க்க கீழே தட்டவும்.",
            f"'{search_term}' la {cnt} live listings kedaichirukku. Paakka keezha click pannunga.",
        )
        confidence = "medium"
    else:
        cards = []
        reply = _pick(
            mode,
            f"I didn't find an exact match for '{clean}'. Try tapping one of the smart suggestions below, or search the market directly.",
            f"'{clean}'-க்கு நேரடி விவரம் இல்லை. கீழே உள்ள பரிந்துரைகளில் ஒன்றைத் தட்டவும் அல்லது சந்தையில் தேடவும்.",
            f"'{clean}'-ku exact answer kedaikala. Keezha irukura suggestions-la onnu click pannunga illa market-la search pannunga.",
        )
        confidence = "low"
    return _resp(
        reply,
        intent="search_fallback",
        understood=_pick(mode, f"Search → '{search_term}'", f"தேடல் → '{search_term}'", f"Search → '{search_term}'"),
        confidence=confidence,
        cards=cards,
        navigate_url=f"/market/?area={search_term}",
        action_label=_pick(mode, f"Search '{search_term}'", f"'{search_term}' தேடு", f"'{search_term}' Search"),
        follow_ups=_default_follow_ups(mode, user),
    )
