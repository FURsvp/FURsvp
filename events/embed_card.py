"""Discord and social preview cards, painted per event and group."""

import base64
import hashlib
import re
from html import unescape
from io import BytesIO
from pathlib import Path

from django.conf import settings
from django.utils.html import strip_tags
from PIL import Image, ImageDraw, ImageFont

from events.templatetags.dict_extras import state_abbr

WIDTH = 1200
HEIGHT = 630
_FONT_DIR = Path(settings.BASE_DIR) / 'static' / 'fonts'
_fonts = {}
_MAX_LOGO_BYTES = 2_000_000


def plain_text(html, limit=300):
    text = unescape(strip_tags(html or ''))
    text = text.replace('\xa0', ' ')
    text = re.sub(r'\s+', ' ', text).strip()
    if len(text) <= limit:
        return text
    clipped = text[:limit].rsplit(' ', 1)[0].rstrip('.,;:')
    return f'{clipped}…'


def format_clock(value):
    if not value:
        return ''
    return value.strftime('%I:%M %p').lstrip('0')


def format_date_long(event):
    start = event.date
    end = event.effective_end_date
    if end == start:
        return f'{start.strftime("%B")} {start.day}, {start.year}'
    if start.year == end.year and start.month == end.month:
        return f'{start.strftime("%B")} {start.day}–{end.day}, {start.year}'
    if start.year == end.year:
        return f'{start.strftime("%B")} {start.day} – {end.strftime("%B")} {end.day}, {start.year}'
    return (
        f'{start.strftime("%B")} {start.day}, {start.year} – '
        f'{end.strftime("%B")} {end.day}, {end.year}'
    )


def card_place(event):
    """City and region for a preview. Street addresses stay off the card."""
    city = (getattr(event, 'city', None) or '').strip()
    state = (getattr(event, 'state', None) or '').strip()
    country = (getattr(event, 'country', None) or '').strip()
    parts = []
    if city:
        parts.append(city)
    if state:
        parts.append(state_abbr(state))
    elif country and country.lower() not in {'united states', 'united states of america', 'usa', 'us'}:
        parts.append(country)
    label = ', '.join(parts)
    if getattr(event, 'is_virtual', False):
        meeting = (getattr(event, 'meeting_place', None) or '').strip() or 'Virtual'
        return f'{label} · {meeting}' if label else meeting
    return label


def event_clock_line(event):
    start = format_clock(event.start_time)
    end = format_clock(event.end_time)
    when = start
    if end and end != start:
        when = f'{start} – {end}'
    try:
        abbr = event.get_timezone_abbreviation() or ''
    except Exception:
        abbr = ''
    if abbr and when:
        when = f'{when} {abbr}'
    return when


def event_schedule_line(event):
    parts = [format_date_long(event), event_clock_line(event), card_place(event)]
    return ' · '.join(part for part in parts if part)


def event_embed_description(event):
    summary = plain_text(event.description)
    if event.age_restriction == 'mature':
        prefix = '21+. '
    elif event.age_restriction == 'adult':
        prefix = '18+. '
    else:
        prefix = ''
    if event.status == 'cancelled':
        prefix = 'Cancelled. ' + prefix
    if summary:
        room = 300 - len(prefix)
        if room < 40:
            return prefix.strip()
        return prefix + plain_text(event.description, room)
    schedule = event_schedule_line(event)
    group_name = getattr(getattr(event, 'group', None), 'name', '') or ''
    fallback = ' · '.join(part for part in (schedule, group_name) if part)
    return (prefix + fallback)[:300]


def group_embed_description(group, upcoming_count=0):
    summary = plain_text(group.description, 240)
    if upcoming_count == 1:
        count_line = '1 upcoming event'
    else:
        count_line = f'{upcoming_count} upcoming events'
    if summary:
        return f'{summary} · {count_line}'
    return f'{group.name} on FURsvp. {count_line}.'


def _token(*parts):
    digest = hashlib.sha256()
    for part in parts:
        digest.update(str(part or '').encode())
        digest.update(b'\0')
    return digest.hexdigest()[:16]


def event_embed_token(event):
    group = event.group
    return _token(
        event.title,
        event.description,
        event.date,
        event.end_date,
        event.start_time,
        event.end_time,
        event.city,
        event.state,
        event.country,
        event.is_virtual,
        event.meeting_place,
        event.status,
        event.age_restriction,
        event.timezone,
        group.name,
        group.logo_base64,
    )


def group_embed_token(group, upcoming_count=0):
    return _token(group.name, group.description, upcoming_count, group.logo_base64)


def _font(filename, size):
    key = (filename, size)
    if key not in _fonts:
        _fonts[key] = ImageFont.truetype(str(_FONT_DIR / filename), size)
    return _fonts[key]


def _gradient():
    row = Image.new('RGBA', (WIDTH, 1))
    pixels = []
    stops = (
        (0.0, (49, 46, 129)),
        (0.55, (37, 99, 235)),
        (1.0, (14, 165, 233)),
    )
    for x in range(WIDTH):
        t = x / (WIDTH - 1)
        for index in range(len(stops) - 1):
            left_t, left = stops[index]
            right_t, right = stops[index + 1]
            if t <= right_t or index == len(stops) - 2:
                span = right_t - left_t or 1
                local = min(1, max(0, (t - left_t) / span))
                color = tuple(int(left[channel] + (right[channel] - left[channel]) * local) for channel in range(3))
                pixels.append(color + (255,))
                break
    row.putdata(pixels)
    return row.resize((WIDTH, HEIGHT), Image.Resampling.BILINEAR)


def _background():
    image = _gradient()
    glow = Image.new('RGBA', (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(glow)
    draw.ellipse((560, -220, 1320, 560), fill=(255, 255, 255, 34))
    draw.ellipse((-180, 340, 460, 920), fill=(99, 102, 241, 70))
    draw.ellipse((860, 380, 1400, 860), fill=(125, 211, 252, 40))
    return Image.alpha_composite(image, glow)


def _ellipsize(text, font, max_width):
    if font.getlength(text) <= max_width:
        return text
    ellipsis = '…'
    trimmed = text
    while trimmed and font.getlength(trimmed + ellipsis) > max_width:
        trimmed = trimmed[:-1]
    return trimmed.rstrip() + ellipsis


def _wrap(text, font, max_width, max_lines):
    words = (text or '').replace('\n', ' ').split()
    if not words:
        return []
    lines = []
    current = ''
    index = 0
    while index < len(words) and len(lines) < max_lines:
        piece = words[index]
        if font.getlength(piece) > max_width:
            piece = _ellipsize(piece, font, max_width)
        trial = piece if not current else f'{current} {piece}'
        if font.getlength(trial) <= max_width:
            current = trial
            index += 1
            continue
        if current:
            lines.append(current)
            current = ''
            continue
        lines.append(piece)
        index += 1
        current = ''
    if current and len(lines) < max_lines:
        lines.append(current)
    if index < len(words) and lines:
        lines[-1] = _ellipsize(lines[-1].rstrip('…') + '…', font, max_width)
    return lines[:max_lines]


def _fit_lines(text, filename, max_width, max_lines, start, minimum):
    size = start
    while size > minimum:
        face = _font(filename, size)
        lines = _wrap(text, face, max_width, max_lines)
        if len(lines) < max_lines or (lines and not lines[-1].endswith('…')):
            return face, lines
        size -= 2
    face = _font(filename, minimum)
    return face, _wrap(text, face, max_width, max_lines)


def _load_logo(logo_base64):
    if not logo_base64:
        return None
    raw = str(logo_base64).strip()
    if raw.startswith('data:'):
        raw = raw.split(',', 1)[-1]
    try:
        data = base64.b64decode(raw, validate=False)
    except Exception:
        return None
    if not data or len(data) > _MAX_LOGO_BYTES:
        return None
    try:
        with Image.open(BytesIO(data)) as opened:
            opened.load()
            if opened.width * opened.height > 16_000_000:
                return None
            return opened.convert('RGBA')
    except Exception:
        return None


def _circle_logo(logo, size):
    fitted = ImageOps_fit(logo, size)
    mask = Image.new('L', (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
    result = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    result.paste(fitted, (0, 0))
    result.putalpha(mask)
    return result


def ImageOps_fit(logo, size):
    width, height = logo.size
    scale = max(size / width, size / height)
    resized = logo.resize((max(1, int(width * scale)), max(1, int(height * scale))), Image.Resampling.LANCZOS)
    left = (resized.width - size) // 2
    top = (resized.height - size) // 2
    return resized.crop((left, top, left + size, top + size))


def _paste_circle(canvas, logo, origin, size):
    plate = Image.new('RGBA', (size + 16, size + 16), (0, 0, 0, 0))
    plate_draw = ImageDraw.Draw(plate)
    plate_draw.ellipse((0, 0, size + 15, size + 15), fill=(255, 255, 255, 245))
    circle = _circle_logo(logo, size)
    plate.paste(circle, (8, 8), circle)
    canvas.alpha_composite(plate, (origin[0] - 8, origin[1] - 8))


def _draw_mark(canvas, letter, origin, size):
    plate = Image.new('RGBA', (size + 16, size + 16), (0, 0, 0, 0))
    draw = ImageDraw.Draw(plate)
    draw.ellipse((0, 0, size + 15, size + 15), fill=(255, 255, 255, 245))
    draw.ellipse((8, 8, size + 7, size + 7), fill=(79, 70, 229, 255))
    face = _font('Baloo2-ExtraBold.ttf', int(size * 0.52))
    draw.text((8 + size / 2, 8 + size / 2), letter, font=face, fill='white', anchor='mm')
    canvas.alpha_composite(plate, (origin[0] - 8, origin[1] - 8))


def _date_badge(canvas, event, origin):
    width, height = 210, 230
    badge = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(badge)
    draw.rounded_rectangle((0, 0, width - 1, height - 1), radius=36, fill=(255, 255, 255, 245))
    month = event.date.strftime('%b').upper()
    day = str(event.date.day)
    draw.text((width / 2, 62), month, font=_font('Baloo2-Bold.ttf', 32), fill=(79, 70, 229), anchor='mm')
    draw.text((width / 2, 132), day, font=_font('Baloo2-ExtraBold.ttf', 92), fill=(30, 27, 75), anchor='mm')
    if event.is_multi_day:
        end = event.effective_end_date
        span = f'{event.date.strftime("%b")} {event.date.day} – {end.strftime("%b")} {end.day}'
        draw.text((width / 2, 196), span, font=_font('Baloo2-SemiBold.ttf', 18), fill=(71, 85, 105), anchor='mm')
    canvas.alpha_composite(badge, origin)


def _pills(draw, event, x, y):
    labels = []
    if event.status == 'cancelled':
        labels.append(('Cancelled', (185, 28, 28, 255), 'white'))
    if event.age_restriction == 'mature':
        labels.append(('21+', (124, 45, 18, 255), 'white'))
    elif event.age_restriction == 'adult':
        labels.append(('18+', (30, 64, 175, 255), 'white'))
    face = _font('Baloo2-Bold.ttf', 22)
    cursor = x
    for text, fill, color in labels:
        text_width = face.getlength(text)
        box_width = text_width + 28
        draw.rounded_rectangle((cursor, y, cursor + box_width, y + 36), radius=18, fill=fill)
        draw.text((cursor + 14, y + 18), text, font=face, fill=color, anchor='lm')
        cursor += box_width + 10
    return y + (48 if labels else 0)


def _paint_copy(draw, lines, font, x, y, fill, gap):
    ascent, descent = font.getmetrics()
    line_height = ascent + descent + gap
    for line in lines:
        draw.text((x, y), line, font=font, fill=fill)
        y += line_height
    return y


def event_card_png(event):
    image = _background()
    draw = ImageDraw.Draw(image)
    logo = _load_logo(event.group.logo_base64)
    margin = 72
    art_size = 250
    if logo:
        text_right = WIDTH - margin - art_size - 48
        _paste_circle(image, logo, (WIDTH - margin - art_size, 190), art_size)
    else:
        text_right = WIDTH - margin - 230
        _date_badge(image, event, (WIDTH - margin - 210, 200))
    text_width = text_right - margin

    draw.text((margin, 58), 'FURsvp', font=_font('Baloo2-ExtraBold.ttf', 34), fill='white')
    y = _pills(draw, event, margin, 112)

    when = format_date_long(event)
    clock = event_clock_line(event)
    place = card_place(event)
    detail_font = _font('Baloo2-Medium.ttf', 28)
    details = [line for line in (when, clock, place) if line]
    detail_top = HEIGHT - margin - 40 * len(details)
    group_font = _font('Baloo2-SemiBold.ttf', 30)
    group_lines = _wrap(event.group.name, group_font, text_width, 1)
    group_height = 46 if group_lines else 0
    title_bottom = detail_top - group_height - 28

    title_font, title_lines = _font('Baloo2-ExtraBold.ttf', 40), []
    for size in range(68, 36, -2):
        title_font = _font('Baloo2-ExtraBold.ttf', size)
        title_lines = _wrap(event.title or 'Event', title_font, text_width, 3)
        ascent, descent = title_font.getmetrics()
        block = len(title_lines) * (ascent + descent + 6)
        if y + block <= title_bottom:
            break

    y = _paint_copy(draw, title_lines, title_font, margin, y, 'white', 6)
    if group_lines and y + 8 < detail_top - 8:
        _paint_copy(draw, group_lines, group_font, margin, y + 8, (224, 231, 255, 255), 0)

    detail_y = detail_top
    for line in details:
        draw.text((margin, detail_y), _ellipsize(line, detail_font, text_width), font=detail_font, fill=(255, 255, 255, 230))
        detail_y += 40
    return _png(image)


def group_card_png(group, upcoming_count=0):
    image = _background()
    draw = ImageDraw.Draw(image)
    logo = _load_logo(group.logo_base64)
    margin = 72
    art_size = 250
    if logo:
        _paste_circle(image, logo, (WIDTH - margin - art_size, 190), art_size)
    else:
        letter = (group.name or 'G').strip()[:1].upper() or 'G'
        _draw_mark(image, letter, (WIDTH - margin - art_size, 190), art_size)
    text_width = WIDTH - margin * 2 - art_size - 48

    draw.text((margin, 58), 'FURsvp', font=_font('Baloo2-ExtraBold.ttf', 34), fill='white')
    kicker = _font('Baloo2-Bold.ttf', 22)
    draw.text((margin, 128), 'GROUP', font=kicker, fill=(224, 231, 255, 255))
    title_font, title_lines = _fit_lines(group.name or 'Group', 'Baloo2-ExtraBold.ttf', text_width, 3, 68, 40)
    y = _paint_copy(draw, title_lines, title_font, margin, 168, 'white', 6)
    summary = plain_text(group.description, 140)
    if summary:
        body = _font('Baloo2-Medium.ttf', 28)
        lines = _wrap(summary, body, text_width, 2)
        _paint_copy(draw, lines, body, margin, y + 18, (255, 255, 255, 230), 4)
    if upcoming_count == 1:
        count_line = '1 upcoming event'
    else:
        count_line = f'{upcoming_count} upcoming events'
    draw.text(
        (margin, HEIGHT - margin - 8),
        count_line,
        font=_font('Baloo2-SemiBold.ttf', 28),
        fill='white',
        anchor='ls',
    )
    return _png(image)


def site_card_png():
    image = _background()
    draw = ImageDraw.Draw(image)
    draw.text((72, 150), 'FURsvp', font=_font('Baloo2-ExtraBold.ttf', 92), fill='white')
    lead = _font('Baloo2-SemiBold.ttf', 40)
    lines = _wrap('Find your next furry event.', lead, 820, 2)
    y = _paint_copy(draw, lines, lead, 72, 270, (224, 231, 255, 255), 8)
    detail = _font('Baloo2-Medium.ttf', 30)
    _paint_copy(
        draw,
        _wrap('RSVP to meetups and local hangs, or run your own.', detail, 860, 2),
        detail,
        72,
        y + 20,
        (255, 255, 255, 230),
        6,
    )
    return _png(image)


def _png(image):
    buffer = BytesIO()
    image.convert('RGB').save(buffer, format='PNG', optimize=True)
    return buffer.getvalue()
