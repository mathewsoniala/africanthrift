from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from allauth.account.adapter import DefaultAccountAdapter
from django.conf import settings
from django.contrib.sites.models import Site
from django.utils.text import slugify


class AccountAdapter(DefaultAccountAdapter):
    """Force HTTPS callback URLs and avoid username clashes."""
    def is_open_for_signup(self, request):
        return True

    def populate_username(self, request, user):
        # If allauth / Google didn't provide a username, generate a unique one
        if not user.username:
            base = slugify(user.email.split('@')[0]) or 'user'
            username = base
            n = 1
            from App.models import User
            while User.objects.filter(username=username).exists():
                n += 1
                username = f"{base}{n}"
            user.username = username


class SocialAccountAdapter(DefaultSocialAccountAdapter):
    """
    - Keeps the django.contrib.sites domain in sync with the live host
      (Render / Railway / localhost) so allauth builds the right redirect_uri.
    - Fills first_name / last_name from Google's payload so User.save()
      never fails when Google omits them.
    """

    def __init__(self, request=None):
        super().__init__(request)
        self._sync_site_domain()

    def _sync_site_domain(self):
        host = (
            getattr(settings, 'RENDER_HOST', None)
            or next(
                (h for h in settings.ALLOWED_HOSTS if h not in ('127.0.0.1', 'localhost', '*')),
                None,
            )
        )
        if not host:
            return
        try:
            site = Site.objects.get(pk=settings.SITE_ID)
            if site.domain != host or site.name != host:
                site.domain = host
                site.name = host
                site.save(update_fields=['domain', 'name'])
        except Site.DoesNotExist:
            Site.objects.update_or_create(
                pk=settings.SITE_ID, defaults={'domain': host, 'name': host}
            )

    def populate_user(self, request, sociallogin, data):
        user = super().populate_user(request, sociallogin, data)
        # Google returns given_name / family_name; fall back to full name or username
        if not getattr(user, 'first_name', ''):
            user.first_name = data.get('given_name') or (data.get('name') or '').split(' ')[0] or user.username or 'Customer'
        if not getattr(user, 'last_name', ''):
            user.last_name = data.get('family_name') or ' '.join((data.get('name') or '').split(' ')[1:]) or 'User'
        return user