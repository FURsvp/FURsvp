from django.urls import reverse

DEFAULT_EMBED_DESCRIPTION = (
    'Find your next furry event. RSVP to meetups and local hangs, '
    'or run your own with a free head-count tool.'
)


def discord_embed(request):
    return {
        'embed_title': 'FURsvp',
        'embed_description': DEFAULT_EMBED_DESCRIPTION,
        'embed_image_path': reverse('site_embed_image'),
    }
