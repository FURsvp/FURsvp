from datetime import time, timedelta
from io import BytesIO

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from events.forms import EventForm
from events.models import Event, Group, RSVP


class RSVPCloseDateTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser('organizer', 'o@example.com', 'pass')
        self.group = Group.objects.create(name='Test Group')
        self.today = timezone.localdate()
        self.event = Event.objects.create(
            title='Meetup',
            group=self.group,
            date=self.today + timedelta(days=14),
            start_time=time(18, 0),
            end_time=time(21, 0),
            organizer=self.user,
            state='New York',
            description='A meetup',
        )

    def _form(self, **overrides):
        start = self.today + timedelta(days=10)
        data = {
            'title': 'Later',
            'group': self.group.id,
            'date': start.isoformat(),
            'start_time': '18:00',
            'end_time': '21:00',
            'age_restriction': 'none',
            'description': 'Hello',
            'eula_agreement': 'on',
            'state_agreement': 'on',
            'attendee_list_public': 'on',
        }
        data.update(overrides)
        return EventForm(data=data, user=self.user)

    def test_open_through_the_close_date(self):
        self.event.rsvp_close_date = self.today
        self.event.save()
        self.assertFalse(self.event.rsvp_close_date_passed())
        self.assertFalse(self.event.signups_closed)
        self.assertFalse(self.event.rsvps_locked)

    def test_closed_the_day_after_the_close_date(self):
        self.event.rsvp_close_date = self.today - timedelta(days=1)
        self.event.save()
        self.assertTrue(self.event.rsvp_close_date_passed())
        self.assertTrue(self.event.signups_closed)
        self.assertFalse(self.event.rsvps_locked)

    def test_form_rejects_close_date_after_start(self):
        start = self.today + timedelta(days=10)
        form = self._form(rsvp_close_date=(start + timedelta(days=1)).isoformat())
        self.assertFalse(form.is_valid())
        self.assertIn('rsvp_close_date', form.errors)

    def test_virtual_event_drops_street_address(self):
        form = self._form(
            is_virtual='on',
            address='123 Main St',
            city='Buffalo',
            state='New York',
            country='United States',
            meeting_place='Zoom',
            meeting_link='https://zoom.example/j/1',
        )
        self.assertTrue(form.is_valid(), form.errors)
        event = form.save(commit=False)
        self.assertEqual(event.address or '', '')
        self.assertEqual(event.city or '', '')
        self.assertEqual(event.state or '', '')
        self.assertEqual(event.country or '', '')
        self.assertEqual(event.meeting_place, 'Zoom')
        self.assertEqual(event.timezone, 'America/New_York')

    def test_virtual_event_keeps_selected_timezone(self):
        form = self._form(
            is_virtual='on',
            timezone='America/Los_Angeles',
            meeting_place='Zoom',
        )
        self.assertTrue(form.is_valid(), form.errors)
        event = form.save(commit=False)
        event.organizer = self.user
        event.save()
        self.assertEqual(event.timezone, 'America/Los_Angeles')
        local_start = event.starts_at.astimezone(event.get_event_tz())
        self.assertEqual(local_start.hour, 18)
        self.assertEqual(local_start.minute, 0)

    def test_in_person_timezone_comes_from_location(self):
        form = self._form(
            city='Buffalo',
            state='New York',
            country='United States',
            timezone='America/Los_Angeles',
        )
        self.assertTrue(form.is_valid(), form.errors)
        event = form.save(commit=False)
        event.organizer = self.user
        event.save()
        self.assertEqual(event.timezone, 'America/New_York')

    def test_in_person_event_drops_meeting_link(self):
        form = self._form(
            address='123 Main St',
            meeting_place='Zoom',
            meeting_link='https://zoom.example/j/1',
        )
        self.assertTrue(form.is_valid(), form.errors)
        event = form.save(commit=False)
        self.assertEqual(event.address, '123 Main St')
        self.assertEqual(event.meeting_place, '')
        self.assertIsNone(event.meeting_link)

    def test_form_accepts_close_date_on_start_date(self):
        start = self.today + timedelta(days=10)
        form = self._form(rsvp_close_date=start.isoformat())
        self.assertTrue(form.is_valid(), form.errors)
        event = form.save(commit=False)
        event.organizer = self.user
        event.save()
        self.assertEqual(event.rsvp_close_date, start)

    def test_new_rsvp_rejected_after_close_date(self):
        self.event.rsvp_close_date = self.today - timedelta(days=1)
        self.event.save()
        attendee = User.objects.create_user('guest', 'g@example.com', 'pass')
        self.client.force_login(attendee)
        response = self.client.post(self.event.get_absolute_url(), {'status': 'confirmed'})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.event.rsvps.filter(user=attendee).exists())
        page = self.client.get(self.event.get_absolute_url())
        self.assertContains(page, 'RSVPs closed')

    def test_existing_rsvp_can_be_removed_after_close_date(self):
        self.event.rsvp_close_date = self.today - timedelta(days=1)
        self.event.save()
        attendee = User.objects.create_user('guest', 'g@example.com', 'pass')
        RSVP.objects.create(event=self.event, user=attendee, status='confirmed')
        self.client.force_login(attendee)
        response = self.client.post(self.event.get_absolute_url(), {'remove_rsvp': '1'})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.event.rsvps.filter(user=attendee).exists())


class DiscordEmbedTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser('organizer', 'o@example.com', 'pass')
        self.group = Group.objects.create(name='AquatiFur', description='<p>Panels &amp; dances</p>')
        self.event = Event.objects.create(
            title='Legends of the Hidden Temple',
            group=self.group,
            date=timezone.localdate() + timedelta(days=10),
            start_time=time(18, 0),
            end_time=time(21, 0),
            organizer=self.user,
            city='Chula Vista',
            state='California',
            description='<p>Hello <b>there</b></p>',
        )

    def test_event_page_points_discord_at_a_generated_card(self):
        page = self.client.get(self.event.get_absolute_url())
        html = page.content.decode()
        self.assertContains(page, 'property="og:title" content="Legends of the Hidden Temple"')
        self.assertContains(page, 'name="theme-color" content="#2a3faa"')
        self.assertIn(f'/event/{self.event.id}/embed.png?v=', html)
        self.assertRegex(html, r'property="og:description" content="Hello there"')
        self.assertNotRegex(html, r'property="og:description" content="[^"]*<')

        image = self.client.get(reverse('event_embed_image', args=[self.event.id]))
        self.assertEqual(image.status_code, 200)
        self.assertEqual(image['Content-Type'], 'image/png')
        self.assertEqual(Image.open(BytesIO(image.content)).size, (1200, 630))

    def test_bad_group_logo_still_renders(self):
        self.group.logo_base64 = 'not-an-image'
        self.group.save()
        image = self.client.get(reverse('event_embed_image', args=[self.event.id]))
        self.assertEqual(image.status_code, 200)
        self.assertTrue(image.content.startswith(b'\x89PNG'))

    def test_group_and_site_cards(self):
        page = self.client.get(self.group.get_absolute_url())
        self.assertContains(page, 'property="og:title" content="AquatiFur"')
        self.assertContains(page, 'Panels &amp; dances')
        self.assertIn(f'/group/{self.group.id}/embed.png?v=', page.content.decode())

        group_image = self.client.get(reverse('group_embed_image', args=[self.group.id]))
        site_image = self.client.get(reverse('site_embed_image'))
        self.assertEqual(group_image.status_code, 200)
        self.assertEqual(site_image.status_code, 200)
        self.assertEqual(Image.open(BytesIO(site_image.content)).size, (1200, 630))
