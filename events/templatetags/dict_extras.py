from django import template
register = template.Library()

@register.filter
def get_item(dictionary, key):
    if dictionary is None or key is None:
        return None
    return dictionary.get(key)

@register.filter
def state_abbr(state_name):
    abbrs = {
        "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA",
        "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE", "Florida": "FL", "Georgia": "GA",
        "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL", "Indiana": "IN", "Iowa": "IA",
        "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD",
        "Massachusetts": "MA", "Michigan": "MI", "Minnesota": "MN", "Mississippi": "MS", "Missouri": "MO",
        "Montana": "MT", "Nebraska": "NE", "Nevada": "NV", "New Hampshire": "NH", "New Jersey": "NJ",
        "New Mexico": "NM", "New York": "NY", "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH",
        "Oklahoma": "OK", "Oregon": "OR", "Pennsylvania": "PA", "Rhode Island": "RI", "South Carolina": "SC",
        "South Dakota": "SD", "Tennessee": "TN", "Texas": "TX", "Utah": "UT", "Vermont": "VT",
        "Virginia": "VA", "Washington": "WA", "West Virginia": "WV", "Wisconsin": "WI", "Wyoming": "WY"
    }
    return abbrs.get(state_name, state_name)

@register.filter
def event_place(event):
    """City, state or province, and country for cards and lists."""
    if not event:
        return ''
    parts = []
    city = getattr(event, 'city', None)
    state = getattr(event, 'state', None)
    country = getattr(event, 'country', None)
    if city:
        parts.append(city)
    if state:
        parts.append(state_abbr(state))
    if country:
        parts.append(country)
    label = ', '.join(parts)
    if getattr(event, 'is_virtual', False):
        meeting = (getattr(event, 'meeting_place', None) or '').strip() or 'Virtual'
        return f'{label} · {meeting}' if label else meeting
    return label

@register.filter
def event_date_label(event):
    """Human-readable start/end date for an event."""
    start = event.date
    end = event.effective_end_date
    if end > start:
        if start.year == end.year and start.month == end.month:
            return f"{start.strftime('%b %d')}–{end.strftime('%d, %Y')}"
        if start.year == end.year:
            return f"{start.strftime('%b %d')} – {end.strftime('%b %d, %Y')}"
        return f"{start.strftime('%b %d, %Y')} – {end.strftime('%b %d, %Y')}"
    return start.strftime('%b %d, %Y')

@register.filter
def event_timezone_abbr(event):
    if hasattr(event, 'get_timezone_abbreviation'):
        return event.get_timezone_abbreviation()
    return ''

@register.filter
def event_timezone_name(event):
    if hasattr(event, 'get_timezone_display_name'):
        return event.get_timezone_display_name()
    return ''