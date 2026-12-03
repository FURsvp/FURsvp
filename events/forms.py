from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from datetime import datetime
from events.models import Event, Group, RSVP
from events.timezones import DEFAULT_EVENT_TIMEZONE, VIRTUAL_TIMEZONE_CHOICES, VIRTUAL_TIMEZONE_IDS
from users.models import Profile, GroupDelegation, GroupRole
from tinymce.widgets import TinyMCE
from django.core.validators import URLValidator

class UserRegisterForm(UserCreationForm):
    class Meta:
        model = User
        fields = ['username', 'email']

class EventForm(forms.ModelForm):
    AGE_CHOICES = [
        ('none', 'No age restriction'),
        ('adult', '18+ (Adult)'),
        ('mature', '21+ (Mature)'),
    ]
    age_restriction = forms.ChoiceField(
        choices=AGE_CHOICES,
        required=True,
        label='Age Restriction',
        widget=forms.Select(attrs={'class': 'form-select'})
    )
    description = forms.CharField(widget=TinyMCE(attrs={'cols': 80, 'rows': 30}))
    capacity = forms.IntegerField(
        required=False,
        label='Capacity',
        min_value=0,
        widget=forms.NumberInput(attrs={'class': 'form-control', 'placeholder': 'Leave blank for no limit'})
    )
    
    # Add new checkbox fields
    eula_agreement = forms.BooleanField(
        required=True,
        label='I agree to the End User License Agreement (EULA)',
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'})
    )
    state_agreement = forms.BooleanField(
        required=True,
        label='I confirm that all event details are accurate and truthful.',
        widget=forms.CheckboxInput(attrs={'class': 'form-check-input'})
    )
    date = forms.DateField(
        required=True,
        widget=forms.DateInput(attrs={'type': 'text', 'class': 'form-control'}),
        # Flatpickr submits Y-m-d; keep m/d/Y as a fallback for older clients.
        input_formats=['%Y-%m-%d', '%m/%d/%Y', '%m/%d/%y'],
    )
    end_date = forms.DateField(
        required=False,
        widget=forms.DateInput(attrs={'type': 'text', 'class': 'form-control'}),
        input_formats=['%Y-%m-%d', '%m/%d/%Y', '%m/%d/%y'],
    )
    rsvp_close_date = forms.DateField(
        required=False,
        label='RSVP close date',
        widget=forms.DateInput(attrs={'type': 'text', 'class': 'form-control'}),
        input_formats=['%Y-%m-%d', '%m/%d/%Y', '%m/%d/%y'],
    )
    start_time = forms.TimeField(
        required=True,
        widget=forms.TimeInput(attrs={'type': 'text', 'class': 'form-control'}),
        # Flatpickr submits H:i; keep 12-hour formats as a fallback.
        input_formats=['%H:%M', '%H:%M:%S', '%I:%M %p', '%I:%M%p'],
    )
    end_time = forms.TimeField(
        required=True,
        widget=forms.TimeInput(attrs={'type': 'text', 'class': 'form-control'}),
        input_formats=['%H:%M', '%H:%M:%S', '%I:%M %p', '%I:%M%p'],
    )
    timezone = forms.ChoiceField(
        required=False,
        label='Time zone',
        choices=VIRTUAL_TIMEZONE_CHOICES,
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    accessibility_details = forms.CharField(
        required=False,
        label='Accessibility Details',
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 3, 'placeholder': 'Describe accessibility features (e.g., wheelchair access, ASL interpreter, etc.).'})
    )
    
    class Meta:
        model = Event
        fields = [
            'title', 'group', 'date', 'end_date', 'rsvp_close_date', 'start_time', 'end_time',
            'address', 'city', 'state', 'country', 'is_virtual', 'timezone', 'meeting_place', 'meeting_link',
            'age_restriction', 'description',
            'capacity', 'waitlist_enabled', 'attendee_list_public', 'enable_rsvp_questions',
            'question1_text', 'question2_text', 'question3_text',
            'accessibility_details',
        ]
        widgets = {
            'title': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Event Title'}),
            'group': forms.Select(attrs={'class': 'form-select', 'placeholder': 'Select Group'}),
            'address': forms.TextInput(attrs={'class': 'form-control'}),
            'city': forms.TextInput(attrs={'class': 'form-control'}),
            'state': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'If applicable',
            }),
            'country': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Country',
            }),
            'is_virtual': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'meeting_place': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Zoom, Discord, Google Meet',
            }),
            'meeting_link': forms.URLInput(attrs={
                'class': 'form-control',
                'placeholder': 'https://',
            }),
            'description': forms.Textarea(attrs={'class': 'form-control'}),
            'waitlist_enabled': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'attendee_list_public': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'enable_rsvp_questions': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'question1_text': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'RSVP Question 1'}),
            'question2_text': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'RSVP Question 2'}),
            'question3_text': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'RSVP Question 3'}),
        }

    def __init__(self, *args, **kwargs):
        user = kwargs.pop('user', None)
        instance = kwargs.get('instance') or getattr(self, 'instance', None)
        super().__init__(*args, **kwargs)

        if not self.is_bound and instance and instance.pk:
            # Machine formats for Flatpickr (altInput shows the friendly versions).
            if instance.date:
                self.initial['date'] = instance.date.isoformat()
            if instance.end_date and instance.end_date != instance.date:
                self.initial['end_date'] = instance.end_date.isoformat()
            if instance.rsvp_close_date:
                self.initial['rsvp_close_date'] = instance.rsvp_close_date.isoformat()
            if instance.start_time:
                self.initial['start_time'] = instance.start_time.strftime('%H:%M')
            if instance.end_time:
                self.initial['end_time'] = instance.end_time.strftime('%H:%M')

        if not self.is_bound:
            chosen = (getattr(instance, 'timezone', None) or '').strip() if instance else ''
            if chosen not in VIRTUAL_TIMEZONE_IDS:
                chosen = DEFAULT_EVENT_TIMEZONE
            self.initial['timezone'] = chosen

        if instance:
            self.fields['eula_agreement'].required = False
            self.fields['state_agreement'].required = False
        else:
            self.fields['eula_agreement'].required = True
            self.fields['state_agreement'].required = True

        if user:
            # Initialize empty querysets
            leader_groups = Group.objects.filter(group_roles__user=user)
            assistant_groups = Group.objects.none()
            
            # Admins can see all groups
            if user.is_superuser:
                self.fields['group'].queryset = Group.objects.all()
                return
            
            # For editing an existing event
            if instance:
                # If user is the organizer, they can only select from their leader groups
                if instance.organizer == user:
                    leader_groups = Group.objects.filter(group_roles__user=user)
                # If user is an assistant, they can only select from groups they're an assistant for
                else:
                    assistant_groups = Group.objects.filter(
                        groupdelegation__delegated_user=user,
                        groupdelegation__organizer=instance.organizer
                    )
            # For creating a new event
            else:
                leader_groups = Group.objects.filter(group_roles__user=user)
                assistant_groups = Group.objects.filter(
                    groupdelegation__delegated_user=user
                )
            # Combine querysets
            combined_groups = Group.objects.filter(
                id__in=leader_groups.values_list('id', flat=True) |
                      assistant_groups.values_list('id', flat=True)
            ).distinct()
            if combined_groups.exists():
                self.fields['group'].queryset = combined_groups
            else:
                self.fields['group'].queryset = Group.objects.none()
        else:
            self.fields['group'].queryset = Group.objects.none()

    def clean(self):
        cleaned_data = super().clean()
        waitlist_enabled = cleaned_data.get('waitlist_enabled')
        capacity = cleaned_data.get('capacity')
        start_date = cleaned_data.get('date')
        end_date = cleaned_data.get('end_date')
        rsvp_close_date = cleaned_data.get('rsvp_close_date')

        if waitlist_enabled and not capacity:
            self.add_error('waitlist_enabled', 'Capacity must be set when waitlist is enabled.')
            self.add_error('capacity', 'Capacity must be set when waitlist is enabled.')

        if start_date and end_date and end_date < start_date:
            self.add_error('end_date', 'End date cannot be before the start date.')

        if start_date and rsvp_close_date and rsvp_close_date > start_date:
            self.add_error('rsvp_close_date', 'RSVP close date cannot be after the event start date.')

        if start_date and end_date and end_date == start_date:
            cleaned_data['end_date'] = None

        start_time = cleaned_data.get('start_time')
        end_time = cleaned_data.get('end_time')
        if start_date and start_time and end_time:
            effective_end_date = end_date or start_date
            start_dt = datetime.combine(start_date, start_time)
            end_dt = datetime.combine(effective_end_date, end_time)
            if end_dt <= start_dt:
                self.add_error('end_time', 'End time must be after start time.')

        if cleaned_data.get('is_virtual'):
            cleaned_data['address'] = ''
            cleaned_data['city'] = ''
            cleaned_data['state'] = ''
            cleaned_data['country'] = ''
            tz_name = (cleaned_data.get('timezone') or '').strip()
            if tz_name not in VIRTUAL_TIMEZONE_IDS:
                tz_name = DEFAULT_EVENT_TIMEZONE
            cleaned_data['timezone'] = tz_name
        else:
            cleaned_data.pop('timezone', None)
            self._errors.pop('timezone', None)
            self._errors.pop('meeting_link', None)
            self._errors.pop('meeting_place', None)
            cleaned_data['meeting_place'] = ''
            cleaned_data['meeting_link'] = None

        return cleaned_data

    def save(self, commit=True):
        instance = super().save(commit=False)
        if instance.end_date == instance.date:
            instance.end_date = None
        instance.enable_rsvp_questions = any(
            (getattr(instance, f'question{i}_text') or '').strip()
            for i in range(1, 4)
        )
        instance.clean()  # Call the model's clean method
        if commit:
            instance.save()
        return instance

class GroupForm(forms.ModelForm):
    telegram_webhook_channel = forms.CharField(required=False, max_length=100, label="Telegram Webhook Channel (without @)")
    class Meta:
        model = Group
        fields = ['name', 'description', 'logo_base64', 'website', 'contact_email', 'telegram_channel', 'telegram_webhook_channel']

class RenameGroupForm(forms.ModelForm):
    class Meta:
        model = Group
        fields = ['name']

class RSVPForm(forms.ModelForm):
    question1 = forms.CharField(
        required=False,
        label='Question 1',
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 2, 'maxlength': 1000, 'style': 'resize:vertical; max-height: 7.5em; min-height: 2.5em; overflow-y:auto; resize:vertical;'}),
        help_text='Your answer will only be visible to event organizers.'
    )
    question2 = forms.CharField(
        required=False,
        label='Question 2',
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 2, 'maxlength': 1000, 'style': 'resize:vertical; max-height: 7.5em; min-height: 2.5em; overflow-y:auto; resize:vertical;'}),
        help_text='Your answer will only be visible to event organizers.'
    )
    question3 = forms.CharField(
        required=False,
        label='Question 3',
        widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 2, 'maxlength': 1000, 'style': 'resize:vertical; max-height: 7.5em; min-height: 2.5em; overflow-y:auto; resize:vertical;'}),
        help_text='Your answer will only be visible to event organizers.'
    )
    def __init__(self, *args, **kwargs):
        self.event = kwargs.pop('event', None)
        super().__init__(*args, **kwargs)
        
        # Get the base choices and filter out any existing empty choices
        base_choices = [choice for choice in list(self.fields['status'].choices) if choice[0] != '']
        
        # Add a custom empty choice at the beginning
        choices = base_choices
        
        # If event doesn't have waitlist enabled or capacity set, remove waitlisted option
        if self.event and (not self.event.waitlist_enabled or self.event.capacity is None):
            choices = [choice for choice in choices if choice[0] != 'waitlisted']
            
        self.fields['status'].choices = choices
        
        # Explicitly set empty_label to None to prevent Django from adding another blank choice
        self.fields['status'].empty_label = None
        
        # Set initial value to empty string if no existing RSVP instance or status
        if not self.instance or not getattr(self.instance, 'status', None):
            self.initial['status'] = ''

        # Only show question fields if the event has text for them
        if self.event:
            if not getattr(self.event, 'question1_text', '').strip():
                self.fields.pop('question1', None)
            if not getattr(self.event, 'question2_text', '').strip():
                self.fields.pop('question2', None)
            if not getattr(self.event, 'question3_text', '').strip():
                self.fields.pop('question3', None)

    def clean(self):
        cleaned_data = super().clean()
        status = cleaned_data.get('status')
        if getattr(self.instance, 'pk', None):
            raise forms.ValidationError('You have already RSVPed to this event.')
        if self.event and self.event.signups_closed:
            from events.utils import rsvp_signup_block_message
            raise forms.ValidationError(rsvp_signup_block_message(self.event))
        # Enforce capacity: prevent selecting 'confirmed' when capacity is reached
        if self.event and status == 'confirmed' and self.event.capacity is not None:
            # Count confirmed RSVPs excluding the current instance (if updating)
            from events.models import RSVP
            exclude_pk = getattr(self.instance, 'pk', None)
            confirmed_count_qs = RSVP.objects.filter(event=self.event, status='confirmed')
            if exclude_pk:
                confirmed_count_qs = confirmed_count_qs.exclude(pk=exclude_pk)
            confirmed_count = confirmed_count_qs.count()
            if confirmed_count >= self.event.capacity and self.event.waitlist_enabled:
                self.add_error(
                    'status',
                    'Your RSVP was not entered. This event is full. Join the waitlist if you want to be notified when a spot opens.',
                )
            elif confirmed_count >= self.event.capacity:
                self.add_error(
                    'status',
                    'Your RSVP was not entered. This event is full. Check back later if a spot opens up.',
                )
        return cleaned_data

    class Meta:
        model = RSVP
        fields = ['status', 'question1', 'question2', 'question3']
        widgets = {
            'status': forms.Select(attrs={
                'class': 'form-select',
                'onchange': 'this.form.submit()'
            })
        }

class LeaderUserChoiceField(forms.ModelChoiceField):
    """Accept any valid user id; options are loaded client-side via autocomplete."""

    def valid_value(self, value):
        if value in self.empty_values:
            return False
        try:
            return User.objects.filter(pk=value).exists()
        except (ValueError, TypeError):
            return False


class GroupRoleForm(forms.ModelForm):
    user = LeaderUserChoiceField(
        queryset=User.objects.none(),
        empty_label='Search for a user…',
        widget=forms.Select(attrs={'class': 'form-select leadership-user-select'}),
    )

    class Meta:
        model = GroupRole
        fields = ['user', 'custom_label', 'can_post', 'can_manage_leadership']
        widgets = {
            'custom_label': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'e.g. Organizer, Co-chair',
            }),
            'can_post': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
            'can_manage_leadership': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
        }

    def __init__(self, *args, **kwargs):
        group = kwargs.pop('group', None)
        super().__init__(*args, **kwargs)
        self.group = group
        self.fields['custom_label'].required = True
        if group:
            self.existing_user_ids = set(
                GroupRole.objects.filter(group=group).values_list('user_id', flat=True)
            )
        else:
            self.existing_user_ids = set()

    def clean_user(self):
        user = self.cleaned_data.get('user')
        if user and user.id in self.existing_user_ids:
            raise forms.ValidationError('This user is already a leader for this group.')
        return user