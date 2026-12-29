"""Tamil display mapping for seeded demo person, business, and village names.

Only applied when active language is Tamil ('ta'). Any custom text typed by real users
that is not in this mapping stays untouched exactly as typed.
"""
from django.utils.translation import get_language

DEMO_NAME_TA = {
    # Demo person names
    "Admin (Demo)": "நிர்வாகி (மாதிரி)",
    "Anitha (Demo)": "அனிதா (மாதிரி)",
    "Divya (Demo)": "திவ்யா (மாதிரி)",
    "Karthi Aqua Fish Farm (Demo)": "கார்த்தி மீன் பண்ணை (மாதிரி)",
    "Karthik (Demo)": "கார்த்திக் (மாதிரி)",
    "Karthik Fresh Mart Pvt Ltd": "கார்த்திக் பிரெஷ் மார்ட் பிரைவேட் லிமிடெட்",
    "Kumar (Demo)": "குமார் (மாதிரி)",
    "Malar (Demo)": "மலர் (மாதிரி)",
    "Murugan (Demo)": "முருகன் (மாதிரி)",
    "Raja Goat Farm (Demo)": "ராஜா ஆட்டுப் பண்ணை (மாதிரி)",
    "Velu Duck Farm (Demo)": "வேலு வாத்துப் பண்ணை (மாதிரி)",
    "Ravi (Demo)": "ரவி (மாதிரி)",
    "Ravi Agro Logistics": "ரவி அக்ரோ லாஜிஸ்டிக்ஸ்",
    "Selvam (Demo)": "செல்வம் (மாதிரி)",
    "Siva Cargo (Demo)": "சிவா கார்கோ (மாதிரி)",
    "Siva Cargo Services": "சிவா கார்கோ சர்வீசஸ்",
    # Demo village / hub / farm names
    "Aliyar Fish Pond": "ஆழியாறு மீன் குளம்",
    "Annur Poultry Point": "அன்னூர் கோழிப் பண்ணை மையம்",
    "Central Office": "மத்திய அலுவலகம்",
    "Gandhipuram Market": "காந்திபுரம் சந்தை",
    "Kinathukadavu Farm": "கிணத்துக்கடவு பண்ணை",
    "Mettupalayam": "மேட்டுப்பாளையம்",
    "Pollachi North": "பொள்ளாச்சி வடக்கு",
    "RS Puram Point": "ஆர்.எஸ். புரம் மையம்",
    "Salem": "சேலம்",
    "Singanallur Hub": "சிங்காநல்லூர் மையம்",
    "Sulur": "சூலூர்",
    "Avinashi": "அவிநாசி",
    "Thondamuthur": "தொண்டாமுத்தூர்",
    "Thondamuthur Village": "தொண்டாமுத்தூர் கிராமம்",
    "Udumalpet Goat Farm": "உடுமலை ஆட்டுப் பண்ணை",
    "Sulur Duck Farm": "சூலூர் வாத்துப் பண்ணை",
    "Ukkadam Hub": "உக்கடம் மையம்",
    "Vellalore Waste Store": "வெள்ளலூர் கழிவு மையம்",
    "Vellalore Wastage Store": "வெள்ளலூர் கழிவு மையம்",
    "Village": "கிராமம்",
}


def localize_text(value: str) -> str:
    """Return Tamil equivalent for known demo person/village names when language is Tamil."""
    if not value:
        return value
    lang = (get_language() or "en").lower()
    if not lang.startswith("ta"):
        return value
    text = str(value).strip()
    return DEMO_NAME_TA.get(text, value)
