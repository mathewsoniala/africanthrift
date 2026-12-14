from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth import logout
from django.contrib.auth.views import LoginView
from django.core.cache import cache
from django.shortcuts import redirect, render, resolve_url
from django.views.decorators.http import require_POST

from App.models import Order
from App.views import STORE_NAME          # one shop name for receipts and the dashboard

from . import stats
from .forms import AdminAuthenticationForm

LOGIN_TEMPLATE = 'dashboard/login.html'

REMEMBER_DAYS = 7                      # "Keep me signed in" lasts this long
MAX_FAILED_LOGINS = 5                  # per username + IP address
LOCKOUT_SECONDS = 15 * 60

# key, label, url name, icon id (see the sprite in base.html)
NAV = [
    ('dashboard', 'Dashboard', 'dashboard:home',      'i-grid'),
    ('inventory', 'Inventory', 'dashboard:inventory', 'i-box'),
    ('orders',    'Orders',    'dashboard:orders',    'i-layers'),
    ('purchase',  'Purchase',  'dashboard:purchase',  'i-cart'),
    ('reports',   'Reporting', 'dashboard:reports',   'i-chart'),
    ('support',   'Support',   'dashboard:support',   'i-wrench'),
    ('settings',  'Settings',  'dashboard:settings',  'i-gear'),
]


def dashboard_required(view):
    """Staff only. Anyone else is sent to the dashboard sign-in, not the customer one."""
    return staff_member_required(view, login_url='dashboard:login')


def base_context(request, active):
    """What base.html needs on every dashboard page."""
    return {
        'store_name': STORE_NAME,
        'nav': NAV,
        'active': active,
        # Paid orders nobody has started processing yet: the bell in the top bar
        'to_process': Order.objects.filter(status=Order.Status.PAID).count(),
    }


# ---------- Sign in / out ----------
def _fail_key(request, username):
    ip = request.META.get('REMOTE_ADDR', '')
    return f"dash_login_fail:{ip}:{(username or '').strip().lower()[:150]}"


class AdminLoginView(LoginView):
    template_name = LOGIN_TEMPLATE
    authentication_form = AdminAuthenticationForm
    redirect_authenticated_user = False      # handled below, so customers can't loop

    def dispatch(self, request, *args, **kwargs):
        # Already signed in as staff: go straight in. A signed-in customer still sees
        # the form, so they can sign in as an admin.
        if request.user.is_authenticated and request.user.is_staff:
            return redirect(self.get_success_url())
        return super().dispatch(request, *args, **kwargs)

    def get_default_redirect_url(self):
        return resolve_url('dashboard:home')       # where admins land after signing in

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['store_name'] = STORE_NAME
        return context

    def post(self, request, *args, **kwargs):
        key = _fail_key(request, request.POST.get('username'))
        if cache.get(key, 0) >= MAX_FAILED_LOGINS:
            form = self.authentication_form(request=request)       # blank form
            response = self.render_to_response(self.get_context_data(
                form=form,
                lockout_error="Too many failed attempts. Try again in 15 minutes."))
            response.status_code = 429
            return response
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        key = _fail_key(self.request, form.data.get('username'))
        cache.add(key, 0, LOCKOUT_SECONDS)
        try:
            cache.incr(key)
        except ValueError:
            pass
        return super().form_invalid(form)

    def form_valid(self, form):
        cache.delete(_fail_key(self.request, form.data.get('username')))
        response = super().form_valid(form)
        # Unticked: the session ends when the browser closes.
        self.request.session.set_expiry(
            60 * 60 * 24 * REMEMBER_DAYS if form.cleaned_data.get('remember_me') else 0)
        return response


@require_POST
def admin_logout(request):
    logout(request)                  # note: ends the whole session, customer side too
    return redirect('dashboard:login')


# ---------- Pages ----------
@dashboard_required
def Dashboard(request):
    context = base_context(request, 'dashboard')
    context.update(
        overview=stats.overview(),
        split=stats.inventory_split(),
        revenue=stats.revenue_by_month(),
        brands=stats.top_brands(),
    )
    return render(request, 'dashboard/index.html', context)


@dashboard_required
def Section(request, key, title):
    """Placeholder for pages that are built one at a time. Replace its URL entry
    with a real view when the page is ready."""
    context = base_context(request, key)
    context['title'] = title
    return render(request, 'dashboard/section.html', context)
