"""
backend/geocoder.py - Resolves Chennai venue names and areas to exact GPS coordinates.

Lookup order: a known venue (exact pin) -> a known locality (area centre) -> city centre.
"""
import re
from typing import Dict, Any, Optional

# Venues with verified coordinates. Keys are lowercase substrings matched against
# the venue/area text pulled off a poster.
KNOWN_VENUES = {
    "backyard": {"area": "Adyar", "lat": 13.0078, "lng": 80.2552, "venue": "The Backyard, 53/23 3rd Main Rd, Gandhi Nagar, Adyar"},
    "ariakoodam": {"area": "Thiruvanmiyur", "lat": 12.9866, "lng": 80.2608, "venue": "Ariakoodam, Thiruvanmiyur, Chennai"},
    "koyambedu flower market": {"area": "Koyambedu", "lat": 13.0694, "lng": 80.1948, "venue": "Koyambedu Flower Market, Koyambedu"},
    "arimathumbi": {"area": "Guindy", "lat": 13.0044, "lng": 80.1982, "venue": "Arimathumbi, 1/38 North Parade Road, St. Thomas Mount"},
    "brunch theory": {"area": "Nungambakkam", "lat": 13.0604, "lng": 80.2437, "venue": "Brunch Theory, KNK Road, Nungambakkam"},
    "phoenix marketcity": {"area": "Velachery", "lat": 12.9915, "lng": 80.2166, "venue": "Phoenix Marketcity, Velachery Main Road"},
    "theosophical": {"area": "Adyar", "lat": 13.0069, "lng": 80.2661, "venue": "Theosophical Society Grounds, Besant Avenue"},
    "tidel park": {"area": "OMR", "lat": 12.9897, "lng": 80.2483, "venue": "Tidel Park Auditorium, Rajiv Gandhi Salai"},
    "iit madras": {"area": "Taramani", "lat": 12.9915, "lng": 80.2337, "venue": "IIT Madras Research Park, Kanagam Road"},
    "elliot's beach": {"area": "Besant Nagar", "lat": 13.0003, "lng": 80.2736, "venue": "Elliot's Beach Promenade, 6th Avenue"},
    "kasimedu": {"area": "Royapuram", "lat": 13.1252, "lng": 80.2989, "venue": "Kasimedu Fishing Harbour, Suryanarayana Chetty Street"},
    "dakshinachitra": {"area": "ECR", "lat": 12.8223, "lng": 80.2373, "venue": "DakshinaChitra Open Air Theatre, Muttukadu"},
    "alliance française": {"area": "Nungambakkam", "lat": 13.0645, "lng": 80.2458, "venue": "Alliance Française of Madras, College Road"},
    "alliance francaise": {"area": "Nungambakkam", "lat": 13.0645, "lng": 80.2458, "venue": "Alliance Française of Madras, College Road"},
    "chennai trade centre": {"area": "Guindy", "lat": 13.0185, "lng": 80.1915, "venue": "Chennai Trade Centre, Mount Poonamallee Road"},
}

# Neighbourhood centres, mostly from OpenStreetMap (c) OpenStreetMap contributors.
NEIGHBOURHOODS = {
    "Adyar": (13.0064, 80.2578),
    "Akkarai": (12.9029, 80.2479),
    "Alandur": (13.0031, 80.2044),
    "Alwarpet": (13.0339, 80.2545),
    "Ambattur": (13.1056, 80.164),
    "Aminjikarai": (13.0721, 80.2205),
    "Anna Nagar": (13.0882, 80.2073),
    "Ashok Nagar": (13.0359, 80.2146),
    "Avadi": (13.119, 80.0936),
    "Besant Nagar": (12.9997, 80.2682),
    "Chetpet": (13.0717, 80.2438),
    "Chromepet": (12.9497, 80.1356),
    "Egmore": (13.0728, 80.2577),
    "George Town": (13.0921, 80.2822),
    "Gopalapuram": (13.0497, 80.2582),
    "Guindy": (13.0087, 80.2204),
    "Injambakkam": (12.9189, 80.2513),
    "KK Nagar": (13.041, 80.1994),
    "Karapakkam": (12.9178, 80.2307),
    "Kelambakkam": (12.7871, 80.22),
    "Kilpauk": (13.0832, 80.238),
    "Kodambakkam": (13.0492, 80.2243),
    "Kolathur": (13.1236, 80.2102),
    "Kottivakkam": (12.9705, 80.2615),
    "Kotturpuram": (13.0194, 80.2436),
    "Koyambedu": (13.0715, 80.1998),
    "Madipakkam": (12.9611, 80.2001),
    "Medavakkam": (12.9171, 80.1923),
    "Meenambakkam": (12.9866, 80.1726),
    "Mogappair": (13.0835, 80.1841),
    "Muttukadu": (12.823, 80.242),
    "Mylapore": (13.0316, 80.27),
    "Nandanam": (13.0328, 80.2405),
    "Nanganallur": (12.9801, 80.1849),
    "Navalur": (12.8459, 80.2265),
    "Neelankarai": (12.9455, 80.2575),
    "Nungambakkam": (13.0621, 80.2405),
    "Palavakkam": (12.96, 80.256),
    "Pallavaram": (12.9655, 80.1451),
    "Pallikaranai": (12.9305, 80.2078),
    "Perambur": (13.1127, 80.242),
    "Perungudi": (12.971, 80.2418),
    "Poonamallee": (13.0417, 80.1007),
    "Porur": (13.0325, 80.1583),
    "Purasawalkam": (13.0893, 80.255),
    "Raja Annamalai Puram": (13.0245, 80.2539),
    "Ramapuram": (13.0314, 80.1789),
    "Royapettah": (13.0555, 80.264),
    "Royapuram": (13.1146, 80.294),
    "Saidapet": (13.0208, 80.224),
    "Saligramam": (13.057, 80.2037),
    "Selaiyur": (12.9178, 80.138),
    "Shenoy Nagar": (13.0787, 80.2273),
    "Sholinganallur": (12.8981, 80.2307),
    "Siruseri": (12.8368, 80.2034),
    "T Nagar": (13.0386, 80.2336),
    "Tambaram": (12.9245, 80.1151),
    "Taramani": (12.9849, 80.2404),
    "Teynampet": (13.0443, 80.2498),
    "Thiruvanmiyur": (12.9859, 80.2644),
    "Thoraipakkam": (12.9502, 80.2407),
    "Thousand Lights": (13.0588, 80.2557),
    "Tondiarpet": (13.1278, 80.2896),
    "Triplicane": (13.0604, 80.2751),
    "Uthandi": (12.8688, 80.2472),
    "Vadapalani": (13.0526, 80.2127),
    "Valasaravakkam": (13.043, 80.1752),
    "Velachery": (12.9773, 80.2209),
    "Vepery": (13.0843, 80.2623),
    "Virugambakkam": (13.0523, 80.1917),
    "West Mambalam": (13.0409, 80.22),
}
# Other spellings seen on posters -> the name above.
ALIASES = {
    "shollinganallur": "Sholinganallur", "solinganallur": "Sholinganallur",
    "thuraipakkam": "Thoraipakkam", "neelangarai": "Neelankarai", "tnagar": "T Nagar",
    "thyagaraya nagar": "T Nagar", "k k nagar": "KK Nagar", "r a puram": "Raja Annamalai Puram",
    "ra puram": "Raja Annamalai Puram", "st thomas mount": "Guindy", "purasaiwakkam": "Purasawalkam",
}
# Long roads run through many neighbourhoods: used only when nothing else is named.
ROADS = {
    "ecr": ("ECR", 12.8223, 80.2373), "east coast road": ("ECR", 12.8223, 80.2373),
    "omr": ("OMR", 12.9897, 80.2483), "old mahabalipuram road": ("OMR", 12.9897, 80.2483),
    "gst road": ("GST Road", 12.9655, 80.1451),
}
_ROAD_AFTER = re.compile(r"\s+(?:main\s+road|high\s+road|road|salai)(?!\w)")

DEFAULT_CHENNAI = {"lat": 13.0400, "lng": 80.2500, "area": "Chennai"}


def normalize(text: str) -> str:
    """Lower case, with dots dropped so "T. Nagar" and "St. Thomas Mount" match."""
    return re.sub(r"\s+", " ", (text or "").lower().replace(".", " ")).strip()


def _positions(text: str, name: str):
    return re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)", text)


def _mentions(text: str, name: str) -> bool:
    """Whole words only: "ecr" matches "ECR Road" but not "Secretariat"."""
    return next(_positions(text, name), None) is not None


def find_neighbourhood(text: str) -> Optional[str]:
    """The neighbourhood an address is in.

    Indian addresses run from small to big, so the last one named wins. A name
    that is part of a road ("Velachery Main Road") only counts if it's the only one.
    """
    text = normalize(text)
    names = {normalize(n): n for n in NEIGHBOURHOODS}
    names.update(ALIASES)
    found = []  # (not part of a road, position, name)
    for key, name in names.items():
        for m in _positions(text, key):
            found.append((_ROAD_AFTER.match(text, m.end()) is None, m.start(), name))
    return max(found)[2] if found else None


def road_name(value: Optional[str]) -> Optional[str]:
    """"ECR Road" -> "ECR"; None when the value isn't just one of the long roads."""
    key = re.sub(r"\s+road$", "", normalize(value or ""))
    road = ROADS.get(key) or ROADS.get(normalize(value or ""))
    return road[0] if road else None


def choose_area(model_area: Optional[str], geo: Dict[str, Any]) -> str:
    """A known venue's area, else the model's, but never a road over a neighbourhood."""
    given = (model_area or "").strip()
    if geo["precision"] == "venue" or not given or (road_name(given) and geo["precision"] == "area"):
        return geo["area"]
    return given


def resolve_venue_coordinates(venue: str, area: Optional[str] = None) -> Dict[str, Any]:
    """Resolves venue and area strings to lat/lng and a standardized area name.

    Returns {"lat", "lng", "area", "precision"} plus "venue" (the canonical
    venue string) when a known venue matched. precision is "venue", "area",
    "road" or "city".
    """
    text = normalize(f"{venue or ''}, {area or ''}")
    given_area = area.strip() if area and area.strip() else None

    for key, v in KNOWN_VENUES.items():
        if _mentions(text, normalize(key)):
            return {"lat": v["lat"], "lng": v["lng"], "area": v["area"],
                    "venue": v["venue"], "precision": "venue"}

    hood = find_neighbourhood(text)
    if hood:
        lat, lng = NEIGHBOURHOODS[hood]
        return {"lat": lat, "lng": lng, "precision": "area",
                "area": hood if not given_area or road_name(given_area) else given_area}

    for key, (road, lat, lng) in ROADS.items():
        if _mentions(text, key):
            return {"lat": lat, "lng": lng, "area": given_area or road, "precision": "road"}

    return {"lat": DEFAULT_CHENNAI["lat"], "lng": DEFAULT_CHENNAI["lng"],
            "area": given_area or DEFAULT_CHENNAI["area"], "precision": "city"}
