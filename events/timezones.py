"""Event-local timezone resolution from city, state or province, and country."""

from datetime import datetime, time

import pytz
from django.conf import settings

DEFAULT_EVENT_TIMEZONE = getattr(settings, 'TIME_ZONE', 'America/New_York')

# Primary IANA timezone per US state (used when city is unavailable).
US_STATE_TIMEZONES = {
    'Alabama': 'America/Chicago',
    'Alaska': 'America/Anchorage',
    'Arizona': 'America/Phoenix',
    'Arkansas': 'America/Chicago',
    'California': 'America/Los_Angeles',
    'Colorado': 'America/Denver',
    'Connecticut': 'America/New_York',
    'Delaware': 'America/New_York',
    'Florida': 'America/New_York',
    'Georgia': 'America/New_York',
    'Hawaii': 'Pacific/Honolulu',
    'Idaho': 'America/Boise',
    'Illinois': 'America/Chicago',
    'Indiana': 'America/Indiana/Indianapolis',
    'Iowa': 'America/Chicago',
    'Kansas': 'America/Chicago',
    'Kentucky': 'America/New_York',
    'Louisiana': 'America/Chicago',
    'Maine': 'America/New_York',
    'Maryland': 'America/New_York',
    'Massachusetts': 'America/New_York',
    'Michigan': 'America/Detroit',
    'Minnesota': 'America/Chicago',
    'Mississippi': 'America/Chicago',
    'Missouri': 'America/Chicago',
    'Montana': 'America/Denver',
    'Nebraska': 'America/Chicago',
    'Nevada': 'America/Los_Angeles',
    'New Hampshire': 'America/New_York',
    'New Jersey': 'America/New_York',
    'New Mexico': 'America/Denver',
    'New York': 'America/New_York',
    'North Carolina': 'America/New_York',
    'North Dakota': 'America/Chicago',
    'Ohio': 'America/New_York',
    'Oklahoma': 'America/Chicago',
    'Oregon': 'America/Los_Angeles',
    'Pennsylvania': 'America/New_York',
    'Rhode Island': 'America/New_York',
    'South Carolina': 'America/New_York',
    'South Dakota': 'America/Chicago',
    'Tennessee': 'America/Chicago',
    'Texas': 'America/Chicago',
    'Utah': 'America/Denver',
    'Vermont': 'America/New_York',
    'Virginia': 'America/New_York',
    'Washington': 'America/Los_Angeles',
    'West Virginia': 'America/New_York',
    'Wisconsin': 'America/Chicago',
    'Wyoming': 'America/Denver',
}

# Optional city overrides for well-known multi-timezone edge cases.
US_CITY_TIMEZONES = {
    ('Indiana', 'Gary'): 'America/Chicago',
    ('Indiana', 'Evansville'): 'America/Chicago',
    ('Kentucky', 'Bowling Green'): 'America/Chicago',
    ('Kentucky', 'Paducah'): 'America/Chicago',
    ('Texas', 'El Paso'): 'America/Denver',
    ('Florida', 'Pensacola'): 'America/Chicago',
    ('Idaho', 'Boise'): 'America/Boise',
}


US_STATE_ABBRS = {
    'AL': 'Alabama', 'AK': 'Alaska', 'AZ': 'Arizona', 'AR': 'Arkansas', 'CA': 'California',
    'CO': 'Colorado', 'CT': 'Connecticut', 'DE': 'Delaware', 'FL': 'Florida', 'GA': 'Georgia',
    'HI': 'Hawaii', 'ID': 'Idaho', 'IL': 'Illinois', 'IN': 'Indiana', 'IA': 'Iowa', 'KS': 'Kansas',
    'KY': 'Kentucky', 'LA': 'Louisiana', 'ME': 'Maine', 'MD': 'Maryland', 'MA': 'Massachusetts',
    'MI': 'Michigan', 'MN': 'Minnesota', 'MS': 'Mississippi', 'MO': 'Missouri', 'MT': 'Montana',
    'NE': 'Nebraska', 'NV': 'Nevada', 'NH': 'New Hampshire', 'NJ': 'New Jersey', 'NM': 'New Mexico',
    'NY': 'New York', 'NC': 'North Carolina', 'ND': 'North Dakota', 'OH': 'Ohio', 'OK': 'Oklahoma',
    'OR': 'Oregon', 'PA': 'Pennsylvania', 'RI': 'Rhode Island', 'SC': 'South Carolina',
    'SD': 'South Dakota', 'TN': 'Tennessee', 'TX': 'Texas', 'UT': 'Utah', 'VT': 'Vermont',
    'VA': 'Virginia', 'WA': 'Washington', 'WV': 'West Virginia', 'WI': 'Wisconsin', 'WY': 'Wyoming',
}

CA_PROVINCE_TIMEZONES = {
    'Ontario': 'America/Toronto',
    'Quebec': 'America/Toronto',
    'Québec': 'America/Toronto',
    'British Columbia': 'America/Vancouver',
    'Alberta': 'America/Edmonton',
    'Manitoba': 'America/Winnipeg',
    'Saskatchewan': 'America/Regina',
    'Nova Scotia': 'America/Halifax',
    'New Brunswick': 'America/Moncton',
    'Newfoundland and Labrador': 'America/St_Johns',
    'Prince Edward Island': 'America/Halifax',
    'Northwest Territories': 'America/Yellowknife',
    'Yukon': 'America/Whitehorse',
    'Nunavut': 'America/Iqaluit',
}

# Primary zone when a country is one zone, or the most common zone otherwise.
COUNTRY_TIMEZONES = {
    'canada': 'America/Toronto',
    'mexico': 'America/Mexico_City',
    'united kingdom': 'Europe/London',
    'uk': 'Europe/London',
    'ireland': 'Europe/Dublin',
    'france': 'Europe/Paris',
    'germany': 'Europe/Berlin',
    'spain': 'Europe/Madrid',
    'italy': 'Europe/Rome',
    'netherlands': 'Europe/Amsterdam',
    'belgium': 'Europe/Brussels',
    'switzerland': 'Europe/Zurich',
    'austria': 'Europe/Vienna',
    'sweden': 'Europe/Stockholm',
    'norway': 'Europe/Oslo',
    'denmark': 'Europe/Copenhagen',
    'finland': 'Europe/Helsinki',
    'poland': 'Europe/Warsaw',
    'portugal': 'Europe/Lisbon',
    'greece': 'Europe/Athens',
    'japan': 'Asia/Tokyo',
    'south korea': 'Asia/Seoul',
    'korea': 'Asia/Seoul',
    'china': 'Asia/Shanghai',
    'india': 'Asia/Kolkata',
    'australia': 'Australia/Sydney',
    'new zealand': 'Pacific/Auckland',
    'brazil': 'America/Sao_Paulo',
    'argentina': 'America/Argentina/Buenos_Aires',
    'chile': 'America/Santiago',
    'colombia': 'America/Bogota',
    'south africa': 'Africa/Johannesburg',
    'philippines': 'Asia/Manila',
    'singapore': 'Asia/Singapore',
    'thailand': 'Asia/Bangkok',
    'united arab emirates': 'Asia/Dubai',
}

US_COUNTRY_NAMES = {
    '', 'us', 'usa', 'u.s.', 'u.s.a.', 'united states', 'united states of america',
}
CA_COUNTRY_NAMES = {'canada', 'ca'}

# Shown only for virtual events. In-person events keep the location-derived zone.
VIRTUAL_TIMEZONE_CHOICES = (
    ('United States', (
        ('America/New_York', 'Eastern Time'),
        ('America/Chicago', 'Central Time'),
        ('America/Denver', 'Mountain Time'),
        ('America/Phoenix', 'Arizona Time'),
        ('America/Los_Angeles', 'Pacific Time'),
        ('America/Anchorage', 'Alaska Time'),
        ('Pacific/Honolulu', 'Hawaii Time'),
    )),
    ('Canada', (
        ('America/St_Johns', 'Newfoundland Time'),
        ('America/Halifax', 'Atlantic Time'),
        ('America/Toronto', 'Eastern Time'),
        ('America/Winnipeg', 'Central Time'),
        ('America/Regina', 'Saskatchewan Time'),
        ('America/Edmonton', 'Mountain Time'),
        ('America/Vancouver', 'Pacific Time'),
    )),
    ('Other', (
        ('Europe/London', 'United Kingdom'),
        ('Europe/Dublin', 'Ireland'),
        ('Europe/Paris', 'France'),
        ('Europe/Berlin', 'Germany'),
        ('Europe/Madrid', 'Spain'),
        ('Europe/Rome', 'Italy'),
        ('Europe/Amsterdam', 'Netherlands'),
        ('America/Mexico_City', 'Mexico'),
        ('America/Sao_Paulo', 'Brazil'),
        ('America/Argentina/Buenos_Aires', 'Argentina'),
        ('Asia/Tokyo', 'Japan'),
        ('Asia/Seoul', 'South Korea'),
        ('Asia/Shanghai', 'China'),
        ('Asia/Kolkata', 'India'),
        ('Asia/Manila', 'Philippines'),
        ('Asia/Singapore', 'Singapore'),
        ('Australia/Sydney', 'Australia — Sydney'),
        ('Pacific/Auckland', 'New Zealand'),
        ('Africa/Johannesburg', 'South Africa'),
        ('UTC', 'UTC'),
    )),
)


def _timezone_choice_maps(choices):
    ids = set()
    labels = {}
    for item in choices:
        options = item[1]
        if options and isinstance(options[0], (list, tuple)):
            pairs = options
        else:
            pairs = (item,)
        for value, label in pairs:
            ids.add(value)
            labels[value] = label
    return ids, labels


VIRTUAL_TIMEZONE_IDS, VIRTUAL_TIMEZONE_LABELS = _timezone_choice_maps(VIRTUAL_TIMEZONE_CHOICES)


def _canonical_state(state):
    state = (state or '').strip()
    if len(state) == 2:
        return US_STATE_ABBRS.get(state.upper(), state)
    return state


def timezone_name_for_location(state=None, city=None, country=None):
    state = _canonical_state(state)
    city = (city or '').strip()
    country_key = (country or '').strip().lower()

    if country_key in CA_COUNTRY_NAMES:
        return CA_PROVINCE_TIMEZONES.get(state, COUNTRY_TIMEZONES['canada'])

    if country_key in US_COUNTRY_NAMES or (not country_key and state in US_STATE_TIMEZONES):
        if state and city:
            override = US_CITY_TIMEZONES.get((state, city))
            if override:
                return override
        if state in US_STATE_TIMEZONES:
            return US_STATE_TIMEZONES[state]
        return DEFAULT_EVENT_TIMEZONE

    if country_key in COUNTRY_TIMEZONES:
        return COUNTRY_TIMEZONES[country_key]
    return 'UTC'


def get_zone(tz_name):
    return pytz.timezone(tz_name or DEFAULT_EVENT_TIMEZONE)


def localize_in_zone(naive_dt, tz_name):
    tz = get_zone(tz_name)
    try:
        return tz.localize(naive_dt)
    except pytz.exceptions.AmbiguousTimeError:
        return tz.localize(naive_dt, is_dst=False)
    except pytz.exceptions.NonExistentTimeError:
        return tz.localize(naive_dt, is_dst=True)


def effective_end_date_for(event):
    end_date = getattr(event, 'end_date', None)
    return end_date or event.date


def compute_event_schedule(event):
    """Return (starts_at, ends_at, timezone_name) in UTC-aware datetimes."""
    if getattr(event, 'is_virtual', False):
        chosen = (getattr(event, 'timezone', None) or '').strip()
        tz_name = chosen if chosen in VIRTUAL_TIMEZONE_IDS else DEFAULT_EVENT_TIMEZONE
    else:
        tz_name = timezone_name_for_location(
            getattr(event, 'state', None),
            getattr(event, 'city', None),
            getattr(event, 'country', None),
        )
    start_local = datetime.combine(event.date, event.start_time or time(0, 0))
    end_local = datetime.combine(
        effective_end_date_for(event),
        event.end_time or time(0, 0),
    )
    return (
        localize_in_zone(start_local, tz_name),
        localize_in_zone(end_local, tz_name),
        tz_name,
    )


def timezone_abbreviation(tz_name, at=None):
    """Short label such as EST or PDT for display."""
    from django.utils import timezone as django_tz

    tz = get_zone(tz_name)
    moment = at or django_tz.now()
    if moment.tzinfo is None:
        moment = django_tz.make_aware(moment, django_tz.utc)
    return moment.astimezone(tz).tzname() or tz_name


def timezone_display_name(tz_name):
    """Human-readable timezone name derived from IANA id."""
    label = VIRTUAL_TIMEZONE_LABELS.get(tz_name)
    if label:
        return label
    mapping = {
        'America/New_York': 'Eastern Time',
        'America/Chicago': 'Central Time',
        'America/Denver': 'Mountain Time',
        'America/Los_Angeles': 'Pacific Time',
        'America/Phoenix': 'Arizona Time',
        'America/Anchorage': 'Alaska Time',
        'Pacific/Honolulu': 'Hawaii Time',
        'America/Indiana/Indianapolis': 'Indiana Time',
        'America/Detroit': 'Eastern Time',
        'America/Boise': 'Mountain Time',
    }
    return mapping.get(tz_name, tz_name.replace('_', ' ').split('/')[-1])
