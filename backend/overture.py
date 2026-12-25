"""
backend/overture.py - Find a venue in the local Chennai extract of Overture Maps.

Names are matched word by word so spelling slips are forgiven, but an extra or
missing word that changes the meaning is not ("Hard Rock Cafe" is not "Hard
Rock Fitness"). A match is only used when it points at one spot.

Data: Overture Maps Foundation, https://overturemaps.org
"""
from __future__ import annotations

import csv
import gzip
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from rapidfuzz import fuzz, process

from backend.geocoder import ALIASES, NEIGHBOURHOODS, normalize

PLACES_FILE = Path(__file__).resolve().parent / "data" / "overture_chennai.csv.gz"
MIN_CONFIDENCE = 0.6  # Overture's own score that the place exists
SPELLING_SCORE = 85  # how alike two words must be to count as the same
# Words that don't change which place is meant.
FILLER = {"the", "hall", "auditorium", "chennai", "madras", "india", "tamil", "nadu", "of", "and", "pvt", "ltd"}
_AREA_WORDS = {w for name in [*NEIGHBOURHOODS, *ALIASES] for w in normalize(name).split()}


def _tokens(name: str) -> Set[str]:
    return set(re.findall(r"\w+", normalize(name))) - FILLER


@lru_cache(maxsize=1)
def _index() -> Tuple[List[Tuple[Set[str], str, float, float]], Dict[str, List[int]]]:
    places, by_word = [], defaultdict(list)
    try:
        with gzip.open(PLACES_FILE, "rt", encoding="utf-8", newline="") as handle:
            for name, lat, lng in csv.reader(handle):
                words = _tokens(name)
                for word in words:
                    by_word[word].append(len(places))
                places.append((words, name, float(lat), float(lng)))
    except FileNotFoundError:
        print("[overture] No places file; run tools/fetch_overture.py")
    return places, dict(by_word)


def _spellings(word: str, vocabulary) -> Set[str]:
    if len(word) <= 3 or word.isdigit():  # too short to guess at
        return {word} if word in vocabulary else set()
    found = process.extract(word, vocabulary, scorer=fuzz.ratio, score_cutoff=SPELLING_SCORE, limit=20)
    return {match for match, _, _ in found}


def find_places(name: str) -> List[Tuple[str, float, float]]:
    """(name, lat, lng) of every place that is called `name`, give or take spelling."""
    wanted = _tokens(name)
    places, by_word = _index()
    if not wanted or not places:
        return []
    alike = {word: _spellings(word, by_word.keys()) for word in wanted}
    # Start from the rarest word so there's little to check.
    rarest = min(wanted, key=lambda w: sum(len(by_word[s]) for s in alike[w]))
    matches = []
    for i in {i for spelling in alike[rarest] for i in by_word[spelling]}:
        words, found, lat, lng = places[i]
        if not all(alike[w] & words for w in wanted):
            continue
        extra = words - set().union(*alike.values()) - _AREA_WORDS
        if not extra:
            matches.append((found, lat, lng))
    return matches
