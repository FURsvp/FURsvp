from django.db import models
from django.contrib.auth.models import User
from datetime import time
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.urls import reverse
from django.utils import timezone
from django.utils.html import strip_tags
from datetime import datetime
import re

from events.timezones import (
    compute_event_schedule,
    get_zone,
    localize_in_zone,
    timezone_abbreviation,
    timezone_display_name,
    timezone_name_for_location,
)

class Group(models.Model):
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True, help_text="Description of the group and its activities")
    logo_base64 = models.TextField(blank=True, null=True, help_text="Group logo as base64 string")
    website = models.URLField(blank=True, null=True, help_text="Group's website URL")
    contact_email = models.EmailField(blank=True, null=True, help_text="Primary contact email for the group")
    telegram_channel = models.CharField(max_length=100, blank=True, null=True, help_text="Telegram channel username (without @)")
    telegram_webhook_channel = models.CharField(
        max_length=100,
        blank=True, null=True,
        help_text="Telegram channel name for webhook posting (without @)",
        verbose_name="Telegram Webhook Channel (without @)"
    )
    
    def __str__(self):
        return self.name
    
    def get_absolute_url(self):
        return reverse('group_detail', args=[str(self.id)])
    
    def get_leadership(self):
        from users.models import GroupRole
        return GroupRole.objects.filter(group=self).order_by('assigned_at')
    
    def get_upcoming_events(self):
        now = timezone.now()
        return self.event_set.filter(
            Event.active_not_ended_q(now),
            status='active',
        ).order_by('date', 'start_time')
    
    def get_past_events(self):
        now = timezone.now()
        return self.event_set.filter(
            Event.active_ended_q(now),
            status='active',
        ).order_by('-date', '-start_time')

class Event(models.Model):
    title = models.CharField(max_length=200)
    group = models.ForeignKey(Group, on_delete=models.CASCADE)
    date = models.DateField(help_text='First day of the event.')
    end_date = models.DateField(
        null=True,
        blank=True,
        help_text='Last day of the event. Defaults to the start date when unset.',
    )
    rsvp_close_date = models.DateField(
        null=True,
        blank=True,
        help_text='Last day guests can RSVP. Leave blank to accept RSVPs until the event starts.',
    )
    start_time = models.TimeField(null=True, blank=True, default=time(0, 0, 0))
    end_time = models.TimeField(null=True, blank=True, default=time(0, 0, 0))
    description = models.TextField(blank=True)
    address = models.CharField(max_length=255, blank=True, null=True)
    city = models.CharField(max_length=100, blank=True, null=True)
    state = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text='State, province, or region, when the country has one.',
    )
    country = models.CharField(max_length=100, blank=True, null=True)
    is_virtual = models.BooleanField(default=False, help_text='This event has an online meeting.')
    meeting_place = models.CharField(
        max_length=200,
        blank=True,
        default='',
        help_text='Where the online meeting is held, such as Zoom or a Discord channel.',
    )
    meeting_link = models.URLField(
        max_length=500,
        blank=True,
        null=True,
        help_text='Link attendees use to join the online meeting.',
    )
    organizer = models.ForeignKey(User, on_delete=models.CASCADE)
    STATUS_CHOICES = [
        ('active', 'Active'),
        ('cancelled', 'Cancelled'),
    ]
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='active',
        help_text="Current status of the event"
    )
    AGE_CHOICES = [
        ('none', 'All ages'),
        ('adult', '18+ (Adult)'),
        ('mature', '21+ (Mature)'),
    ]
    age_restriction = models.CharField(
        max_length=10,
        choices=AGE_CHOICES,
        default='none',
        help_text="Age restriction for the event"
    )
    capacity = models.IntegerField(
        null=True, 
        blank=True, 
        help_text="Maximum number of attendees. Leave blank for no limit.",
        validators=[MinValueValidator(0)]
    )
    waitlist_enabled = models.BooleanField(default=False, help_text="Enable a waitlist if capacity is reached.")
    attendee_list_public = models.BooleanField(
        default=True,
        help_text="If false, only organizers can see the attendee list."
    )
    enable_rsvp_questions = models.BooleanField(
        default=False,
        help_text="Enable optional RSVP questions for this event."
    )
    question1_text = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Custom text for RSVP Question 1. Leave blank for default."
    )
    question2_text = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Custom text for RSVP Question 2. Leave blank for default."
    )
    question3_text = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="Custom text for RSVP Question 3. Leave blank for default."
    )
    accessibility_details = models.TextField(
        blank=True,
        help_text="Describe how this event is accessible. If left blank, event is not marked as accessible."
    )
    timezone = models.CharField(
        max_length=63,
        blank=True,
        default='',
        help_text='IANA timezone derived from the event location (event time).',
    )
    starts_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        help_text='Event start instant in UTC, computed from local date/time and location.',
    )
    ends_at = models.DateTimeField(
        null=True,
        blank=True,
        db_index=True,
        help_text='Event end instant in UTC, computed from local date/time and location.',
    )
    
    def clean(self):
        if self.waitlist_enabled and self.capacity is None:
            raise ValidationError({
                'waitlist_enabled': 'Capacity must be set when waitlist is enabled.',
                'capacity': 'Capacity must be set when waitlist is enabled.'
            })
    
    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse('event_detail', args=[str(self.id)])

    @property
    def effective_end_date(self):
        return self.end_date or self.date

    @classmethod
    def _field(cls, prefix, name):
        return f'{prefix}{name}' if prefix else name

    @classmethod
    def _effective_end_date_q(cls, lookup, value, prefix=''):
        """Match Coalesce(end_date, date) — empty end_date inherits start date."""
        end_date = cls._field(prefix, 'end_date')
        date = cls._field(prefix, 'date')
        return (
            models.Q(**{f'{end_date}__{lookup}': value}) |
            models.Q(**{f'{end_date}__isnull': True, f'{date}__{lookup}': value})
        )

    @classmethod
    def active_not_ended_q(cls, now=None, prefix=''):
        """Events still in progress or not yet started.

        Uses Coalesce(end_date, date): if end_date is empty, the start date is used.
        On the effective end day, ``ends_at`` (when set) decides whether it is still going.
        """
        now = now or timezone.now()
        today = timezone.localdate(now)
        ends_at = cls._field(prefix, 'ends_at')
        future_days = cls._effective_end_date_q('gt', today, prefix=prefix)
        ends_today = cls._effective_end_date_q('exact', today, prefix=prefix)
        still_going_today = ends_today & (
            models.Q(**{f'{ends_at}__gt': now}) |
            models.Q(**{f'{ends_at}__isnull': True})
        )
        return future_days | still_going_today

    @classmethod
    def active_ended_q(cls, now=None, prefix=''):
        """Events whose effective end (end_date or start date) has passed."""
        now = now or timezone.now()
        today = timezone.localdate(now)
        ends_at = cls._field(prefix, 'ends_at')
        past_days = cls._effective_end_date_q('lt', today, prefix=prefix)
        ends_today = cls._effective_end_date_q('exact', today, prefix=prefix)
        ended_today = ends_today & models.Q(**{f'{ends_at}__isnull': False, f'{ends_at}__lte': now})
        return past_days | ended_today

    @classmethod
    def overlaps_date_range_q(cls, range_start, range_end, prefix=''):
        """Events overlapping [range_start, range_end) — for calendar views."""
        date = cls._field(prefix, 'date')
        return models.Q(**{f'{date}__lt': range_end}) & (
            cls._effective_end_date_q('gte', range_start, prefix=prefix)
        )

    def sync_event_time(self):
        """Recompute event timezone and UTC bounds from local schedule + location."""
        starts_at, ends_at, tz_name = compute_event_schedule(self)
        self.timezone = tz_name
        self.starts_at = starts_at
        self.ends_at = ends_at

    def get_event_timezone_name(self):
        return self.timezone or timezone_name_for_location(self.state, self.city, self.country)

    def get_event_tz(self):
        return get_zone(self.get_event_timezone_name())

    def get_timezone_abbreviation(self, at=None):
        return timezone_abbreviation(self.get_event_timezone_name(), at=at)

    def get_timezone_display_name(self):
        return timezone_display_name(self.get_event_timezone_name())

    def _aware_datetime(self, event_date, event_time):
        dt = datetime.combine(event_date, event_time or time(0, 0, 0))
        return localize_in_zone(dt, self.get_event_timezone_name())

    def get_start_datetime(self):
        if self.starts_at:
            return self.starts_at
        return self._aware_datetime(self.date, self.start_time)

    def get_end_datetime(self):
        if self.ends_at:
            return self.ends_at
        return self._aware_datetime(self.effective_end_date, self.end_time)

    def has_started(self, now=None):
        now = now or timezone.now()
        return now >= self.get_start_datetime()

    def has_ended(self, now=None):
        now = now or timezone.now()
        return now > self.get_end_datetime()

    def save(self, *args, **kwargs):
        self.sync_event_time()
        super().save(*args, **kwargs)

    @property
    def is_multi_day(self):
        return self.effective_end_date > self.date

    def event_local_date(self, now=None):
        now = now or timezone.now()
        if timezone.is_naive(now):
            now = timezone.make_aware(now, timezone.get_current_timezone())
        return now.astimezone(self.get_event_tz()).date()

    def rsvp_close_date_passed(self, now=None):
        """True once the RSVP close date's calendar day has ended in the event timezone."""
        if not self.rsvp_close_date:
            return False
        return self.event_local_date(now) > self.rsvp_close_date

    @property
    def rsvps_locked(self):
        """Prevent RSVP changes once the event starts or is cancelled."""
        return self.status != 'active' or self.has_started()

    @property
    def signups_closed(self):
        """New RSVPs are closed. Existing RSVPs can still be removed until the event starts."""
        return self.rsvps_locked or self.rsvp_close_date_passed()

class RSVP(models.Model):
    event = models.ForeignKey(Event, on_delete=models.CASCADE, related_name='rsvps')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='rsvps', null=True, blank=True)
    name = models.CharField(max_length=100, null=True, blank=True)  # Keep for backward compatibility
    timestamp = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=20, choices=[
        ('confirmed', 'Confirmed'),
        ('waitlisted', 'Waitlisted'),
        ('maybe', 'Maybe'),
        ('not_attending', 'Not Attending')
    ], default='confirmed', null=True, blank=True)

    # Organizer-only RSVP questions
    question1 = models.CharField(max_length=255, null=True, blank=True, help_text="Organizer-only question 1 (visible only to event organizers)")
    question2 = models.CharField(max_length=255, null=True, blank=True, help_text="Organizer-only question 2 (visible only to event organizers)")
    question3 = models.CharField(max_length=255, null=True, blank=True, help_text="Organizer-only question 3 (visible only to event organizers)")
    
    # Badge customization fields
    accessibility_needs = models.BooleanField(default=False, help_text="Show accessibility indicator on badge")
    custom_rank = models.CharField(max_length=50, null=True, blank=True, help_text="Custom rank/role label for badge (e.g. 'Sponsor', 'VIP', 'Staff')")

    class Meta:
        unique_together = ['event', 'user']
        ordering = ['timestamp'] # Order by timestamp for waitlist purposes

    def __str__(self):
        if self.user:
            return f"{self.user.username} - {self.event.title}"
        return f"{self.name} - {self.event.title}"

    def remove(self):
        self.delete()

class Post(models.Model):
    title = models.CharField(max_length=300)
    content = models.TextField()
    published = models.DateTimeField()
    original_link = models.URLField(blank=True, null=True)
    guid = models.CharField(max_length=255, unique=True, blank=True, null=True)

    def __str__(self):
        return self.title

    def get_excerpt(self, length=200):
        # Remove <img> tags
        text = re.sub(r'<img[^>]*>', '', self.content)
        # Strip other HTML tags
        text = strip_tags(text)
        # Truncate
        if len(text) > length:
            return text[:length] + '…'
        return text
