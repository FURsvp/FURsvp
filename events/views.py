from django.shortcuts import render, get_object_or_404, redirect
from .models import Event, RSVP, Post, Group
from django.utils import timezone
from datetime import timedelta, datetime
from django.contrib.auth.decorators import login_required
from .forms import EventForm, RSVPForm, Group
from users.models import Profile, GroupDelegation, BannedUser, Notification, GroupRole, AuditLog
from django.contrib import messages
from django.db import models, transaction
from django.http import JsonResponse, HttpResponseForbidden, HttpResponse
from django.core.cache import cache
from users.utils import create_notification, user_is_banned_from_event, user_event_ban_message, user_is_banned_from_group
import feedparser
from django.views.generic import ListView, DetailView
import pytz
import time
from events.forms import GroupRoleForm
from django.db.models import Q
from django.core.paginator import Paginator, PageNotAnInteger, EmptyPage
import calendar
from django.forms.utils import ErrorList
from events.utils import post_to_telegram_channel, RSVP_LOCK_MESSAGE, rsvp_signup_block_message
from events.embed_card import (
    event_card_png,
    event_embed_description,
    event_embed_token,
    group_card_png,
    group_embed_description,
    group_embed_token,
    site_card_png,
)
from django.urls import reverse
from django.conf import settings
import os
import json
import requests
from django.views.decorators.csrf import csrf_exempt, ensure_csrf_cookie
from django.views.decorators.http import require_GET

# Create your views here.

def get_telegram_feed(channel='', limit=5):
    if not channel or not str(channel).strip():
        return []
    url = f"https://rss.tabithahanegan.com/telegram/channel/{channel}"
    feed = feedparser.parse(url)
    entries = feed.entries[:limit]
    eastern = pytz.timezone('America/New_York')
    for entry in entries:
        # Try published_parsed first
        if hasattr(entry, 'published_parsed') and entry.published_parsed:
            dt_utc = datetime.fromtimestamp(time.mktime(entry.published_parsed), pytz.utc)
            entry.est_datetime = dt_utc.astimezone(eastern)
        # Fallback: try published (RFC822 string)
        elif hasattr(entry, 'published') and entry.published:
            try:
                dt_utc = datetime.strptime(entry.published, '%a, %d %b %Y %H:%M:%S %Z')
                dt_utc = pytz.utc.localize(dt_utc)
                entry.est_datetime = dt_utc.astimezone(eastern)
            except Exception:
                entry.est_datetime = None
        else:
            entry.est_datetime = None
    return entries

def get_bluesky_feed(profile='fursvp.org', limit=10):
    url = f"https://rss.tabithahanegan.com/bsky/profile/{profile}"
    feed = feedparser.parse(url)
    entries = feed.entries[:limit]
    eastern = pytz.timezone('America/New_York')
    for entry in entries:
        # Try published_parsed first
        if hasattr(entry, 'published_parsed') and entry.published_parsed:
            dt_utc = datetime.fromtimestamp(time.mktime(entry.published_parsed), pytz.utc)
            entry.est_datetime = dt_utc.astimezone(eastern)
        elif hasattr(entry, 'published') and entry.published:
            try:
                dt_utc = datetime.strptime(entry.published, '%a, %d %b %Y %H:%M:%S %Z')
                dt_utc = pytz.utc.localize(dt_utc)
                entry.est_datetime = dt_utc.astimezone(eastern)
            except Exception:
                entry.est_datetime = None
        else:
            entry.est_datetime = None
    return entries


def home(request):
    # Get sort parameters from request
    sort_by = request.GET.get('sort', 'date')  # Default sort by date
    sort_order = request.GET.get('order', 'asc')  # Default ascending order
    filter_adult = request.GET.get('adult', 'false')
    view_type = request.GET.get('view', 'list')  # Default to list view
    page = request.GET.get('page', 1)  # Default to first page
    
    # Get year and month for calendar vieww
    year = int(request.GET.get('year', timezone.now().year))
    month = int(request.GET.get('month', timezone.now().month))
    
    search_query = request.GET.get('search', '').strip()
    state_filter = request.GET.get('state', '').strip()
    
    # Base queryset - show events until they end (not just until they start)
    now = timezone.now()
    events = Event.objects.filter(
        Event.active_not_ended_q(now),
        status='active',
    )

    if filter_adult == 'false':
        events = events.exclude(age_restriction__in=['adult', 'mature'])

    # Apply search filter
    if search_query:
        events = events.filter(
            models.Q(title__icontains=search_query) |
            models.Q(description__icontains=search_query) |
            models.Q(city__icontains=search_query) |
            models.Q(state__icontains=search_query) |
            models.Q(country__icontains=search_query) |
            models.Q(group__name__icontains=search_query)
        )

    # Apply state filter
    if state_filter:
        events = events.filter(state__iexact=state_filter)

    events = events.annotate(
        confirmed_count=models.Count('rsvps', filter=models.Q(rsvps__status='confirmed'))
    )
    
    # Add user's RSVP information if user is authenticated
    if request.user.is_authenticated:
        events = events.annotate(
            user_rsvp_status=models.Subquery(
                RSVP.objects.filter(
                    event=models.OuterRef('pk'),
                    user=request.user
                ).values('status')[:1]
            )
        )
        
        # Add user's RSVP list for template compatibility
        for event in events:
            user_rsvp = event.rsvps.filter(user=request.user).first()
            if user_rsvp:
                event.user_rsvp_list = [user_rsvp]
            else:
                event.user_rsvp_list = []
    
    # Apply sorting
    if sort_by == 'date':
        events = events.order_by('date', 'start_time') if sort_order == 'asc' else events.order_by('-date', '-start_time')
    elif sort_by == 'group':
        events = events.order_by(models.functions.Lower('group__name') if sort_order == 'asc' else models.functions.Lower('group__name').desc())
    elif sort_by == 'title':
        events = events.order_by(models.functions.Lower('title') if sort_order == 'asc' else models.functions.Lower('title').desc())
    elif sort_by == 'rsvps':
        events = events.annotate(rsvp_count=models.Count('rsvps')).order_by(
            'rsvp_count' if sort_order == 'asc' else '-rsvp_count'
        )
    
    # Pagination
    paginator = Paginator(events, 12)  # Show 12 events per page
    try:
        events_page = paginator.page(page)
    except PageNotAnInteger:
        events_page = paginator.page(1)
    except EmptyPage:
        events_page = paginator.page(paginator.num_pages)
    
    # Add user's RSVP information if user is authenticated (AFTER pagination)
    if request.user.is_authenticated:
        # Add user's RSVP list for template compatibility
        for event in events_page:
            user_rsvp = event.rsvps.filter(user=request.user).first()
            if user_rsvp:
                event.user_rsvp_list = [user_rsvp]
            else:
                event.user_rsvp_list = []
    
    # Calendar data
    if view_type == 'calendar':
        # Set first weekday to Sunday
        calendar.setfirstweekday(calendar.SUNDAY)
        # Create calendar object
        cal = calendar.monthcalendar(year, month)
        month_name = calendar.month_name[month]
        
        # Get events for this month
        start_date = datetime(year, month, 1).date()
        if month == 12:
            end_date = datetime(year + 1, 1, 1).date()
        else:
            end_date = datetime(year, month + 1, 1).date()
        
        month_events = events.filter(
            Event.overlaps_date_range_q(start_date, end_date),
        ).order_by('date', 'start_time')
        
        # Group events by each day they span within this month
        events_by_date = {}
        month_last_day = end_date - timedelta(days=1)
        for event in month_events:
            span_start = max(event.date, start_date)
            span_end = min(event.effective_end_date, month_last_day)
            current = span_start
            while current <= span_end:
                date_key = current.strftime('%Y-%m-%d')
                if date_key not in events_by_date:
                    events_by_date[date_key] = []
                events_by_date[date_key].append(event)
                current += timedelta(days=1)
        
        # Navigation
        prev_month = month - 1 if month > 1 else 12
        prev_year = year if month > 1 else year - 1
        next_month = month + 1 if month < 12 else 1
        next_year = year if month < 12 else year + 1
        
        eastern = pytz.timezone('America/New_York')
        today = timezone.now().astimezone(eastern).date()
        calendar_data = {
            'calendar': cal,
            'month_name': month_name,
            'year': year,
            'month': month,
            'events_by_date': events_by_date,
            'prev_month': prev_month,
            'prev_year': prev_year,
            'next_month': next_month,
            'next_year': next_year,
            'today': today,
        }
    else:
        calendar_data = None
    
    # Get all unique states for the dropdown
    all_states = Event.objects.exclude(state__isnull=True).exclude(state__exact='').values_list('state', flat=True).distinct().order_by('state')
    
    context = {
        'events': events_page,
        'current_sort': sort_by,
        'current_order': sort_order,
        'filter_adult': filter_adult,
        'view_type': view_type,
        'calendar_data': calendar_data,
        'paginator': paginator,
        'page_obj': events_page,
        'today': timezone.now().date(),
        'all_states': all_states,
    }

    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        # If it's an AJAX request, only return the partial event list HTML
        return render(request, 'events/events_list_partial.html', context)
    
    # For regular requests, render the full page
    return render(request, 'events/home.html', context)

def event_detail(request, event_id):
    event = get_object_or_404(Event, pk=event_id)
    rsvps = event.rsvps.all().select_related('user__profile')
    
    # Calculate if event has started or passed
    event_has_started = event.has_started()
    event_has_passed = event.has_ended()
    rsvps_locked = event.rsvps_locked
    signups_closed = event.signups_closed

    # Get user's RSVP if they're logged in
    user_rsvp = None
    is_site_admin = request.user.is_authenticated and request.user.is_superuser
    is_organizer_of_this_event = request.user.is_authenticated and event.organizer == request.user

    # Check if user is an approved organizer for this group or a delegated assistant
    can_access_group_contact_info = False
    if request.user.is_authenticated:
        try:
            profile = request.user.profile
            if GroupRole.objects.filter(user=profile.user, group=event.group).exists():
                can_access_group_contact_info = True
        except Profile.DoesNotExist:
            pass

        if not can_access_group_contact_info and event.group:
            if GroupDelegation.objects.filter(delegated_user=request.user, group=event.group).exists():
                can_access_group_contact_info = True

    if request.user.is_authenticated:
        user_rsvp = event.rsvps.filter(user=request.user).first()

    can_ban_user = is_organizer_of_this_event or is_site_admin
    if not can_ban_user and request.user.is_authenticated and event.group:
        can_ban_user = GroupRole.objects.filter(user=request.user, group=event.group).exists()
    can_view_contact_info = is_organizer_of_this_event or is_site_admin or can_access_group_contact_info
    can_cancel_event = is_organizer_of_this_event or is_site_admin

    # Check if the current user is banned from this event (group, organizer, or sitewide)
    is_banned_from_event = False
    ban_message = None
    if request.user.is_authenticated:
        is_banned_from_event = user_is_banned_from_event(request.user, event)
        if is_banned_from_event:
            ban_message = user_event_ban_message(request.user, event)

    # Calculate confirmed RSVPs and waitlisted RSVPs
    confirmed_rsvps_count = event.rsvps.filter(status='confirmed').count()
    waitlisted_rsvps_count = event.rsvps.filter(status='waitlisted').count()

    is_event_full = False
    can_join_waitlist = False
    if event.capacity is not None:
        if confirmed_rsvps_count >= event.capacity:
            is_event_full = True
            if event.waitlist_enabled:
                can_join_waitlist = True

    def promote_waitlisted_if_spot(event):
        if event.waitlist_enabled and event.capacity is not None:
            current_confirmed_count = event.rsvps.filter(status='confirmed').count()
            if current_confirmed_count < event.capacity:
                oldest_waitlisted_rsvp = event.rsvps.filter(
                    status='waitlisted'
                ).order_by('timestamp').first()
                if oldest_waitlisted_rsvp:
                    oldest_waitlisted_rsvp.status = 'confirmed'
                    oldest_waitlisted_rsvp.timestamp = timezone.now()
                    oldest_waitlisted_rsvp.save()
                    if oldest_waitlisted_rsvp.user:
                        create_notification(
                            oldest_waitlisted_rsvp.user,
                            f'You have been moved from the waitlist to confirmed for {event.title}!',
                            link=event.get_absolute_url()
                        )

    if request.method == 'POST' and request.user.is_authenticated:
        if 'cancel_event' in request.POST and can_cancel_event:
            with transaction.atomic():
                event.status = 'cancelled'
                event.save()
                
                # Notify all confirmed and waitlisted attendees
                for rsvp in event.rsvps.filter(status__in=['confirmed', 'waitlisted']):
                    if rsvp.user:
                        create_notification(
                            rsvp.user,
                            f'Event "{event.title}" has been cancelled.',
                            link=event.get_absolute_url()
                        )

                if event.group and getattr(event.group, 'telegram_webhook_channel', None):
                    date_str = event.date.strftime('%m/%d/%Y') if hasattr(event.date, 'strftime') else str(event.date)
                    event_url = request.build_absolute_uri(event.get_absolute_url())
                    msg = (
                        f'🚫 *Event Cancelled!*\n'
                        f'*Title:* [{event.title}]({event_url})\n'
                        f'*Date:* {date_str}\n'
                        f'*Group:* {event.group.name}'
                    )
                    post_to_telegram_channel(event.group.telegram_webhook_channel, msg, parse_mode="Markdown")
                
                return redirect('event_detail', event_id=event.id)

        if 'remove_rsvp' in request.POST:
            if rsvps_locked:
                messages.error(request, RSVP_LOCK_MESSAGE, extra_tags='admin_notification')
                return redirect('event_detail', event_id=event.id)
            if user_rsvp: # Ensure there is an RSVP to remove
                with transaction.atomic():
                    was_confirmed = (user_rsvp.status == 'confirmed')
                    
                    # Log the RSVP removal
                    AuditLog.log_action(
                        user=request.user,
                        action='rsvp_deleted',
                        description=f'Removed RSVP for {event.title}',
                        group=event.group,
                        event=event,
                        target_user=request.user,
                        request=request,
                        additional_data={
                            'previous_status': user_rsvp.status,
                            'was_confirmed': was_confirmed
                        }
                    )
                    
                    user_rsvp.delete()
                    create_notification(request.user, f'You have removed your RSVP for {event.title}.', link=event.get_absolute_url())
                    messages.info(request, f'You have removed your RSVP for {event.title}.', extra_tags='bell')
                    # If a confirmed spot opened up and waitlist is enabled, promote oldest waitlisted
                    if was_confirmed:
                        promote_waitlisted_if_spot(event)
            else:
                messages.error(request, 'You do not have an RSVP to remove.', extra_tags='admin_notification')
            return redirect('event_detail', event_id=event.id)
        
        if 'delete_event' in request.POST and can_ban_user:
            event_title = event.title
            event_url = request.build_absolute_uri(event.get_absolute_url())
            
            # Log the event deletion before deleting
            AuditLog.log_action(
                user=request.user,
                action='event_deleted',
                description=f'Deleted event: {event_title}',
                group=event.group,
                event=event,
                request=request,
                additional_data={
                    'event_title': event_title,
                    'event_date': event.date.isoformat(),
                    'event_group': event.group.name if event.group else None,
                    'event_url': event_url
                }
            )
            
            event.delete()
            create_notification(request.user, f'Event "{event_title}" has been deleted.', link='/') # Link to home since event is deleted
            # Telegram webhook for event deletion
            if event.group and getattr(event.group, 'telegram_webhook_channel', None):
                msg = (
                    f'🚫 *Event Deleted!*\n'
                    f'*Title:* [{event_title}]({event_url})\n'
                    f'*Group:* {event.group.name}'
                )
                post_to_telegram_channel(event.group.telegram_webhook_channel, msg, parse_mode="Markdown")
            return redirect('home')
            
        if is_banned_from_event:
            messages.error(
                request,
                ban_message or 'You are banned from RSVPing to this event.',
                extra_tags='admin_notification',
            )
            return redirect('event_detail', event_id=event.id)

        if signups_closed:
            messages.error(request, rsvp_signup_block_message(event), extra_tags='admin_notification')
            return redirect('event_detail', event_id=event.id)

        if user_rsvp:
            messages.error(
                request,
                'You have already RSVPed to this event. Remove your RSVP first if you want to change it.',
            )
            return redirect('event_detail', event_id=event.id)

        form = RSVPForm(request.POST, instance=user_rsvp, event=event)
        if form.is_valid():
            new_status = form.cleaned_data['status']
            rsvp = form.save(commit=False)
            rsvp.event = event
            rsvp.user = request.user
            rsvp.save()
            
            # Log the RSVP action
            if user_rsvp:
                # This is an update
                AuditLog.log_action(
                    user=request.user,
                    action='rsvp_updated',
                    description=f'Updated RSVP status to {rsvp.get_status_display()} for {event.title}',
                    group=event.group,
                    event=event,
                    target_user=request.user,
                    request=request,
                    additional_data={
                        'old_status': user_rsvp.status,
                        'new_status': new_status,
                        'rsvp_id': rsvp.id
                    }
                )
            else:
                # This is a new RSVP
                AuditLog.log_action(
                    user=request.user,
                    action='rsvp_created',
                    description=f'Created RSVP with status {rsvp.get_status_display()} for {event.title}',
                    group=event.group,
                    event=event,
                    target_user=request.user,
                    request=request,
                    additional_data={
                        'status': new_status,
                        'rsvp_id': rsvp.id
                    }
                )
            
            create_notification(request.user, f'Your RSVP status has been updated to {rsvp.get_status_display()!s} for {event.title}.', link=event.get_absolute_url())
            return redirect('event_detail', event_id=event.id)
        else:
            status_errors = [str(error) for error in form.errors.get('status', [])]
            full_message = next((error for error in status_errors if error.startswith('Your RSVP was not entered.')), None)
            if full_message:
                # Warning (yellow) when they can still join the waitlist; error (red) when they cannot.
                if can_join_waitlist:
                    messages.warning(request, full_message)
                else:
                    messages.error(request, full_message)
            else:
                messages.error(request, f'Error updating RSVP: {form.errors}', extra_tags='admin_notification')

    elif 'update_rsvp_status_by_organizer' in request.POST:
        if not can_ban_user: # Use the new flag
            return JsonResponse({'status': 'error', 'message': 'Permission denied.'}, status=403)

        if rsvps_locked:
            return JsonResponse({'status': 'error', 'message': RSVP_LOCK_MESSAGE}, status=403)
        
        rsvp_id = request.POST.get('rsvp_id')
        new_status = request.POST.get('new_status')

        response_data = {}
        status_code = 200

        try:
            rsvp_to_update = event.rsvps.get(id=rsvp_id)
            if new_status == 'confirmed' and event.capacity is not None:
                current_confirmed = event.rsvps.filter(status='confirmed')
                if rsvp_to_update.pk:
                    current_confirmed = current_confirmed.exclude(pk=rsvp_to_update.pk)
                if current_confirmed.count() >= event.capacity:
                    response_data = {'status': 'error', 'message': 'Cannot confirm: event is at capacity.'}
                    return JsonResponse(response_data, status=400)

            with transaction.atomic():
                old_status = rsvp_to_update.status
                rsvp_to_update.status = new_status
                rsvp_to_update.save()

                # Log the organizer RSVP status change
                AuditLog.log_action(
                    user=request.user,
                    action='rsvp_status_changed',
                    description=f'Changed {rsvp_to_update.user.username}\'s RSVP status from {old_status} to {new_status} for {event.title}',
                    group=event.group,
                    event=event,
                    target_user=rsvp_to_update.user,
                    request=request,
                    additional_data={
                        'old_status': old_status,
                        'new_status': new_status,
                        'rsvp_id': rsvp_to_update.id,
                        'changed_by': request.user.username
                    }
                )

                message = f"{rsvp_to_update.user.username}'s RSVP for {event.title} updated to {rsvp_to_update.get_status_display()}."
                create_notification(request.user, message, link=event.get_absolute_url())
                # Send a notification to the user whose RSVP was updated
                if rsvp_to_update.user:
                    create_notification(rsvp_to_update.user, f'Your RSVP for {event.title} has been updated to {rsvp_to_update.get_status_display()}. (by {request.user.username})', link=event.get_absolute_url())

                # If a confirmed spot was freed up and new status is NOT confirmed
                if old_status == 'confirmed' and new_status != 'confirmed':
                    if event.waitlist_enabled and event.capacity is not None:
                        # Synchronously promote the oldest waitlisted user
                        promote_waitlisted_if_spot(event)
                
                # If changing from waitlisted to confirmed
                elif old_status == 'waitlisted' and new_status == 'confirmed':
                    pass # Logic already handles the count update by saving

                response_data = {'status': 'success', 'message': message}
                status_code = 200

        except RSVP.DoesNotExist:
            response_data = {'status': 'error', 'message': 'RSVP not found.'}
            status_code = 404
        except Exception as e:
            response_data = {'status': 'error', 'message': f'An error occurred: {str(e)}'}
            status_code = 500
        
        return JsonResponse(response_data, status=status_code)

    else:
        # Always use instance=user_rsvp for the RSVP form if user_rsvp exists
        form = RSVPForm(instance=user_rsvp, event=event)
    
    # Add EventForm for the edit event modal
    event_form = None
    edit_event_errors = None
    edit_event_post = None
    if request.user.is_authenticated:
        # Check for edit errors in session (from failed edit_event POST)
        edit_event_errors = request.session.pop('edit_event_errors', None)
        edit_event_post = request.session.pop('edit_event_post', None)
        if edit_event_post:
            event_form = EventForm(edit_event_post, instance=event, user=request.user)
            # Manually assign errors to the form, converting lists back to ErrorList
            if edit_event_errors:
                event_form._errors = {}
                for k, v in edit_event_errors.items():
                    event_form._errors[k] = ErrorList(v)
        else:
            event_form = EventForm(instance=event, user=request.user)

    # Get ban status for each RSVP user (for initial rendering)
    # And filter by status for display
    all_rsvps_data = []
    # Use prefetch_related for user__profile to reduce queries
    rsvps_queryset = event.rsvps.all().select_related('user__profile').order_by('timestamp')

    for rsvp in rsvps_queryset:
        is_banned = user_is_banned_from_event(rsvp.user, event) if rsvp.user else False
        all_rsvps_data.append({'rsvp': rsvp, 'is_banned': is_banned})

    # Group RSVPs by status for template display
    confirmed_rsvps = [r for r in all_rsvps_data if r['rsvp'].status == 'confirmed']
    waitlisted_rsvps = [r for r in all_rsvps_data if r['rsvp'].status == 'waitlisted']
    maybe_rsvps = [r for r in all_rsvps_data if r['rsvp'].status == 'maybe']
    not_attending_rsvps = [r for r in all_rsvps_data if r['rsvp'].status == 'not_attending']

    # Construct a well-formatted location string
    location_components = []
    if event.address:
        location_components.append(event.address)
    
    place_parts = [part for part in (event.city, event.state, event.country) if part]
    if place_parts:
        location_components.append(", ".join(place_parts))
    
    # Do NOT include county in location_components
    location_display_string = ", ".join(filter(None, location_components)) # filter(None, ...) removes empty strings

    # Check if user is an organizer or has group access
    # (is_organizer is already calculated above)

    # Determine if the RSVP form should be displayed
    show_rsvp_form = (
        not signups_closed and
        not is_banned_from_event and
        user_rsvp is None and
        (not is_event_full or can_join_waitlist)
    )

    # Determine attendee list visibility
    can_view_attendee_list = (
        event.attendee_list_public or
        is_organizer_of_this_event or
        is_site_admin or
        can_access_group_contact_info
    )

    # If attendee list is hidden, but user has an RSVP, only show their RSVP in the list
    if not can_view_attendee_list and user_rsvp:
        def only_user_rsvp(group, status):
            if user_rsvp.status == status:
                return [{'rsvp': user_rsvp, 'is_banned': False}]
            return []
        confirmed_rsvps = only_user_rsvp(confirmed_rsvps, 'confirmed')
        waitlisted_rsvps = only_user_rsvp(waitlisted_rsvps, 'waitlisted')
        maybe_rsvps = only_user_rsvp(maybe_rsvps, 'maybe')
        not_attending_rsvps = only_user_rsvp(not_attending_rsvps, 'not_attending')
    elif not can_view_attendee_list and not user_rsvp:
        confirmed_rsvps = []
        waitlisted_rsvps = []
        maybe_rsvps = []
        not_attending_rsvps = []

    context = {
        'event': event,
        'rsvps': rsvps,
        'form': form,
        'event_form': event_form,
        'user_rsvp': user_rsvp,
        'is_organizer': is_organizer_of_this_event,
        'is_site_admin': is_site_admin,
        'event_has_passed': event_has_passed,
        'event_has_started': event_has_started,
        'rsvps_locked': rsvps_locked,
        'signups_closed': signups_closed,
        'confirmed_rsvps_count': confirmed_rsvps_count,
        'waitlisted_rsvps_count': waitlisted_rsvps_count,
        'is_event_full': is_event_full,
        'can_join_waitlist': can_join_waitlist,
        'can_ban_user': can_ban_user,
        'location_display_string': location_display_string,
        'rsvp_groups': {
            'confirmed': confirmed_rsvps,
            'waitlisted': waitlisted_rsvps,
            'maybe': maybe_rsvps,
            'not_attending': not_attending_rsvps,
        },
        'can_view_contact_info': can_view_contact_info,
        'show_rsvp_form': show_rsvp_form,
        'can_cancel_event': can_cancel_event,
        'can_view_attendee_list': can_view_attendee_list,
        'edit_event_errors': edit_event_errors,
        'edit_event_post': edit_event_post,
        'is_banned_from_event': is_banned_from_event,
        'ban_message': ban_message,
        'embed_title': event.title,
        'embed_description': event_embed_description(event),
        'embed_image_path': (
            reverse('event_embed_image', args=[event.id]) + '?v=' + event_embed_token(event)
        ),
    }
    return render(request, 'events/event_detail.html', context)


def _cached_embed(cache_key, build):
    try:
        cached = cache.get(cache_key)
    except Exception:
        cached = None
    if cached:
        return cached
    image = build()
    try:
        cache.set(cache_key, image, 60 * 60 * 12)
    except Exception:
        pass
    return image


def _embed_response(image):
    response = HttpResponse(image, content_type='image/png')
    response['Cache-Control'] = 'public, max-age=86400'
    return response


def site_embed_image(request):
    return _embed_response(_cached_embed('embed-site-v1', site_card_png))


def event_embed_image(request, event_id):
    event = get_object_or_404(Event.objects.select_related('group'), pk=event_id)
    token = event_embed_token(event)
    image = _cached_embed(f'embed-event-{event.id}-{token}', lambda: event_card_png(event))
    return _embed_response(image)


def group_embed_image(request, group_id):
    group = get_object_or_404(Group, pk=group_id)
    upcoming_count = group.get_upcoming_events().count()
    token = group_embed_token(group, upcoming_count)
    image = _cached_embed(
        f'embed-group-{group.id}-{token}',
        lambda: group_card_png(group, upcoming_count),
    )
    return _embed_response(image)


@login_required
def create_event(request):
    # Check if user is a group leader, an assistant, or an admin
    is_leader = GroupRole.objects.filter(user=request.user).exists()
    is_assistant = GroupDelegation.objects.filter(delegated_user=request.user).exists()
    
    # Admins can always create events
    if not (request.user.is_superuser or is_leader or is_assistant):
        return redirect('pending_approval')

    if request.method == 'POST':
        form = EventForm(request.POST, user=request.user)
        if form.is_valid():
            event = form.save(commit=False)
            event.organizer = request.user
            event.save()
            
            # Log the event creation
            AuditLog.log_action(
                user=request.user,
                action='event_created',
                description=f'Created new event: {event.title}',
                group=event.group,
                event=event,
                request=request,
                additional_data={
                    'event_title': event.title,
                    'event_date': event.date.isoformat(),
                    'event_group': event.group.name,
                    'event_capacity': event.capacity,
                    'event_status': event.status
                }
            )
            
            # Telegram webhook for new event
            group = event.group
            if group and getattr(group, 'telegram_webhook_channel', None):
                date_str = event.date.strftime('%m/%d/%Y') if hasattr(event.date, 'strftime') else str(event.date)
                event_url = request.build_absolute_uri(event.get_absolute_url())
                msg = (
                    "🎉 *New Event Created!*\n"
                    f"*Title:* [{event.title}]({event_url})\n"
                    f"*Date:* {date_str}\n"
                    f"*Group:* {group.name}"
                )
                post_to_telegram_channel(group.telegram_webhook_channel, msg, parse_mode="Markdown")
            return redirect('event_detail', event_id=event.id)
    else:
        group_id = request.GET.get('group')
        initial = {'group': group_id} if group_id else None
        form = EventForm(user=request.user, initial=initial)
    return render(request, 'events/event_create.html', {'form': form})

@login_required
def edit_event(request, event_id):
    event = get_object_or_404(Event, pk=event_id)
    if request.user != event.organizer and not request.user.is_superuser:
        messages.error(request, "You are not authorized to edit this event.")
        return redirect('event_detail', event_id=event.id)

    # Only check group role/delegation if user is not the organizer or superuser
    if not request.user.is_superuser and request.user != event.organizer:
        is_delegated_assistant = False
        if request.user.is_authenticated and event.group:
            is_delegated_assistant = GroupDelegation.objects.filter(delegated_user=request.user, group=event.group, organizer=event.organizer).exists()
        is_leader = GroupRole.objects.filter(user=request.user, group=event.group).exists()
        if not (is_leader or is_delegated_assistant):
            messages.error(request, "You are not authorized to edit events for this group.")
            return redirect('event_detail', event_id=event.id)

    if request.method == 'POST':
        form = EventForm(request.POST, instance=event, user=request.user)
        if form.is_valid():
            # Store old data for comparison
            old_data = {
                'title': event.title,
                'date': event.date.isoformat(),
                'description': event.description,
                'capacity': event.capacity,
                'status': event.status,
                'group': event.group.name if event.group else None
            }
            
            event = form.save(commit=False)
            if not event.organizer:
                event.organizer = request.user
            event.save()
            
            # Log the event update
            AuditLog.log_action(
                user=request.user,
                action='event_updated',
                description=f'Updated event: {event.title}',
                group=event.group,
                event=event,
                request=request,
                additional_data={
                    'old_data': old_data,
                    'new_data': {
                        'title': event.title,
                        'date': event.date.isoformat(),
                        'description': event.description,
                        'capacity': event.capacity,
                        'status': event.status,
                        'group': event.group.name if event.group else None
                    }
                }
            )
            
            create_notification(request.user, f'Event for {event.title} updated successfully!', link=event.get_absolute_url())
            for rsvp in event.rsvps.select_related('user').all():
                if rsvp.user and rsvp.user != request.user:
                    create_notification(
                        rsvp.user,
                        f'The event "{event.title}" you RSVP\'d to has been updated. Please review the changes.',
                        link=event.get_absolute_url()
                    )

            # Telegram webhook for event update
            if event.group and getattr(event.group, 'telegram_webhook_channel', None):
                date_str = event.date.strftime('%m/%d/%Y') if hasattr(event.date, 'strftime') else str(event.date)
                event_url = request.build_absolute_uri(event.get_absolute_url())
                msg = (
                    f'✏️ *Event Updated!*\n'
                    f'*Title:* [{event.title}]({event_url})\n'
                    f'*Date:* {date_str}\n'
                    f'*Group:* {event.group.name}'
                )
                post_to_telegram_channel(event.group.telegram_webhook_channel, msg, parse_mode="Markdown")
            return redirect('event_detail', event_id=event.id)
        else:
            # Store form errors and POST data in session, converting ErrorList to plain lists
            plain_errors = {k: list(map(str, v)) for k, v in form.errors.items()}
            request.session['edit_event_errors'] = plain_errors
            request.session['edit_event_post'] = request.POST
            return redirect(f'{event.get_absolute_url()}?edit=1')
    else:
        # Redirect GET requests to event detail with ?edit=1 to trigger modal
        return redirect(f'{event.get_absolute_url()}?edit=1')

@login_required
def uncancel_event(request, event_id):
    event = get_object_or_404(Event, pk=event_id)
    if request.user != event.organizer and not request.user.is_superuser:
        messages.error(request, "You are not authorized to uncancel this event.")
        return redirect('event_detail', event_id=event.id)

    if request.method == 'POST':
        with transaction.atomic():
            event.status = 'active'
            event.save()
            
            # Notify all users who had RSVPs
            for rsvp in event.rsvps.all():
                if rsvp.user:
                    create_notification(
                        rsvp.user,
                        f'Event "{event.title}" has been uncancelled.',
                        link=event.get_absolute_url()
                    )
            
            return redirect('event_detail', event_id=event.id)
    
    return redirect('event_detail', event_id=event.id)

def terms(request):
    return render(request, 'events/terms.html')

def faq(request):
    return render(request, 'events/faq.html')

def eula(request):
    return render(request, 'events/eula.html')

def privacy(request):
    return render(request, 'events/privacy.html')

def group_detail(request, group_id):
    group = get_object_or_404(Group, pk=group_id)
    
    # Remove legacy organizers and assistants
    organizers = []
    assistants = []
    
    # Get upcoming and past events
    upcoming_events = list(group.get_upcoming_events().annotate(
        confirmed_count=models.Count('rsvps', filter=models.Q(rsvps__status='confirmed'))
    ))
    past_events = list(group.get_past_events()[:10].annotate(
        confirmed_count=models.Count('rsvps', filter=models.Q(rsvps__status='confirmed'))
    ))

    all_group_events = upcoming_events + past_events
    if request.user.is_authenticated and all_group_events:
        user_rsvps = RSVP.objects.filter(
            event_id__in=[event.id for event in all_group_events],
            user=request.user,
        )
        rsvp_by_event = {rsvp.event_id: rsvp for rsvp in user_rsvps}
        for event in all_group_events:
            rsvp = rsvp_by_event.get(event.id)
            event.user_rsvp_list = [rsvp] if rsvp else []
    else:
        for event in all_group_events:
            event.user_rsvp_list = []
    
    # Check if user can edit this group
    can_edit_group = False
    can_manage_bans = False
    can_post = False
    if request.user.is_authenticated:
        can_edit_group = (
            request.user.is_superuser or 
            GroupRole.objects.filter(user=request.user, group=group).filter(
                Q(can_post=True) | Q(can_manage_leadership=True)
            ).exists()
        )
        can_manage_bans = (
            request.user.is_superuser or
            GroupRole.objects.filter(user=request.user, group=group).exists()
        )
        can_post = (
            request.user.is_superuser or
            GroupRole.objects.filter(user=request.user, group=group, can_post=True).exists()
        )
    
    # Handle POST requests
    if request.method == 'POST' and can_edit_group:
        # Handle group editing
        if 'edit_group' in request.POST:
            try:
                # Update group fields
                group.name = request.POST.get('name', group.name)
                group.description = request.POST.get('description', group.description)
                group.website = request.POST.get('website', group.website)
                group.contact_email = request.POST.get('contact_email', group.contact_email)
                group.telegram_channel = request.POST.get('telegram_channel', group.telegram_channel)
                group.telegram_webhook_channel = request.POST.get('telegram_webhook_channel', group.telegram_webhook_channel)
                
                # Handle logo upload
                logo_base64 = request.POST.get('logo_base64')
                if logo_base64:
                    group.logo_base64 = logo_base64
                
                group.save()
                messages.success(request, f'Group "{group.name}" has been updated successfully.')
                return redirect('group_detail', group_id=group.id)
                
            except Exception as e:
                messages.error(request, f'Error updating group: {str(e)}')
        
        # Handle leadership management
        elif 'add_leader' in request.POST:
            form = GroupRoleForm(request.POST, group=group)
            if form.is_valid():
                role = form.save(commit=False)
                role.group = group
                # If this is the first leader for the group, give all permissions
                if GroupRole.objects.filter(group=group).count() == 0:
                    role.can_post = True
                    role.can_manage_leadership = True
                role.save()
                messages.success(request, 'Leader added successfully.')
            else:
                messages.error(request, 'Error adding leader. Please check the form.')
            return redirect('group_detail', group_id=group.id)
        
        elif 'edit_leader' in request.POST:
            role_id = request.POST.get('role_id')
            try:
                role = GroupRole.objects.get(pk=role_id, group=group)
                role.custom_label = request.POST.get('custom_label', role.custom_label)
                role.can_post = bool(request.POST.get('can_post'))
                role.can_manage_leadership = bool(request.POST.get('can_manage_leadership'))
                role.save()
                messages.success(request, 'Leader updated successfully.')
            except GroupRole.DoesNotExist:
                messages.error(request, 'Leader not found.')
            return redirect('group_detail', group_id=group.id)
        
        elif 'remove_leader' in request.POST:
            role_id = request.POST.get('role_id')
            try:
                role = GroupRole.objects.get(pk=role_id, group=group)
                role.delete()
                messages.success(request, 'Leader removed successfully.')
            except GroupRole.DoesNotExist:
                messages.error(request, 'Leader not found.')
            return redirect('group_detail', group_id=group.id)
    
    # Get Telegram feed for this group (if channel set), else default
    telegram_channel = group.telegram_channel
    telegram_feed = get_telegram_feed(telegram_channel)

    # Leadership roles and form
    leadership_roles = GroupRole.objects.filter(group=group).select_related('user')
    leadership_form = GroupRoleForm(group=group)
    group_banned_users = []
    is_banned_from_group = False
    group_ban_message = None
    if request.user.is_authenticated:
        is_banned_from_group = user_is_banned_from_group(request.user, group)
        if is_banned_from_group:
            group_ban_message = f'You are banned from RSVPing to events hosted by {group.name}.'
    if can_manage_bans:
        group_banned_users = (
            BannedUser.objects.filter(group=group)
            .select_related('user__profile', 'banned_by__profile')
            .order_by('-banned_at')
        )
    
    context = {
        'group': group,
        'organizers': organizers,
        'assistants': assistants,
        'upcoming_events': upcoming_events,
        'past_events': past_events,
        'can_edit_group': can_edit_group,
        'can_manage_bans': can_manage_bans,
        'can_post': can_post,
        'group_banned_users': group_banned_users,
        'is_banned_from_group': is_banned_from_group,
        'group_ban_message': group_ban_message,
        'telegram_feed': telegram_feed,
        'leadership_roles': leadership_roles,
        'leadership_form': leadership_form,
        'can_manage_leadership': can_edit_group,  # or use your own logic
        'embed_title': group.name,
        'embed_description': group_embed_description(group, len(upcoming_events)),
        'embed_image_path': (
            reverse('group_embed_image', args=[group.id])
            + '?v=' + group_embed_token(group, len(upcoming_events))
        ),
    }
    
    return render(request, 'events/group_detail.html', context)

@login_required
def manage_group_leadership(request, group_id):
    group = get_object_or_404(Group, pk=group_id)
    user_roles = GroupRole.objects.filter(group=group, user=request.user)
    can_manage = user_roles.filter(can_manage_leadership=True).exists() or request.user.is_superuser
    if not can_manage:
        return HttpResponseForbidden('You do not have permission to manage leadership.')

    if request.method == 'POST':
        if 'add_leader' in request.POST:
            form = GroupRoleForm(request.POST, group=group)
            if form.is_valid():
                role = form.save(commit=False)
                role.group = group
                # If this is the first leader for the group, give all permissions
                if GroupRole.objects.filter(group=group).count() == 0:
                    role.can_post = True
                    role.can_manage_leadership = True
                role.save()
                messages.success(request, 'Leader added successfully.')
            else:
                messages.error(request, 'Error adding leader. Please check the form.')
            return redirect('group_detail', group_id=group.id)
        elif 'edit_leader' in request.POST:
            role_id = request.POST.get('role_id')
            role = get_object_or_404(GroupRole, pk=role_id, group=group)
            form = GroupRoleForm(request.POST, instance=role, group=group)
            if form.is_valid():
                form.save()
                return JsonResponse({'success': True, 'msg': 'Leader updated successfully.'})
            else:
                return JsonResponse({'success': False, 'errors': form.errors})
        elif 'remove_leader' in request.POST:
            role_id = request.POST.get('role_id')
            role = get_object_or_404(GroupRole, pk=role_id, group=group)
            role.delete()
            return JsonResponse({'success': True, 'msg': 'Leader removed successfully.'})
    else:
        roles = GroupRole.objects.filter(group=group).select_related('user')
        form = GroupRoleForm(group=group)
        return render(request, 'events/leadership_editor.html', {'group': group, 'roles': roles, 'form': form, 'can_manage': can_manage})

def groups_list(request):
    search_query = request.GET.get('search', '').strip()
    now = timezone.now()
    upcoming_filter = models.Q(event__status='active') & Event.active_not_ended_q(now, prefix='event__')
    groups = Group.objects.annotate(
        upcoming_count=models.Count('event', filter=upcoming_filter, distinct=True),
    )
    group_count = groups.count()
    groups_with_upcoming = groups.filter(upcoming_count__gt=0).count()
    if search_query:
        groups = groups.filter(
            models.Q(name__icontains=search_query) |
            models.Q(description__icontains=search_query)
        )
    groups = groups.order_by('name')
    paginator = Paginator(groups, 9)  # 9 groups per page
    page = request.GET.get('page', 1)
    try:
        paginated_groups = paginator.page(page)
    except PageNotAnInteger:
        paginated_groups = paginator.page(1)
    except EmptyPage:
        paginated_groups = paginator.page(paginator.num_pages)
    context = {
        'groups': paginated_groups,
        'search_query': search_query,
        'group_count': group_count,
        'groups_with_upcoming': groups_with_upcoming,
    }
    return render(request, 'events/groups_list.html', context)

def event_calendar(request):
    year = int(request.GET.get('year', timezone.now().year))
    month = int(request.GET.get('month', timezone.now().month))
    filter_adult = request.GET.get('adult', 'false')
    filter_group = request.GET.get('group', '').strip()

    calendar.setfirstweekday(calendar.SUNDAY)
    cal = calendar.monthcalendar(year, month)
    month_name = calendar.month_name[month]

    start_date = datetime(year, month, 1).date()
    if month == 12:
        end_date = datetime(year + 1, 1, 1).date()
    else:
        end_date = datetime(year, month + 1, 1).date()

    selected_date = None
    day_param = request.GET.get('day', '').strip()
    if day_param:
        try:
            day = int(day_param)
            selected_date = datetime(year, month, day).date()
        except (TypeError, ValueError):
            selected_date = None

    events_qs = Event.objects.filter(
        Event.overlaps_date_range_q(start_date, end_date),
        status='active',
    ).select_related('group').annotate(
        confirmed_count=models.Count('rsvps', filter=models.Q(rsvps__status='confirmed'))
    ).order_by('date', 'start_time')

    if filter_adult == 'false':
        events_qs = events_qs.exclude(age_restriction__in=['adult', 'mature'])

    calendar_groups = Group.objects.filter(
        id__in=events_qs.values_list('group_id', flat=True).distinct()
    ).order_by('name')

    calendar_groups_options = [
        {
            'value': str(group.id),
            'text': group.name,
            'logo': f'data:image/png;base64,{group.logo_base64}' if group.logo_base64 else '',
        }
        for group in calendar_groups
    ]

    if filter_group:
        events_qs = events_qs.filter(group_id=filter_group)

    month_events = list(events_qs)
    if request.user.is_authenticated and month_events:
        user_rsvps = RSVP.objects.filter(
            user=request.user,
            event_id__in=[event.id for event in month_events],
        )
        rsvp_by_event = {rsvp.event_id: rsvp for rsvp in user_rsvps}
        for event in month_events:
            rsvp = rsvp_by_event.get(event.id)
            event.user_rsvp_list = [rsvp] if rsvp else []
    else:
        for event in month_events:
            event.user_rsvp_list = []

    events_by_date = {}
    month_last_day = end_date - timedelta(days=1)
    for event in month_events:
        span_start = max(event.date, start_date)
        span_end = min(event.effective_end_date, month_last_day)
        current = span_start
        while current <= span_end:
            date_key = current.strftime('%Y-%m-%d')
            events_by_date.setdefault(date_key, []).append(event)
            current += timedelta(days=1)

    prev_month = month - 1 if month > 1 else 12
    prev_year = year if month > 1 else year - 1
    next_month = month + 1 if month < 12 else 1
    next_year = year if month < 12 else year + 1

    eastern = pytz.timezone('America/New_York')
    today = timezone.now().astimezone(eastern).date()

    context = {
        'calendar': cal,
        'month_name': month_name,
        'year': year,
        'month': month,
        'month_events': month_events,
        'month_event_count': len(month_events),
        'events_by_date': events_by_date,
        'prev_month': prev_month,
        'prev_year': prev_year,
        'next_month': next_month,
        'next_year': next_year,
        'today': today,
        'selected_date': selected_date,
        'filter_adult': filter_adult,
        'filter_group': filter_group,
        'calendar_groups_options': calendar_groups_options,
    }

    return render(request, 'events/event_calendar.html', context)

@login_required
def rsvp_answers(request, event_id, user_id):
    from .models import RSVP, Event
    event = Event.objects.get(pk=event_id)
    is_organizer = (request.user == event.organizer) or request.user.is_superuser
    if not is_organizer:
        return JsonResponse({'error': 'Forbidden'}, status=403)
    try:
        rsvp = RSVP.objects.get(event=event, user_id=user_id)
        data = {
            'question1_text': event.question1_text,
            'question1': rsvp.question1,
            'question2_text': event.question2_text,
            'question2': rsvp.question2,
            'question3_text': event.question3_text,
            'question3': rsvp.question3,
        }
        return JsonResponse(data)
    except RSVP.DoesNotExist:
        return JsonResponse({'error': 'RSVP not found'}, status=404)

@csrf_exempt
def telegram_bot_webhook(request):
    if request.method != 'POST':
        return JsonResponse({'ok': True})
    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'})
    message = data.get('message', {})
    chat = message.get('chat', {})
    chat_id = str(chat.get('id'))
    text = message.get('text', '')

    from django.utils import timezone
    today = timezone.now().date()

    def send_telegram_message(chat_id, text, parse_mode=None, reply_markup=None):
        token = os.environ.get('TELEGRAM_BOT_TOKEN')
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = {"chat_id": chat_id, "text": text}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if reply_markup:
            payload["reply_markup"] = reply_markup
        resp = requests.post(url, json=payload)
        print(resp.text)

    # Try to find a group for this chat_id
    group = Group.objects.filter(telegram_webhook_channel=chat_id).first()

    # Get Telegram username if available
    username = None
    if 'from' in message and message['from'].get('username'):
        username = message['from']['username']
    elif 'callback_query' in data and data['callback_query']['from'].get('username'):
        username = data['callback_query']['from']['username']

    # Handle callback queries for RSVP list, show all groups, and RSVP menu/actions
    if "callback_query" in data:
        callback = data["callback_query"]
        chat_id = callback["message"]["chat"]["id"]
        data_str = callback["data"]
        from events.models import RSVP
        from users.models import Profile
        # Show all groups
        if data_str == "show_all_groups":
            events = Event.objects.filter(date__gte=today).order_by('date')[:10]
            msg = "<b>Upcoming Events (All Groups)</b>\n\n"
            keyboard = []
            if events:
                for event in events:
                    url = f"https://{request.get_host()}{event.get_absolute_url()}"
                    keyboard.append([
                        {"text": event.title, "callback_data": f"rsvplist_{event.id}"},
                        {"text": "RSVP", "callback_data": f"rsvp_menu_{event.id}"}
                    ])
                    msg += f"• <a href='{url}'>{event.title}</a> — <code>{event.date.strftime('%m/%d/%Y')}</code>\n"
            else:
                msg += "No events found."
            send_telegram_message(chat_id, msg, parse_mode="HTML", reply_markup={"inline_keyboard": keyboard})
            return JsonResponse({'ok': True})
        # RSVP menu
        if data_str.startswith("rsvp_menu_"):
            event_id = data_str.split("_", 2)[2]
            try:
                event = Event.objects.get(id=event_id, date__gte=today)
            except Event.DoesNotExist:
                send_telegram_message(chat_id, "Event not found.")
                return JsonResponse({'ok': True})
            if event.rsvps_locked:
                send_telegram_message(chat_id, RSVP_LOCK_MESSAGE)
                return JsonResponse({'ok': True})
            # Find user by Telegram username
            user = None
            if username:
                try:
                    profile = Profile.objects.get(telegram_username=username)
                    user = profile.user
                except Profile.DoesNotExist:
                    pass
            # Check if user already RSVP'd
            existing_rsvp = RSVP.objects.filter(event=event, user=user).first() if user else None
            if event.signups_closed and not existing_rsvp:
                send_telegram_message(chat_id, rsvp_signup_block_message(event))
                return JsonResponse({'ok': True})
            # Check if event is full
            confirmed_count = RSVP.objects.filter(event=event, status='confirmed').count()
            is_full = event.capacity is not None and confirmed_count >= event.capacity
            # Build RSVP options
            keyboard = []
            if existing_rsvp:
                keyboard.append([{"text": "Remove RSVP", "callback_data": f"rsvp_remove_{event.id}"}])
                if event.signups_closed:
                    menu_text = (
                        f"RSVPs are closed for <b>{event.title}</b>. "
                        "You can still remove your RSVP."
                    )
                else:
                    menu_text = (
                        f"You have already RSVPed to <b>{event.title}</b>. "
                        "Remove your RSVP first if you want to change it."
                    )
                send_telegram_message(
                    chat_id,
                    menu_text,
                    parse_mode="HTML",
                    reply_markup={"inline_keyboard": keyboard},
                )
                return JsonResponse({'ok': True})
            keyboard.append([
                {"text": "✅ Confirm", "callback_data": f"rsvp_confirm_{event.id}"},
                {"text": "❔ Maybe", "callback_data": f"rsvp_maybe_{event.id}"},
                {"text": "🚫 Not Attending", "callback_data": f"rsvp_no_{event.id}"}
            ])
            if is_full and event.waitlist_enabled:
                keyboard.append([{"text": "⏳ Waitlist", "callback_data": f"rsvp_waitlist_{event.id}"}])
            send_telegram_message(chat_id, f"<b>Choose your RSVP status for</b> <i>{event.title}</i>", parse_mode="HTML", reply_markup={"inline_keyboard": keyboard})
            return JsonResponse({'ok': True})
        # RSVP actions
        for status in ["confirm", "maybe", "no", "waitlist", "remove"]:
            if data_str.startswith(f"rsvp_{status}_"):
                event_id = data_str.split("_", 2)[2]
                try:
                    event = Event.objects.get(id=event_id, date__gte=today)
                except Event.DoesNotExist:
                    send_telegram_message(chat_id, "Event not found.")
                    return JsonResponse({'ok': True})
                if event.rsvps_locked:
                    send_telegram_message(chat_id, RSVP_LOCK_MESSAGE)
                    return JsonResponse({'ok': True})
                if status != 'remove' and event.signups_closed:
                    send_telegram_message(chat_id, rsvp_signup_block_message(event))
                    return JsonResponse({'ok': True})
                # Find user by Telegram username
                user = None
                if username:
                    try:
                        profile = Profile.objects.get(telegram_username=username)
                        user = profile.user
                    except Profile.DoesNotExist:
                        send_telegram_message(chat_id, "You must link your Telegram username in your FURsvp profile to RSVP.")
                        return JsonResponse({'ok': True})
                if not user:
                    send_telegram_message(chat_id, "You must link your Telegram username in your FURsvp profile to RSVP.")
                    return JsonResponse({'ok': True})
                if status == "remove":
                    deleted, _ = RSVP.objects.filter(event=event, user=user).delete()
                    if deleted:
                        send_telegram_message(chat_id, "Your RSVP has been removed.")
                    else:
                        send_telegram_message(chat_id, "You do not have an RSVP for this event.")
                    return JsonResponse({'ok': True})
                # Set RSVP status
                desired_status = 'not_attending' if status == 'no' else ('waitlisted' if status == 'waitlist' else ('maybe' if status == 'maybe' else 'confirmed'))
                rsvp, created = RSVP.objects.get_or_create(event=event, user=user, defaults={'status': desired_status})
                if not created:
                    send_telegram_message(chat_id, f"You have already RSVPed to <b>{event.title}</b>. Remove your RSVP first if you want to change it.", parse_mode="HTML")
                    return JsonResponse({'ok': True})

                # Enforce capacity rules for confirmed status
                if desired_status == 'confirmed':
                    confirmed_qs = RSVP.objects.filter(event=event, status='confirmed')
                    if rsvp.pk:
                        confirmed_qs = confirmed_qs.exclude(pk=rsvp.pk)
                    if event.capacity is not None and confirmed_qs.count() >= event.capacity:
                        if event.waitlist_enabled:
                            rsvp.status = 'waitlisted'
                            rsvp.save()
                            send_telegram_message(chat_id, f"Event is full — you've been added to the waitlist for <b>{event.title}</b>.", parse_mode="HTML")
                            return JsonResponse({'ok': True})
                        else:
                            rsvp.delete()
                            send_telegram_message(chat_id, f"Cannot confirm — <b>{event.title}</b> is at capacity.", parse_mode="HTML")
                            return JsonResponse({'ok': True})

                # Build the user-facing status text
                display_text = 'Waitlisted' if desired_status == 'waitlisted' else (desired_status.capitalize() if desired_status != 'not_attending' else 'Not Attending')
                send_telegram_message(chat_id, f"Your RSVP status for <b>{event.title}</b> is now <b>{display_text}</b>.", parse_mode="HTML")
                return JsonResponse({'ok': True})
        # RSVP list (unchanged)
        if data_str.startswith("rsvplist_"):
            event_id = data_str.split("_", 1)[1]
            if group:
                event = Event.objects.filter(id=event_id, group=group, date__gte=today).first()
            else:
                event = Event.objects.filter(id=event_id, date__gte=today).first()
            if not event:
                send_telegram_message(chat_id, "Event not found.")
            else:
                show_all = bool(group)
                if not show_all and not event.attendee_list_public:
                    send_telegram_message(chat_id, "The group organizer has hidden RSVPs from the public view.")
                else:
                    rsvps = RSVP.objects.filter(event=event, status='confirmed')
                    names = [r.user.profile.get_display_name() if r.user and hasattr(r.user, 'profile') else (r.user.username if r.user else r.name or 'Anonymous') for r in rsvps]
                    if names:
                        msg = f"<b>RSVP'd Users for</b> <i>{event.title}</i>\n\n" + "\n".join([f"• {name}" for name in names])
                    else:
                        msg = f"<b>RSVP'd Users for</b> <i>{event.title}</i>\n\n<em>No RSVPs yet.</em>"
                    send_telegram_message(chat_id, msg, parse_mode="HTML")
            return JsonResponse({'ok': True})

    if text.startswith('/event'):
        parts = text.split()
        if len(parts) == 1:
            # List upcoming events for this group if found, else all
            if group:
                events = Event.objects.filter(group=group, date__gte=today).order_by('date')[:10]
            else:
                events = Event.objects.filter(date__gte=today).order_by('date')[:10]
            msg = "<b>Upcoming Events</b>\n\n"
            keyboard = []
            if events:
                for event in events:
                    url = f"https://{request.get_host()}{event.get_absolute_url()}"
                    keyboard.append([
                        {"text": event.title, "callback_data": f"rsvplist_{event.id}"},
                        {"text": "RSVP", "callback_data": f"rsvp_menu_{event.id}"}
                    ])
                    msg += f"• <a href='{url}'>{event.title}</a> — <code>{event.date.strftime('%m/%d/%Y')}</code>\n"
            else:
                msg += "No events found for this group."
            # Always add the Show All Groups button if in a group
            if group:
                keyboard.append([{"text": "Show All Groups", "callback_data": "show_all_groups"}])
            reply_markup = {"inline_keyboard": keyboard}
            send_telegram_message(chat_id, msg, parse_mode="HTML", reply_markup=reply_markup)
        else:
            event_id = parts[1]
            if group:
                event = Event.objects.filter(id=event_id, group=group, date__gte=today).first()
            else:
                event = Event.objects.filter(id=event_id, date__gte=today).first()
            if not event:
                send_telegram_message(chat_id, "No event found.")
            else:
                url = f"https://{request.get_host()}{event.get_absolute_url()}"
                msg = f"<b>{event.title}</b>\nDate: <code>{event.date.strftime('%m/%d/%Y')}</code>\n<a href='{url}'>View Event</a>\n\n{event.description or ''}"
                send_telegram_message(chat_id, msg, parse_mode="HTML")

    return JsonResponse({'ok': True})

# RSVP by Telegram username endpoint
@require_GET
@ensure_csrf_cookie
def rsvp_telegram(request, event_id):
    username = request.GET.get('username')
    if not username:
        return HttpResponse('Missing Telegram username.', status=400)
    try:
        profile = Profile.objects.get(telegram_username=username)
    except Profile.DoesNotExist:
        return HttpResponse('No user with that Telegram username is registered.', status=404)
    try:
        event = Event.objects.get(id=event_id)
    except Event.DoesNotExist:
        return HttpResponse('Event not found.', status=404)
    if event.signups_closed:
        return HttpResponse(rsvp_signup_block_message(event), status=403)
    if user_is_banned_from_event(profile.user, event):
        return HttpResponse('You are banned from RSVPing to this event.', status=403)
    from events.models import RSVP
    rsvp, created = RSVP.objects.get_or_create(event=event, user=profile.user, defaults={'status': 'confirmed'})
    if not created:
        return HttpResponse('You have already RSVP\'d to this event.', status=200)
    return HttpResponse('RSVP successful! You are now confirmed for this event.', status=200)

def blog(request):
    profile = request.GET.get('profile', 'fursvp.org')
    bluesky_feed = get_bluesky_feed(profile=profile, limit=10)
    context = {
        'bluesky_feed': bluesky_feed,
        'bluesky_profile': profile,
    }
    return render(request, 'events/blog.html', context)


def _event_not_ended_filter(now):
    return Event.active_not_ended_q(now, prefix='event__')


@login_required
def my_rsvps(request):
    now = timezone.now()
    base_qs = RSVP.objects.filter(user=request.user).select_related('event', 'event__group')
    not_ended = _event_not_ended_filter(now)

    upcoming_rsvps = base_qs.filter(not_ended).order_by('event__date', 'event__start_time')
    past_rsvps = base_qs.exclude(not_ended).order_by('-event__date', '-event__start_time')

    return render(request, 'events/my_rsvps.html', {
        'upcoming_rsvps': upcoming_rsvps,
        'past_rsvps': past_rsvps,
    })


def _user_can_manage_event(user, event):
    if user == event.organizer or user.is_superuser:
        return True
    if not event.group:
        return False
    if GroupRole.objects.filter(user=user, group=event.group).exists():
        return True
    return GroupDelegation.objects.filter(delegated_user=user, group=event.group).exists()


def _ordered_organizer_rsvps(event, order_param=None):
    """Return confirmed/waitlisted RSVPs in badge order (custom or RSVP timestamp)."""
    base_qs = (
        event.rsvps.filter(status__in=['confirmed', 'waitlisted'])
        .select_related('user__profile')
    )
    if not order_param:
        return list(base_qs.order_by('timestamp'))

    try:
        ids = [int(x) for x in order_param.split(',') if x.strip()]
    except ValueError:
        return list(base_qs.order_by('timestamp'))

    rsvp_map = {rsvp.id: rsvp for rsvp in base_qs}
    ordered = [rsvp_map[rsvp_id] for rsvp_id in ids if rsvp_id in rsvp_map]
    seen = {rsvp.id for rsvp in ordered}
    for rsvp in base_qs.order_by('timestamp'):
        if rsvp.id not in seen:
            ordered.append(rsvp)
    return ordered


def _rsvp_attendee_name(rsvp):
    if rsvp.user:
        profile = rsvp.user.profile if hasattr(rsvp.user, 'profile') else None
        return profile.get_display_name() if profile else rsvp.user.username
    return rsvp.name or 'Anonymous'


@login_required
def export_attendees_csv(request, event_id):
    """Export attendee data as CSV"""
    import csv

    event = get_object_or_404(Event, pk=event_id)

    if not _user_can_manage_event(request.user, event):
        return HttpResponseForbidden("You don't have permission to export attendees.")

    response = HttpResponse(content_type='text/csv')
    safe_title = event.title.replace(' ', '_')
    response['Content-Disposition'] = f'attachment; filename="attendees_{safe_title}_{event.date}.csv"'

    headers = [
        'Badge Number', 'Name', 'Username', 'Status', 'Email', 'Telegram', 'Discord',
        'Accessibility Needs', 'Rank/Role', 'RSVP Date',
    ]
    question_fields = []
    for idx, text in enumerate(
        (event.question1_text, event.question2_text, event.question3_text), start=1
    ):
        if text and text.strip():
            headers.append(text.strip())
            question_fields.append(f'question{idx}')

    writer = csv.writer(response)
    writer.writerow(headers)

    rsvps = _ordered_organizer_rsvps(event, request.GET.get('order'))

    for idx, rsvp in enumerate(rsvps, start=1):
        if rsvp.user:
            profile = rsvp.user.profile if hasattr(rsvp.user, 'profile') else None
            email = rsvp.user.email
            telegram = profile.telegram_username if profile else ''
            discord = profile.discord_username if profile else ''
        else:
            email = ''
            telegram = ''
            discord = ''

        row = [
            idx,
            _rsvp_attendee_name(rsvp),
            rsvp.user.username if rsvp.user else '',
            rsvp.get_status_display(),
            email,
            telegram,
            discord,
            'Yes' if rsvp.accessibility_needs else 'No',
            rsvp.custom_rank or '',
            rsvp.timestamp.strftime('%Y-%m-%d %H:%M') if rsvp.timestamp else '',
        ]
        for field in question_fields:
            row.append(getattr(rsvp, field) or '')
        writer.writerow(row)

    return response

# US Letter label layouts. Pitches and margins match Avery sheet specs.
BADGE_LABEL_TEMPLATES = {
    '5162': {
        'name': 'Avery 5162',
        'dimensions': '4" × 1⅓"',
        'layout': '2 × 7',
        'cols': 2,
        'rows': 7,
        'width': 4.0,
        'height': 4.0 / 3.0,
        'h_pitch': 4.188,
        'v_pitch': 4.0 / 3.0,
        'left': 0.156,
        'top': 0.833,
        'name_fonts': (28, 20, 16),
        'rank_font': 11,
        'meta_font': 12,
        'qr': 0.30,
        'corner': 12,
        'top_pad': 10,
        'edge': 0.12,
        'text_inset': 0.4,
    },
    '5161': {
        'name': 'Avery 5161',
        'dimensions': '4" × 1"',
        'layout': '2 × 10',
        'cols': 2,
        'rows': 10,
        'width': 4.0,
        'height': 1.0,
        'h_pitch': 4.188,
        'v_pitch': 1.0,
        'left': 0.156,
        'top': 0.5,
        'name_fonts': (18, 14, 12),
        'rank_font': 9,
        'meta_font': 8,
        'qr': 0.30,
        'corner': 6,
        'top_pad': 4,
        'edge': 0.08,
        'text_inset': 0.42,
    },
    '5160': {
        'name': 'Avery 5160',
        'dimensions': '2.625" × 1"',
        'layout': '3 × 10',
        'cols': 3,
        'rows': 10,
        'width': 2.625,
        'height': 1.0,
        'h_pitch': 2.75,
        'v_pitch': 1.0,
        'left': 0.1875,
        'top': 0.5,
        'name_fonts': (14, 11, 9),
        'rank_font': 8,
        'meta_font': 7,
        'qr': 0.26,
        'corner': 4,
        'top_pad': 3,
        'edge': 0.05,
        'text_inset': 0.34,
    },
}


def _badge_template(key):
    return BADGE_LABEL_TEMPLATES.get(key) or BADGE_LABEL_TEMPLATES['5162']


def badge_template_choices():
    return [
        {'key': key, **{field: spec[field] for field in ('name', 'dimensions', 'layout')}}
        for key, spec in BADGE_LABEL_TEMPLATES.items()
    ]


@login_required
def generate_badges(request, event_id):
    """Generate printable name-badge labels for an Avery sheet size."""
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.units import inch
    from reportlab.pdfgen import canvas
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from io import BytesIO
    import qrcode

    try:
        fonts_dir = os.path.join(settings.BASE_DIR, 'static', 'fonts')
        baloo2_bold_path = os.path.join(fonts_dir, 'Baloo2-Bold.ttf')
        baloo2_extrabold_path = os.path.join(fonts_dir, 'Baloo2-ExtraBold.ttf')

        if os.path.exists(baloo2_bold_path):
            pdfmetrics.registerFont(TTFont('Baloo2-Bold', baloo2_bold_path))
        if os.path.exists(baloo2_extrabold_path):
            pdfmetrics.registerFont(TTFont('Baloo2-ExtraBold', baloo2_extrabold_path))
            name_font = 'Baloo2-ExtraBold'
        else:
            name_font = 'Baloo2-Bold'

        font_name = 'Baloo2-Bold'
        if not os.path.exists(baloo2_bold_path):
            font_name = 'Helvetica-Bold'
            name_font = 'Helvetica-Bold'
    except Exception:
        font_name = 'Helvetica-Bold'
        name_font = 'Helvetica-Bold'

    event = get_object_or_404(Event, pk=event_id)

    if not _user_can_manage_event(request.user, event):
        return HttpResponseForbidden("You don't have permission to generate badges.")

    rsvps = _ordered_organizer_rsvps(event, request.GET.get('order'))
    if not rsvps:
        messages.error(request, 'No attendees to print. Badges need at least one confirmed or waitlisted RSVP.')
        return redirect('organizer_tools', event_id=event.id)

    template_key = request.GET.get('template', '5162')
    spec = _badge_template(template_key)
    if template_key not in BADGE_LABEL_TEMPLATES:
        template_key = '5162'

    safe_title = ''.join(ch if ch.isalnum() or ch in ('-', '_') else '_' for ch in event.title)[:60]
    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="badge_labels_{safe_title}_{template_key}.pdf"'

    p = canvas.Canvas(response, pagesize=letter)
    width, height = letter

    labels_per_row = spec['cols']
    labels_per_col = spec['rows']
    badge_width = spec['width'] * inch
    badge_height = spec['height'] * inch
    horizontal_pitch = spec['h_pitch'] * inch
    vertical_pitch = spec['v_pitch'] * inch
    left_margin = spec['left'] * inch
    top_margin = spec['top'] * inch
    qr_size = spec['qr'] * inch
    corner = spec['corner']
    top_pad = spec['top_pad']
    edge = spec['edge'] * inch
    text_inset = spec['text_inset'] * inch

    for idx, rsvp in enumerate(rsvps):
        if idx > 0 and idx % (labels_per_row * labels_per_col) == 0:
            p.showPage()

        col = idx % labels_per_row
        row = (idx // labels_per_row) % labels_per_col
        x = left_margin + col * horizontal_pitch
        y = height - top_margin - (row * vertical_pitch) - badge_height

        name = _rsvp_attendee_name(rsvp)
        badge_num = idx + 1

        check_in_url = request.build_absolute_uri(reverse('checkin_attendee', kwargs={'event_id': event.id, 'rsvp_id': rsvp.id}))
        qr = qrcode.QRCode(version=1, box_size=3, border=1)
        qr.add_data(check_in_url)
        qr.make(fit=True)
        qr_img = qr.make_image(fill_color='black', back_color='white')

        qr_buffer = BytesIO()
        qr_img.save(qr_buffer, format='PNG')
        qr_buffer.seek(0)
        qr_reader = ImageReader(qr_buffer)

        p.drawImage(qr_reader, x + corner, y + badge_height - qr_size - top_pad, qr_size, qr_size)

        # Draw accessibility indicator if needed (same as prior behavior)
        if rsvp.accessibility_needs:
            from svglib.svglib import svg2rlg
            from reportlab.graphics import renderPDF
            icon_size = qr_size
            icon_x = x + corner + qr_size + 6
            icon_y = y + badge_height - qr_size - top_pad

            # Draw black background
            p.setFillColorRGB(0, 0, 0)
            p.rect(icon_x, icon_y, icon_size, icon_size, fill=1, stroke=0)

            try:
                svg_path = os.path.join(settings.BASE_DIR, 'static', 'accessible.svg')
                if os.path.exists(svg_path):
                    drawing = svg2rlg(svg_path)
                    if drawing:
                        from reportlab.graphics.shapes import Path
                        from reportlab.lib import colors

                        def make_white(group):
                            for item in group.contents:
                                if hasattr(item, 'fillColor'):
                                    item.fillColor = colors.white
                                if hasattr(item, 'strokeColor'):
                                    item.strokeColor = colors.white
                                if hasattr(item, 'contents'):
                                    make_white(item)

                        make_white(drawing)

                        target_size = icon_size * 1.25
                        scale_factor = target_size / max(drawing.width, drawing.height)
                        scaled_width = drawing.width * scale_factor
                        scaled_height = drawing.height * scale_factor
                        offset_x = (icon_size - scaled_width) / 2
                        offset_y = (icon_size - scaled_height) / 2

                        drawing.width = scaled_width
                        drawing.height = scaled_height
                        drawing.scale(scale_factor, scale_factor)
                        renderPDF.draw(drawing, p, icon_x + offset_x, icon_y + offset_y)
                else:
                    p.saveState()
                    p.setFillColorRGB(1, 1, 1)
                    center_x = icon_x + icon_size / 2
                    center_y = icon_y + icon_size / 2
                    p.circle(center_x + icon_size * 0.12, center_y + icon_size * 0.25, icon_size * 0.13, fill=1)
                    p.setLineWidth(icon_size * 0.10)
                    p.line(center_x - icon_size * 0.20, center_y + icon_size * 0.08,
                           center_x + icon_size * 0.30, center_y + icon_size * 0.08)
                    p.circle(center_x + icon_size * 0.02, center_y - icon_size * 0.08, icon_size * 0.24, fill=0, stroke=1)
                    p.restoreState()
            except Exception as e:
                p.saveState()
                p.setFillColorRGB(1, 1, 1)
                center_x = icon_x + icon_size / 2
                center_y = icon_y + icon_size / 2
                p.circle(center_x + icon_size * 0.12, center_y + icon_size * 0.25, icon_size * 0.13, fill=1)
                p.setLineWidth(icon_size * 0.10)
                p.line(center_x - icon_size * 0.20, center_y + icon_size * 0.08,
                       center_x + icon_size * 0.30, center_y + icon_size * 0.08)
                p.circle(center_x + icon_size * 0.02, center_y - icon_size * 0.08, icon_size * 0.24, fill=0, stroke=1)
                p.restoreState()

        p.setFillColorRGB(0, 0, 0)
        available = badge_width - text_inset
        font_size = spec['name_fonts'][0]
        p.setFont(name_font, font_size)
        text_width = p.stringWidth(name, name_font, font_size)

        for smaller in spec['name_fonts'][1:]:
            if text_width <= available:
                break
            font_size = smaller
            p.setFont(name_font, font_size)
            text_width = p.stringWidth(name, name_font, font_size)

        if text_width > available:
            truncated = name
            while truncated and p.stringWidth(truncated + '...', name_font, font_size) > available:
                truncated = truncated[:-1]
            name = truncated + '...' if truncated else '...'

        name_x = x + (badge_width / 2)
        name_y = y + (badge_height / 2) - (font_size * 0.3)
        if rsvp.custom_rank:
            name_y += font_size * 0.15
        p.drawCentredString(name_x, name_y, name)

        if rsvp.custom_rank:
            rank_font_size = spec['rank_font']
            p.setFont(font_name, rank_font_size)
            rank_label = rsvp.custom_rank.upper()
            if p.stringWidth(rank_label, font_name, rank_font_size) > available:
                while rank_label and p.stringWidth(rank_label + '...', font_name, rank_font_size) > available:
                    rank_label = rank_label[:-1]
                rank_label = (rank_label + '...') if rank_label else '...'
            p.drawCentredString(name_x, name_y - font_size * 0.55, rank_label)

        p.setFont(font_name, spec['meta_font'])
        status_label = rsvp.get_status_display().upper()
        p.drawString(x + edge, y + edge, f'{badge_num}')
        p.drawString(
            x + badge_width - p.stringWidth(status_label, font_name, spec['meta_font']) - edge,
            y + edge,
            status_label,
        )

    p.save()
    return response

@login_required
def checkin_attendee(request, event_id, rsvp_id):
    """Check-in page accessible via QR code on badges"""
    event = get_object_or_404(Event, pk=event_id)
    rsvp = get_object_or_404(RSVP, pk=rsvp_id, event=event)
    
    # Check permissions
    is_organizer = request.user == event.organizer or request.user.is_superuser
    can_access_group = False
    if event.group:
        can_access_group = GroupRole.objects.filter(user=request.user, group=event.group).exists()
        if not can_access_group:
            can_access_group = GroupDelegation.objects.filter(delegated_user=request.user, group=event.group).exists()
    
    if not (is_organizer or can_access_group):
        return HttpResponseForbidden("You don't have permission to check in attendees.")
    
    if request.method == 'POST':
        # Mark as checked in (we'll add a checked_in field to RSVP model)
        # For now, just show success message
        messages.success(request, f'Successfully checked in {rsvp.user.profile.get_display_name() if rsvp.user and hasattr(rsvp.user, "profile") else rsvp.name}')
        return redirect('event_detail', event_id=event.id)
    
    context = {
        'event': event,
        'rsvp': rsvp,
        'attendee_name': rsvp.user.profile.get_display_name() if rsvp.user and hasattr(rsvp.user, 'profile') else (rsvp.name or 'Anonymous'),
    }
    return render(request, 'events/checkin.html', context)

@login_required
def generate_checkin_sheet(request, event_id):
    """Generate a printable check-in sheet with names and checkboxes"""
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.units import inch
    from reportlab.pdfgen import canvas
    from reportlab.lib import colors
    
    event = get_object_or_404(Event, pk=event_id)
    
    # Check permissions
    is_organizer = request.user == event.organizer or request.user.is_superuser
    can_access_group = False
    if event.group:
        can_access_group = GroupRole.objects.filter(user=request.user, group=event.group).exists()
        if not can_access_group:
            can_access_group = GroupDelegation.objects.filter(delegated_user=request.user, group=event.group).exists()
    
    if not (is_organizer or can_access_group):
        return HttpResponseForbidden("You don't have permission to generate check-in sheets.")

    rsvps = _ordered_organizer_rsvps(event, request.GET.get('order'))
    
    # Create PDF
    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="checkin_sheet_{event.title.replace(" ", "_")}.pdf"'
    
    p = canvas.Canvas(response, pagesize=letter)
    width, height = letter
    
    # Header
    p.setFont("Helvetica-Bold", 18)
    p.drawString(50, height - 50, f"Check-in Sheet: {event.title}")
    
    p.setFont("Helvetica", 12)
    p.drawString(50, height - 75, f"Date: {event.date.strftime('%B %d, %Y')}")
    p.drawString(50, height - 95, f"Total Attendees: {len(rsvps)}")
    
    # Draw line
    p.line(50, height - 105, width - 50, height - 105)
    
    # Starting position for attendee list
    y_position = height - 135
    line_height = 45  # Increased to accommodate more info
    checkbox_size = 18
    
    for idx, rsvp in enumerate(rsvps, start=1):
        # Check if we need a new page
        if y_position < 100:
            p.showPage()
            # Repeat header on new page
            p.setFont("Helvetica-Bold", 18)
            p.drawString(50, height - 50, f"Check-in Sheet: {event.title} (cont.)")
            p.line(50, height - 65, width - 50, height - 65)
            y_position = height - 95
        
        # Draw checkbox
        p.rect(50, y_position - checkbox_size + 4, checkbox_size, checkbox_size)
        
        # Get attendee info
        if rsvp.user:
            profile = rsvp.user.profile if hasattr(rsvp.user, 'profile') else None
            name = profile.get_display_name() if profile else rsvp.user.username
            email = rsvp.user.email
            discord = profile.discord_username if profile else None
            telegram = profile.telegram_username if profile else None
        else:
            name = rsvp.name or 'Anonymous'
            email = ''
            discord = None
            telegram = None
        
        # Draw badge number
        p.setFont("Helvetica-Bold", 12)
        p.drawString(80, y_position, f"#{idx}")
        
        # Draw name
        p.setFont("Helvetica-Bold", 14)
        name_display = name[:45]  # Truncate if too long
        
        # Add custom rank badge if present
        if rsvp.custom_rank:
            name_display += f"  [{rsvp.custom_rank}]"
        
        p.drawString(120, y_position, name_display[:55])
        
        # Draw status and email on second line
        p.setFont("Helvetica", 10)
        status_text = f"Status: {rsvp.get_status_display()}"
        if email:
            status_text += f"  |  {email[:35]}"
        p.drawString(120, y_position - 12, status_text)
        
        # Draw additional info on third line
        info_parts = []
        if rsvp.accessibility_needs:
            info_parts.append("♿ Accessibility")
        if discord:
            info_parts.append(f"Discord: {discord[:20]}")
        if telegram:
            info_parts.append(f"TG: @{telegram[:15]}")
        
        if info_parts:
            p.setFont("Helvetica", 9)
            p.drawString(120, y_position - 24, "  |  ".join(info_parts)[:70])
        
        y_position -= line_height
    
    p.save()
    return response

@login_required
def update_badge_settings(request, event_id, rsvp_id):
    """AJAX endpoint to update badge settings for an attendee"""
    if request.method != 'POST':
        return JsonResponse({'status': 'error', 'message': 'POST required'}, status=400)
    
    event = get_object_or_404(Event, pk=event_id)
    rsvp = get_object_or_404(RSVP, pk=rsvp_id, event=event)
    
    # Check permissions
    is_organizer = request.user == event.organizer or request.user.is_superuser
    can_access_group = False
    if event.group:
        can_access_group = GroupRole.objects.filter(user=request.user, group=event.group).exists()
        if not can_access_group:
            can_access_group = GroupDelegation.objects.filter(delegated_user=request.user, group=event.group).exists()
    
    if not (is_organizer or can_access_group):
        return JsonResponse({'status': 'error', 'message': 'Permission denied'}, status=403)
    
    # Update fields
    if 'accessibility_needs' in request.POST:
        rsvp.accessibility_needs = request.POST.get('accessibility_needs') == 'true'
    
    if 'custom_rank' in request.POST:
        custom_rank = request.POST.get('custom_rank', '').strip()
        rsvp.custom_rank = custom_rank if custom_rank else None
    
    rsvp.save()
    
    return JsonResponse({
        'status': 'success',
        'message': 'Badge settings updated',
        'accessibility_needs': rsvp.accessibility_needs,
        'custom_rank': rsvp.custom_rank or ''
    })

@login_required
def organizer_tools(request, event_id):
    """Organizer tools page for managing badges and exports"""
    event = get_object_or_404(Event, pk=event_id)
    
    # Check permissions
    is_organizer = request.user == event.organizer or request.user.is_superuser
    can_access_group = False
    if event.group:
        can_access_group = GroupRole.objects.filter(user=request.user, group=event.group).exists()
        if not can_access_group:
            can_access_group = GroupDelegation.objects.filter(delegated_user=request.user, group=event.group).exists()
    
    if not (is_organizer or can_access_group):
        return HttpResponseForbidden("You don't have permission to access organizer tools.")

    rsvps = _ordered_organizer_rsvps(event)
    
    context = {
        'event': event,
        'rsvps': rsvps,
        'badge_templates': badge_template_choices(),
    }
    return render(request, 'events/organizer_tools.html', context)