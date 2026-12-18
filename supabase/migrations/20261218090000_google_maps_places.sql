-- Google Maps source (Phase 4): local businesses with no website on Google
-- Maps, as a worklist on the dashboard's Local businesses page (/places).
--
-- Google Maps Platform Terms forbid copying business names, addresses or other
-- places information out of Google ("No Scraping", "No Caching"); the place
-- ID may be kept indefinitely ("Store exempt identifiers such as the place ID
-- to fetch fresh details when a user interacts with a place", Places policy).
-- So places keeps only the place ID, our own search labels (country, city,
-- category: our values, not Google's) and the team's own status and notes.
-- The dashboard fetches each business's details from Google when it is shown
-- and never stores them.
--
-- The agent (agent/sources/google_maps.py) runs weekly: each (country, city,
-- category) pair in the config is searched once every rotation_weeks weeks.
-- The platform ships switched off: turn it on on the Sources page. On prod,
-- run select private.schedule_workflows(); after applying this migration.

create table public.places (
  place_id      text primary key check (length(place_id) between 1 and 300),
  country       text not null,
  city          text not null,
  category      text not null,
  first_seen_at timestamptz not null default now(),
  last_seen_at  timestamptz not null default now(),
  status        text not null default 'new'
    check (status in ('new', 'called', 'interested', 'not_interested', 'dismissed')),
  notes         text check (length(notes) <= 5000),
  updated_by    text,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now()
);

create index places_list_idx on public.places (status, first_seen_at desc);
create index places_where_idx on public.places (country, city, category);

create trigger set_updated_at before update on public.places
  for each row execute function public.set_updated_at();

-- Team members read the list and change only status, notes and updated_by;
-- the agent (service role) adds rows.
alter table public.places enable row level security;
create policy team_read on public.places
  for select to authenticated
  using ((select public.is_team_member()));
create policy team_update on public.places
  for update to authenticated
  using ((select public.is_team_member()))
  with check ((select public.is_team_member()));
revoke all on public.places from anon, authenticated;
grant select on public.places to authenticated;
grant update (status, notes, updated_by) on public.places to authenticated;
grant all on public.places to service_role;

update public.source_platforms set available = true where key = 'google_maps';

-- The default search config (editable): cities by country, categories, and
-- the rotation. Edits made in the dashboard are kept.
update public.source_configs
set config = $config$
{
  "countries": {
    "United States": [
      "New York",
      "Los Angeles",
      "Chicago",
      "Houston",
      "Phoenix",
      "Philadelphia",
      "San Antonio",
      "San Diego",
      "Dallas",
      "Jacksonville",
      "Fort Worth",
      "San Jose",
      "Austin",
      "Charlotte",
      "Columbus",
      "Indianapolis",
      "San Francisco",
      "Seattle",
      "Denver",
      "Oklahoma City",
      "Nashville",
      "Washington",
      "El Paso",
      "Las Vegas",
      "Boston",
      "Detroit",
      "Portland",
      "Louisville",
      "Memphis",
      "Baltimore",
      "Milwaukee",
      "Albuquerque",
      "Tucson",
      "Fresno",
      "Sacramento",
      "Mesa",
      "Atlanta",
      "Kansas City",
      "Colorado Springs",
      "Omaha",
      "Raleigh",
      "Miami",
      "Virginia Beach",
      "Long Beach",
      "Oakland",
      "Minneapolis",
      "Bakersfield",
      "Tulsa",
      "Tampa",
      "Arlington"
    ],
    "United Kingdom": [
      "London",
      "Birmingham",
      "Manchester",
      "Glasgow",
      "Leeds",
      "Liverpool",
      "Newcastle upon Tyne",
      "Sheffield",
      "Bristol",
      "Edinburgh",
      "Leicester",
      "Nottingham",
      "Cardiff",
      "Coventry",
      "Bradford",
      "Belfast",
      "Stoke-on-Trent",
      "Wolverhampton",
      "Southampton",
      "Plymouth",
      "Derby",
      "Reading",
      "Northampton",
      "Luton",
      "Portsmouth",
      "Preston",
      "Aberdeen",
      "Milton Keynes",
      "Sunderland",
      "Norwich",
      "Swansea",
      "Bournemouth",
      "Southend-on-Sea",
      "Swindon",
      "Dundee",
      "Huddersfield",
      "Oxford",
      "Middlesbrough",
      "Blackpool",
      "Bolton",
      "Ipswich",
      "Telford",
      "York",
      "Peterborough",
      "Cambridge",
      "Brighton",
      "Exeter",
      "Gloucester",
      "Hull",
      "Slough"
    ],
    "Canada": [
      "Toronto",
      "Montreal",
      "Calgary",
      "Ottawa",
      "Edmonton",
      "Winnipeg",
      "Mississauga",
      "Vancouver",
      "Brampton",
      "Hamilton",
      "Surrey",
      "Quebec City",
      "Halifax",
      "Laval",
      "London, Ontario",
      "Markham",
      "Vaughan",
      "Gatineau",
      "Saskatoon",
      "Kitchener",
      "Longueuil",
      "Burnaby",
      "Windsor",
      "Regina",
      "Oakville",
      "Richmond, BC",
      "Richmond Hill",
      "Burlington",
      "Oshawa",
      "Sherbrooke",
      "Greater Sudbury",
      "Abbotsford",
      "Lévis",
      "Coquitlam",
      "Barrie",
      "Saguenay",
      "Kelowna",
      "Guelph",
      "Trois-Rivières",
      "Whitby",
      "Cambridge, Ontario",
      "St. Catharines",
      "Milton",
      "Langley",
      "Kingston",
      "Ajax",
      "Waterloo",
      "Terrebonne",
      "Saanich",
      "St. John's"
    ],
    "Australia": [
      "Sydney",
      "Melbourne",
      "Brisbane",
      "Perth",
      "Adelaide",
      "Gold Coast",
      "Newcastle",
      "Canberra",
      "Sunshine Coast",
      "Central Coast",
      "Wollongong",
      "Geelong",
      "Hobart",
      "Townsville",
      "Cairns",
      "Toowoomba",
      "Darwin",
      "Ballarat",
      "Bendigo",
      "Albury",
      "Launceston",
      "Mackay",
      "Rockhampton",
      "Bunbury",
      "Coffs Harbour",
      "Bundaberg",
      "Melton",
      "Hervey Bay",
      "Wagga Wagga",
      "Shepparton",
      "Mildura",
      "Port Macquarie",
      "Gladstone",
      "Tamworth",
      "Traralgon",
      "Orange",
      "Dubbo",
      "Geraldton",
      "Bowral",
      "Nowra",
      "Bathurst",
      "Warrnambool",
      "Kalgoorlie",
      "Busselton",
      "Albany",
      "Devonport",
      "Lismore",
      "Warragul",
      "Mount Gambier",
      "Burnie"
    ],
    "United Arab Emirates": [
      "Dubai",
      "Abu Dhabi",
      "Sharjah",
      "Al Ain",
      "Ajman",
      "Ras Al Khaimah",
      "Fujairah",
      "Umm Al Quwain",
      "Khor Fakkan",
      "Kalba"
    ],
    "Saudi Arabia": [
      "Riyadh",
      "Jeddah",
      "Mecca",
      "Medina",
      "Dammam",
      "Khobar",
      "Dhahran",
      "Taif",
      "Tabuk",
      "Buraidah",
      "Khamis Mushait",
      "Abha",
      "Hail",
      "Hofuf",
      "Jubail",
      "Najran",
      "Yanbu",
      "Jazan",
      "Al Kharj",
      "Qatif",
      "Unaizah",
      "Arar",
      "Sakaka",
      "Al Bahah",
      "Hafar Al-Batin",
      "Al Qunfudhah",
      "Bisha",
      "Rabigh",
      "Dawadmi",
      "Al Majmaah"
    ],
    "Qatar": [
      "Doha",
      "Al Rayyan",
      "Al Wakrah",
      "Al Khor",
      "Umm Salal",
      "Lusail"
    ]
  },
  "categories": [
    "dentist",
    "law firm",
    "real estate agency",
    "restaurant",
    "gym",
    "beauty salon",
    "plumber",
    "auto repair shop",
    "accountant",
    "cleaning service"
  ],
  "rotation_weeks": 4,
  "max_searches_per_run": 700,
  "request_delay_seconds": 0.2
}
$config$::jsonb,
    enabled = true
where source = 'google_maps' and name = 'default' and not config ? 'countries';

insert into private.workflow_schedules (workflow, cron, note) values
  ('google-maps.yml', '15 5 * * 2', 'Tuesday 10:15 Asia/Karachi')
on conflict (workflow) do nothing;
