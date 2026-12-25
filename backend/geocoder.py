"""
backend/geocoder.py - Resolves Chennai venue names and areas to exact GPS coordinates.

Lookup order: a known venue (exact pin) -> a known locality (area centre) -> city centre.
"""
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
    # Major Chennai Sabhas & Cultural Auditoriums
    "music academy": {"area": "Royapettah", "lat": 13.0475, "lng": 80.2546, "venue": "The Music Academy, TTK Road, Royapettah"},
    "ttk auditorium": {"area": "Royapettah", "lat": 13.0475, "lng": 80.2546, "venue": "The Music Academy, TTK Road, Royapettah"},
    "narada gana sabha": {"area": "Alwarpet", "lat": 13.0358, "lng": 80.2543, "venue": "Narada Gana Sabha, TTK Road, Alwarpet"},
    "krishna gana sabha": {"area": "T Nagar", "lat": 13.0457, "lng": 80.2374, "venue": "Sri Krishna Gana Sabha, Maharajapuram Santhanam Salai, T Nagar"},
    "vani mahal": {"area": "T Nagar", "lat": 13.0468, "lng": 80.2449, "venue": "Sri Thyaga Brahma Gana Sabha (Vani Mahal), G. N. Chetty Road, T Nagar"},
    "thyaga brahma gana sabha": {"area": "T Nagar", "lat": 13.0468, "lng": 80.2449, "venue": "Sri Thyaga Brahma Gana Sabha (Vani Mahal), G. N. Chetty Road, T Nagar"},
    "mylapore fine arts": {"area": "Mylapore", "lat": 13.0363, "lng": 80.2647, "venue": "Mylapore Fine Arts Club, Oliver Road, Mylapore"},
    "bharatiya vidya bhavan": {"area": "Mylapore", "lat": 13.0338, "lng": 80.2683, "venue": "Bharatiya Vidya Bhavan, East Mada Street, Mylapore"},
    "kalakshetra": {"area": "Thiruvanmiyur", "lat": 12.9905, "lng": 80.2623, "venue": "Kalakshetra Foundation, Thiruvanmiyur"},
    "bharat kalachar": {"area": "T Nagar", "lat": 13.0451, "lng": 80.2414, "venue": "Bharat Kalachar, Habibullah Road, T Nagar"},
    "rasika ranjani": {"area": "Mylapore", "lat": 13.0353, "lng": 80.2654, "venue": "Rasika Ranjani Sabha, Sundareswarar Street, Mylapore"},
    "arkay convention": {"area": "Mylapore", "lat": 13.0389, "lng": 80.2618, "venue": "Arkay Convention Centre, Luz, Mylapore"},
    "kamarajar arangam": {"area": "Teynampet", "lat": 13.0432, "lng": 80.2512, "venue": "Kamarajar Arangam, Anna Salai, Teynampet"},
    "museum theatre": {"area": "Egmore", "lat": 13.0706, "lng": 80.2571, "venue": "Museum Theatre, Pantheon Road, Egmore"},
    "tamil isai sangam": {"area": "George Town", "lat": 13.0879, "lng": 80.2856, "venue": "Raja Annamalai Mandram (Tamil Isai Sangam), Esplanade"},
    "raja annamalai": {"area": "George Town", "lat": 13.0879, "lng": 80.2856, "venue": "Raja Annamalai Mandram (Tamil Isai Sangam), Esplanade"},
    "hamsadhwani": {"area": "Adyar", "lat": 13.0056, "lng": 80.2575, "venue": "Hamsadhwani (Youth Hostel), Indira Nagar, Adyar"},
    "obul reddy": {"area": "T Nagar", "lat": 13.0472, "lng": 80.2457, "venue": "Sri P. Obul Reddy Hall, Vani Mahal Campus, T Nagar"},
    "nandalala": {"area": "Mylapore", "lat": 13.0342, "lng": 80.2612, "venue": "Nandalala Cultural Centre, Dr. Ranga Road, Mylapore"},
    "r.k. convention": {"area": "Mylapore", "lat": 13.0389, "lng": 80.2618, "venue": "R. K. Convention Centre, Mylapore"},
    "parthasarathy swami sabha": {"area": "Mylapore", "lat": 13.0372, "lng": 80.2681, "venue": "Vidya Bharathi (Sri Parthasarathy Swami Sabha), Bheemasena Garden Street, Mylapore"},
    "vidya bharathi": {"area": "Mylapore", "lat": 13.0372, "lng": 80.2681, "venue": "Vidya Bharathi, Bheemasena Garden Street, Mylapore"},
    "indian fine arts": {"area": "T Nagar", "lat": 13.0439, "lng": 80.2442, "venue": "Ethiraja Kalyana Nilayam (Indian Fine Arts Society), TTK Road, Alwarpet"},
    "ethiraja kalyana": {"area": "Alwarpet", "lat": 13.0439, "lng": 80.2442, "venue": "Ethiraja Kalyana Nilayam, TTK Road, Alwarpet"},
    "beachville": {"area": "Alwarpet", "lat": 13.0381, "lng": 80.2528, "venue": "Beachville Coffee Roasters, Alwarpet"},
    "sastra university": {"area": "Vadapalani", "lat": 13.0500, "lng": 80.2121, "venue": "SASTRA University Chennai Campus, Vadapalani"},
}

CHENNAI_LOCALITIES = {
    "adyar": {"lat": 13.0078, "lng": 80.2552, "area": "Adyar"},
    "besant nagar": {"lat": 13.0003, "lng": 80.2736, "area": "Besant Nagar"},
    "thiruvanmiyur": {"lat": 12.9866, "lng": 80.2608, "area": "Thiruvanmiyur"},
    "koyambedu": {"lat": 13.0694, "lng": 80.1948, "area": "Koyambedu"},
    "velachery": {"lat": 12.9915, "lng": 80.2166, "area": "Velachery"},
    "omr": {"lat": 12.9897, "lng": 80.2483, "area": "OMR"},
    "taramani": {"lat": 12.9915, "lng": 80.2337, "area": "Taramani"},
    "guindy": {"lat": 13.0044, "lng": 80.1982, "area": "Guindy"},
    "st. thomas mount": {"lat": 13.0044, "lng": 80.1982, "area": "Guindy"},
    "nungambakkam": {"lat": 13.0604, "lng": 80.2437, "area": "Nungambakkam"},
    "mylapore": {"lat": 13.0333, "lng": 80.2667, "area": "Mylapore"},
    "alwarpet": {"lat": 13.0345, "lng": 80.2520, "area": "Alwarpet"},
    "royapuram": {"lat": 13.1252, "lng": 80.2989, "area": "Royapuram"},
    "ecr": {"lat": 12.8223, "lng": 80.2373, "area": "ECR"},
    "egmore": {"lat": 13.0784, "lng": 80.2612, "area": "Egmore"},
    "t nagar": {"lat": 13.0418, "lng": 80.2341, "area": "T Nagar"},
    "t. nagar": {"lat": 13.0418, "lng": 80.2341, "area": "T Nagar"},
    "anna nagar": {"lat": 13.0850, "lng": 80.2101, "area": "Anna Nagar"},
    "royapettah": {"lat": 13.0537, "lng": 80.2641, "area": "Royapettah"},
    "teynampet": {"lat": 13.0418, "lng": 80.2504, "area": "Teynampet"},
    "west mambalam": {"lat": 13.0382, "lng": 80.2266, "area": "West Mambalam"},
    "mandaveli": {"lat": 13.0258, "lng": 80.2636, "area": "Mandaveli"},
    "ra puram": {"lat": 13.0273, "lng": 80.2569, "area": "RA Puram"},
    "gopalapuram": {"lat": 13.0504, "lng": 80.2564, "area": "Gopalapuram"},
    "abhiramapuram": {"lat": 13.0315, "lng": 80.2566, "area": "Abhiramapuram"},
    "triplicane": {"lat": 13.0588, "lng": 80.2756, "area": "Triplicane"},
    "chetpet": {"lat": 13.0714, "lng": 80.2417, "area": "Chetpet"},
    "kilpauk": {"lat": 13.0825, "lng": 80.2416, "area": "Kilpauk"},
    "indira nagar": {"lat": 13.0017, "lng": 80.2565, "area": "Adyar"},
    "luz": {"lat": 13.0385, "lng": 80.2610, "area": "Mylapore"},
    "eldams road": {"lat": 13.0391, "lng": 80.2505, "area": "Alwarpet"},
    "vadapalani": {"lat": 13.0500, "lng": 80.2121, "area": "Vadapalani"},
    "porur": {"lat": 13.0382, "lng": 80.1565, "area": "Porur"},
    "sholinganallur": {"lat": 12.9010, "lng": 80.2279, "area": "OMR"},
}

DEFAULT_CHENNAI = {"lat": 13.0400, "lng": 80.2500, "area": "Chennai"}


def resolve_venue_coordinates(venue: str, area: Optional[str] = None) -> Dict[str, Any]:
    """Resolves venue and area strings to lat/lng and a standardized area name.

    Returns {"lat", "lng", "area", "precision"} plus "venue" (the canonical
    venue string) when a known venue matched. precision is "venue", "area" or "city".
    """
    text = f"{venue or ''} {area or ''}".lower()
    given_area = area.strip() if area and area.strip() else None

    for key, v in KNOWN_VENUES.items():
        if key in text:
            return {"lat": v["lat"], "lng": v["lng"], "area": v["area"],
                    "venue": v["venue"], "precision": "venue"}

    for key, loc in CHENNAI_LOCALITIES.items():
        if key in text:
            return {"lat": loc["lat"], "lng": loc["lng"],
                    "area": given_area or loc["area"], "precision": "area"}

    return {"lat": DEFAULT_CHENNAI["lat"], "lng": DEFAULT_CHENNAI["lng"],
            "area": given_area or DEFAULT_CHENNAI["area"], "precision": "city"}
