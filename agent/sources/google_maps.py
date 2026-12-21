"""Google Maps: local businesses with no website listed on Google Maps.

Google Maps Platform Terms forbid copying business names, addresses or other
places information out of Google ("No Scraping", "No Caching"); the place ID
is the one value that may be kept indefinitely. So this source stores only
place IDs, with our own search labels (country, city, category: our values,
not Google's). The dashboard's Local businesses page (/places) fetches each
business's details live from Google when it is shown and never saves them.
Nothing from Google's responses is logged.

Platform google_maps. Each (weekly) run continues through the (country, city,
category) pairs where the last run stopped (a cursor in source_configs.state,
wrapping to the start; an edited list starts over) and, per pair:
  POST places:searchText {"textQuery": "<category> in <city>, <country>"}
  field mask places.id, places.websiteUri, places.businessStatus
keeping OPERATIONAL places without a websiteUri. New place IDs are added to
the places table; known ones get last_seen_at. These businesses are a
worklist, not leads: no AI scoring, no contact search.

Google's free quota: Text Search (Enterprise SKU) is free for 1,000 requests a
calendar month (Pacific time). Every search first reserves one from the
month's budget (public.use_google_quota, 900 by default); when it is used up
the run stops until next month. At most `max_searches_per_run` (200) a run,
so 4-5 weekly runs fit the month. Dry runs do at most 10 and record none.
"""

import hashlib
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, ClassVar

import httpx

from agent.core.http import http_client, request_with_retry
from agent.core.models import LeadCandidate
from agent.sources.base import Source

PLATFORM = "google_maps"
SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"
FIELD_MASK = "places.id,places.websiteUri,places.businessStatus"
PAGE_SIZE = 20

CATEGORIES = [
    "dentist", "law firm", "real estate agency", "restaurant", "gym",
    "beauty salon", "plumber", "auto repair shop", "accountant", "cleaning service",
]  # fmt: skip

# The largest cities by population, up to 50 per country.
COUNTRIES: dict[str, list[str]] = {
    "United States": [
        "New York", "Los Angeles", "Chicago", "Houston", "Phoenix", "Philadelphia",
        "San Antonio", "San Diego", "Dallas", "Jacksonville", "Fort Worth", "San Jose",
        "Austin", "Charlotte", "Columbus", "Indianapolis", "San Francisco", "Seattle",
        "Denver", "Oklahoma City", "Nashville", "Washington", "El Paso", "Las Vegas",
        "Boston", "Detroit", "Portland", "Louisville", "Memphis", "Baltimore", "Milwaukee",
        "Albuquerque", "Tucson", "Fresno", "Sacramento", "Mesa", "Atlanta", "Kansas City",
        "Colorado Springs", "Omaha", "Raleigh", "Miami", "Virginia Beach", "Long Beach",
        "Oakland", "Minneapolis", "Bakersfield", "Tulsa", "Tampa", "Arlington",
    ],
    "United Kingdom": [
        "London", "Birmingham", "Manchester", "Glasgow", "Leeds", "Liverpool",
        "Newcastle upon Tyne", "Sheffield", "Bristol", "Edinburgh", "Leicester",
        "Nottingham", "Cardiff", "Coventry", "Bradford", "Belfast", "Stoke-on-Trent",
        "Wolverhampton", "Southampton", "Plymouth", "Derby", "Reading", "Northampton",
        "Luton", "Portsmouth", "Preston", "Aberdeen", "Milton Keynes", "Sunderland",
        "Norwich", "Swansea", "Bournemouth", "Southend-on-Sea", "Swindon", "Dundee",
        "Huddersfield", "Oxford", "Middlesbrough", "Blackpool", "Bolton", "Ipswich",
        "Telford", "York", "Peterborough", "Cambridge", "Brighton", "Exeter", "Gloucester",
        "Hull", "Slough",
    ],
    "Canada": [
        "Toronto", "Montreal", "Calgary", "Ottawa", "Edmonton", "Winnipeg", "Mississauga",
        "Vancouver", "Brampton", "Hamilton", "Surrey", "Quebec City", "Halifax", "Laval",
        "London, Ontario", "Markham", "Vaughan", "Gatineau", "Saskatoon", "Kitchener",
        "Longueuil", "Burnaby", "Windsor", "Regina", "Oakville", "Richmond, BC",
        "Richmond Hill", "Burlington", "Oshawa", "Sherbrooke", "Greater Sudbury",
        "Abbotsford", "Lévis", "Coquitlam", "Barrie", "Saguenay", "Kelowna", "Guelph",
        "Trois-Rivières", "Whitby", "Cambridge, Ontario", "St. Catharines", "Milton",
        "Langley", "Kingston", "Ajax", "Waterloo", "Terrebonne", "Saanich", "St. John's",
    ],
    "Australia": [
        "Sydney", "Melbourne", "Brisbane", "Perth", "Adelaide", "Gold Coast", "Newcastle",
        "Canberra", "Sunshine Coast", "Central Coast", "Wollongong", "Geelong", "Hobart",
        "Townsville", "Cairns", "Toowoomba", "Darwin", "Ballarat", "Bendigo", "Albury",
        "Launceston", "Mackay", "Rockhampton", "Bunbury", "Coffs Harbour", "Bundaberg",
        "Melton", "Hervey Bay", "Wagga Wagga", "Shepparton", "Mildura", "Port Macquarie",
        "Gladstone", "Tamworth", "Traralgon", "Orange", "Dubbo", "Geraldton", "Bowral",
        "Nowra", "Bathurst", "Warrnambool", "Kalgoorlie", "Busselton", "Albany",
        "Devonport", "Lismore", "Warragul", "Mount Gambier", "Burnie",
    ],
    "United Arab Emirates": [
        "Dubai", "Abu Dhabi", "Sharjah", "Al Ain", "Ajman", "Ras Al Khaimah", "Fujairah",
        "Umm Al Quwain", "Khor Fakkan", "Kalba",
    ],
    "Saudi Arabia": [
        "Riyadh", "Jeddah", "Mecca", "Medina", "Dammam", "Khobar", "Dhahran", "Taif",
        "Tabuk", "Buraidah", "Khamis Mushait", "Abha", "Hail", "Hofuf", "Jubail", "Najran",
        "Yanbu", "Jazan", "Al Kharj", "Qatif", "Unaizah", "Arar", "Sakaka", "Al Bahah",
        "Hafar Al-Batin", "Al Qunfudhah", "Bisha", "Rabigh", "Dawadmi", "Al Majmaah",
    ],
    "Qatar": ["Doha", "Al Rayyan", "Al Wakrah", "Al Khor", "Umm Salal", "Lusail"],
}  # fmt: skip

DEFAULT_CONFIG: dict[str, Any] = {
    "countries": COUNTRIES,
    "categories": CATEGORIES,
    "max_searches_per_run": 200,
    "request_delay_seconds": 0.2,
}
# source_configs.state key of the pair cursor: {"next": <index>, "list": <hash>}.
STATE_PAIRS = "pairs"
# google_usage SKU the searches count against.
QUOTA_SKU = "text_search"


@dataclass(frozen=True)
class SearchPair:
    country: str
    city: str
    category: str

    @property
    def query(self) -> str:
        return f"{self.category} in {self.city}, {self.country}"


@dataclass(frozen=True)
class FoundPlace:
    """What is stored: Google's place ID and our own search labels."""

    place_id: str
    country: str
    city: str
    category: str


def all_pairs(config: dict[str, Any]) -> list[SearchPair]:
    countries = config.get("countries") or {}
    categories = config.get("categories") or []
    return [
        SearchPair(country, city, category)
        for country in sorted(countries)
        for city in countries[country]
        for category in categories
    ]


def pairs_hash(pairs: list[SearchPair]) -> str:
    """Changes when the countries, cities or categories are edited, which
    restarts the cursor."""
    text = "\n".join(p.query for p in pairs)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def parse_search(data: Any) -> list[str]:
    """Place IDs of operating businesses with no website."""
    places = data.get("places") if isinstance(data, dict) else None
    ids: list[str] = []
    for place in places or []:
        if not isinstance(place, dict):
            continue
        place_id = place.get("id")
        if not isinstance(place_id, str) or not place_id.strip():
            continue
        if place.get("businessStatus", "OPERATIONAL") != "OPERATIONAL":
            continue
        if place.get("websiteUri"):
            continue
        ids.append(place_id.strip())
    return ids


class PlacesStopped(Exception):
    """Key rejected, API not enabled, billing or quota: every later search fails too."""


class PlacesError(Exception):
    """One search failed."""


def _google_error(response: httpx.Response) -> tuple[str, str]:
    """(status, message) from Google's error body; never echoes the request."""
    try:
        error = response.json().get("error") or {}
    except ValueError:
        error = {}
    details = error.get("details") or []
    reason = next((d.get("reason") for d in details if isinstance(d, dict) and d.get("reason")), "")
    return str(error.get("status") or reason or ""), str(error.get("message") or "")


class PlacesClient:
    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        self._client = http_client(transport)
        self._client.headers["X-Goog-Api-Key"] = api_key
        self._client.headers["X-Goog-FieldMask"] = FIELD_MASK

    def search_text(self, query: str) -> Any:
        try:
            response = request_with_retry(
                self._client,
                "POST",
                SEARCH_URL,
                json={"textQuery": query, "pageSize": PAGE_SIZE},
                label="Places Text Search",
            )
        except httpx.HTTPStatusError as exc:
            status, message = _google_error(exc.response)
            code = exc.response.status_code
            text = f"Google Places returned HTTP {code}" + (f" {status}" if status else "")
            text += f": {message}" if message else ""
            invalid_key = code == 400 and "API_KEY" in (status + message).upper().replace(" ", "_")
            if code in (401, 403, 429) or invalid_key:
                raise PlacesStopped(text) from None
            raise PlacesError(text) from None
        except httpx.HTTPError as exc:
            raise PlacesError(f"Google Places request failed: {type(exc).__name__}") from None
        try:
            return response.json()
        except ValueError:
            raise PlacesError("Google Places returned invalid JSON") from None

    def close(self) -> None:
        self._client.close()


# Saves found places; returns (new, already known).
SavePlaces = Callable[[list[FoundPlace]], tuple[int, int]]
# Reserves n calls from this month's Google budget; returns how many were granted.
Reserve = Callable[[int], int]


class GoogleMapsSource(Source):
    """Not a lead source: it fills the places worklist (agent/main.py calls
    collect_places instead of collect)."""

    name = "google_maps"
    platforms = (PLATFORM,)
    required_settings = ("google_places_api_key",)
    default_config: ClassVar[dict[str, Any]] = DEFAULT_CONFIG

    def collect(self, config: dict[str, Any]) -> Iterable[LeadCandidate]:
        return []

    def collect_places(
        self,
        config: dict[str, Any],
        save: SavePlaces,
        *,
        reserve: Reserve,
        sleep: Callable[[float], None] = time.sleep,
    ) -> tuple[int, int, int]:
        """Search the next pairs, as many as max_searches_per_run and this
        month's Google budget allow. Returns (searches, new places, known places)."""
        config = {**DEFAULT_CONFIG, **config}
        pairs = all_pairs(config)
        if not pairs:
            self.report_error("google_maps config has no cities or categories", platform=PLATFORM)
            return 0, 0, 0
        cap = max(0, int(config["max_searches_per_run"]))
        start = self._start_index(pairs)
        delay = float(config["request_delay_seconds"])
        key = self.settings.google_places_api_key
        assert key is not None  # required_settings
        client = PlacesClient(key.get_secret_value(), self.transport)
        searches = new = known = done = 0
        quota_out = False
        try:
            for step in range(min(cap, len(pairs))):
                pair = pairs[(start + step) % len(pairs)]
                if reserve(1) < 1:
                    quota_out = True
                    break
                if step:
                    sleep(delay)
                try:
                    data = client.search_text(pair.query)
                except PlacesStopped as exc:
                    self.report_error(
                        f"Google Places stopped for this run: {exc}", platform=PLATFORM
                    )
                    break  # the cursor stays on this pair
                except PlacesError as exc:
                    self.report_error(str(exc), query=pair.query, platform=PLATFORM)
                    done += 1  # searched again on the next pass
                    continue
                done += 1
                searches += 1
                self.fetched(PLATFORM)
                found = [
                    FoundPlace(pid, pair.country, pair.city, pair.category)
                    for pid in dict.fromkeys(parse_search(data))
                ]
                if found:
                    added, seen = save(found)
                    new += added
                    known += seen
        finally:
            client.close()
        next_index = (start + done) % len(pairs)
        # Saved by the runner after a real run, if it changed.
        self.state = {**self.state, STATE_PAIRS: {"next": next_index, "list": pairs_hash(pairs)}}
        if quota_out:
            self.log.info(
                "Google Maps: this month's free Google quota is used up after %d searches; "
                "the next ones run next month",
                searches,
            )
        self.log.info(
            "Google Maps: %d searches (pairs %d-%d of %d), %d new businesses without a "
            "website, %d known; next run starts at pair %d",
            searches, start + 1, start + done, len(pairs), new, known, next_index + 1,
        )  # fmt: skip
        return searches, new, known

    def _start_index(self, pairs: list[SearchPair]) -> int:
        saved = self.state.get(STATE_PAIRS)
        if not isinstance(saved, dict) or saved.get("list") != pairs_hash(pairs):
            return 0
        index = saved.get("next")
        return index if isinstance(index, int) and 0 <= index < len(pairs) else 0
