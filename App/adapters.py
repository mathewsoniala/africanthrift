from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from allauth.account.adapter import DefaultAccountAdapter
from django.conf import settings
from django.contrib.sites.models import Site
from django.utils.text import slugify


class AccountAdapter(DefaultAccountAdapter):
    def is_open_for_signup(self, request):
        return True

    def populate_username(self, request, user):
        """Generate a unique username if one is not already set."""
        if not user.username:
            email = getattr(user, 'email', '') or ''
            base = slugify(email.split('@')[0]) or 'user'
            username = base
            n = 1
            from App.models import User
            while User.objects.filter(username=username).exists():
                n += 1
                username = f"{base}{n}"
            user.username = username


class SocialAccountAdapter(DefaultSocialAccountAdapter):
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
        site_id = getattr(settings, 'SITE_ID', 1)
        Site.objects.filter(domain=host).exclude(pk=site_id).delete()
        site = Site.objects.filter(pk=site_id).first()
        if site:
            if site.domain != host or site.name != host:
                site.domain = host
                site.name = host
                site.save(update_fields=['domain', 'name'])
        else:
            Site.objects.create(pk=site_id, domain=host, name=host)

    def populate_user(self, request, sociallogin, data):
        user = super().populate_user(request, sociallogin, data)
        if not getattr(user, 'username', ''):
            email = data.get('email') or getattr(user, 'email', '') or ''
            base = slugify(email.split('@')[0]) or 'user'
            username = base
            n = 1
            from App.models import User
            while User.objects.filter(username=username).exists():
                n += 1
                username = f"{base}{n}"
            user.username = username

        if not getattr(user, 'first_name', ''):
            user.first_name = (
                data.get('given_name')
                or (data.get('name') or '').split(' ')[0]
                or user.username
                or 'Customer'
            )
        if not getattr(user, 'last_name', ''):
            user.last_name = (
                data.get('family_name')
                or ' '.join((data.get('name') or '').split(' ')[1:])
                or 'User'
            )
        return user