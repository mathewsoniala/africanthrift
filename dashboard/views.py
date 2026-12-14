from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth import logout
from django.contrib import messages
from django.contrib.auth.views import LoginView
from django.core.cache import cache
from django.db.models.functions import TruncDate
from django.shortcuts import redirect, render, resolve_url,  get_object_or_404
from django.views.decorators.http import require_POST
from App.models import *
from App.views import STORE_NAME, CUSTOMER_CARE_FAQS, SIZE_GUIDE  # one shop name for receipts and the dashboard
from . import stats
from django.core.paginator import Paginator
from django.db.models import Sum, Q, Count, F
from django.utils import timezone
from .forms import AdminAuthenticationForm, ProductForm
from .forms import StoreSettingsForm
from calendar import monthrange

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
    return render(request, 'dashboard/orders.html', context)


@dashboard_required
def Inventory(request):
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "on_sale")
    now = timezone.now()

    live_qs = Product.objects.all()
    all_qs  = Product.all_objects.all()

    if q:
        search = Q(name__icontains=q) | Q(brand__icontains=q) | Q(category__icontains=q)
        live_qs = live_qs.filter(search)
        all_qs  = all_qs.filter(search)

    if status == "on_sale":
        qs = live_qs.filter(Q(reserved_until__isnull=True) | Q(reserved_until__lte=now))
    elif status == "reserved":
        qs = live_qs.filter(reserved_until__gt=now)
    elif status == "sold":
        qs = all_qs.filter(sold_at__isnull=False)
    elif status == "deleted":
        qs = all_qs.filter(deleted_at__isnull=False, sold_at__isnull=True)
    else:
        qs = all_qs

    qs = qs.select_related("reserved_order").order_by("-created_at")
    paginator = Paginator(qs, 20)
    page_obj = paginator.get_page(request.GET.get("page"))

    sold_qs = Product.all_objects.filter(sold_at__isnull=False)
    reserved_qs = Product.objects.filter(reserved_until__gt=now)
    deleted_only_qs = Product.all_objects.filter(
        deleted_at__isnull=False, sold_at__isnull=True
    )

    total_value = live_qs.aggregate(v=Sum("price"))["v"] or 0
    sold_value = sold_qs.aggregate(v=Sum("price"))["v"] or 0

    inv = {
        "total_products": Product.all_objects.count(),
        "on_sale": live_qs.filter(
            Q(reserved_until__isnull=True) | Q(reserved_until__lte=now)
        ).count(),
        "reserved": reserved_qs.count(),
        "sold": sold_qs.count(),
        "deleted": deleted_only_qs.count(),
        "live_value_label": f"KSh {total_value:,.0f}",
        "sold_value_label": f"KSh {sold_value:,.0f}",
    }

    products = [
        {
            "pk": p.pk,
            "name": p.name,
            "brand": p.brand,
            "category": p.category,
            "sizes": p.size_list,
            "image": p.image,
            "price_label": f"KSh {p.price:,.0f}",
            "status": p.inventory_status,
            "is_on_hold": p.is_on_hold,
            "reserved_until": p.reserved_until,
            "sold_at": p.sold_at,
            "deleted_at": p.deleted_at,
        }
        for p in page_obj.object_list
    ]

    context = base_context(request, "inventory")
    context.update({
        "inv": inv,
        "products": products,
        "page_obj": page_obj,
        "status": status,
    })
    return render(request, "dashboard/inventory.html", context)

@dashboard_required
def ProductAdd(request):
    if request.method == "POST":
        form = ProductForm(request.POST, request.FILES)
        if form.is_valid():
            form.save()
            return redirect("dashboard:inventory")
    else:
        form = ProductForm()

    context = base_context(request, "inventory")
    context.update({
        "form": form,
        "is_edit": False,
    })
    return render(request, "dashboard/product_form.html", context)

from django.shortcuts import get_object_or_404

@dashboard_required
def ProductDetail(request, pk):
    """Read-only view of one Product, including sold/removed ones."""
    product = get_object_or_404(
        Product.all_objects.prefetch_related("reserved_order"),
        pk=pk,
    )

    context = base_context(request, "inventory")
    context.update({
        "product": product,
        "status": product.inventory_status,      # on_sale / reserved / sold / deleted
        "status_label": {
            "on_sale":  "On sale",
            "reserved": "Reserved (on hold)",
            "sold":     "Sold",
            "deleted":  "Removed",
        }[product.inventory_status],
    })
    return render(request, "dashboard/product_detail.html", context)


@dashboard_required
def ProductEdit(request, pk):
    """Edit a Product. Uses the same ProductForm as Add."""
    from .forms import ProductForm

    product = get_object_or_404(Product.all_objects, pk=pk)

    if request.method == "POST":
        form = ProductForm(request.POST, request.FILES, instance=product)
        if form.is_valid():
            form.save()
            return redirect("dashboard:inventory")
    else:
        form = ProductForm(instance=product)

    context = base_context(request, "inventory")
    context.update({
        "form": form,
        "is_edit": True,
        "product": product,
    })
    return render(request, "dashboard/product_form.html", context)

@dashboard_required
@require_POST
def ProductDelete(request, pk):
    product = get_object_or_404(Product.all_objects, pk=pk)
    product.delete()                       # soft delete → sets deleted_at
    return redirect("dashboard:inventory")

# ---------- Orders ----------

@dashboard_required
def Orders(request):
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "all")

    qs = Order.objects.all().order_by("-created_at")

    if q:
        qs = qs.filter(
            Q(reference__icontains=q)
            | Q(full_name__icontains=q)
            | Q(email__icontains=q)
            | Q(phone__icontains=q)
            | Q(reserved_products__name__icontains=q)
        ).distinct()

    status_map = {
        "pending":    Order.Status.PENDING,
        "paid":       Order.Status.PAID,
        "processing": Order.Status.PROCESSING,
        "shipped":    Order.Status.SHIPPED,
        "delivered":  Order.Status.DELIVERED,
        "cancelled":  Order.Status.CANCELLED,
    }
    if status in status_map:
        qs = qs.filter(status=status_map[status])

    paginator = Paginator(qs.prefetch_related("reserved_products"), 20)
    page_obj = paginator.get_page(request.GET.get("page"))

    base = Order.objects.all()
    kpi = {
        "total":      base.count(),
        "paid":       base.filter(status=Order.Status.PAID).count(),
        "pending":    base.filter(status=Order.Status.PENDING).count(),
        "processing": base.filter(status=Order.Status.PROCESSING).count(),
        "shipped":    base.filter(status=Order.Status.SHIPPED).count(),
        "delivered":  base.filter(status=Order.Status.DELIVERED).count(),
        "cancelled":  base.filter(status=Order.Status.CANCELLED).count(),
        "revenue_label": f"KSh {(base.exclude(status=Order.Status.CANCELLED).aggregate(v=Sum('total'))['v'] or 0):,.0f}",
    }

    orders = []
    for o in page_obj.object_list:
        orders.append({
            "pk": o.pk,
            "reference": o.reference,
            "full_name": o.full_name,
            "email": o.email,
            "phone": o.phone,
            "status": o.status,
            "status_label": o.get_status_display(),
            "payment_state": o.payment_state,       # 'paid' / 'waiting' / 'failed' / 'unpaid'
            "total_label": f"KSh {o.total:,.0f}",
            "item_count": o.items.count(),
            "created_at": o.created_at,
            "paid_at": o.paid_at,
        })

    context = base_context(request, "orders")
    context.update({
        "orders": orders,
        "page_obj": page_obj,
        "q": q,
        "status": status,
        "kpi": kpi,
        "statuses": [
            ("all",        "All"),
            ("pending",    "Pending"),
            ("paid",       "Paid"),
            ("processing", "Processing"),
            ("shipped",    "Shipped"),
            ("delivered",  "Delivered"),
            ("cancelled",  "Cancelled"),
        ],
    })
    return render(request, "dashboard/orders.html", context)


@dashboard_required
def OrderDetail(request, pk):
    order = get_object_or_404(
        Order.objects.prefetch_related("items__product"),
        pk=pk,
    )
    items = order.items.select_related("product").all()

    context = base_context(request, "orders")
    context.update({
        "order": order,
        "items": items,
        "statuses": Order.Status.choices,
    })
    return render(request, "dashboard/order_detail.html", context)

@dashboard_required
@require_POST
def OrderSetStatus(request, pk):
    order = get_object_or_404(Order, pk=pk)
    new_status = request.POST.get("status")
    valid = {c[0] for c in Order.Status.choices}
    if new_status in valid:
        order.status = new_status
        # save() automatically stamps paid_at when status becomes PAID
        order.save(update_fields=["status", "updated_at"])
    return redirect("dashboard:order_detail", pk=order.pk)

# ---------- Purchases (MVP: intake log of Product rows) ----------

@dashboard_required
def Purchase(request):
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "all")

    base = Product.all_objects.all()

    # Search — matches name, brand, category, sizes
    if q:
        search = (
            Q(name__icontains=q)
            | Q(brand__icontains=q)
            | Q(category__icontains=q)
            | Q(sizes__icontains=q)
        )
        base = base.filter(search)

    # Status filter
    if status == "on_sale":
        base = base.filter(deleted_at__isnull=True, sold_at__isnull=True)
    elif status == "sold":
        base = base.filter(sold_at__isnull=False)
    elif status == "removed":
        base = base.filter(deleted_at__isnull=False, sold_at__isnull=True)

    base = base.order_by("-created_at")

    paginator = Paginator(base, 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    # KPIs — unfiltered, single aggregate per metric
    now = timezone.now()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    total_all = Product.all_objects.count()
    added_this_month = Product.all_objects.filter(created_at__gte=month_start).count()
    on_sale_now = Product.objects.count()
    sold_total = Product.all_objects.filter(sold_at__isnull=False).count()

    total_investment = (
        Product.all_objects.aggregate(v=Sum("price"))["v"] or 0
    )
    sold_value = (
        Product.all_objects.filter(sold_at__isnull=False)
        .aggregate(v=Sum("price"))["v"] or 0
    )

    # Table rows — minimal payload, no full model per row
    products = []
    for p in page_obj.object_list.only(
        "id", "name", "brand", "category", "price",
        "image", "created_at", "deleted_at", "sold_at"
    ):
        if p.sold_at:
            st, st_label = "sold", "Sold"
        elif p.deleted_at:
            st, st_label = "removed", "Removed"
        else:
            st, st_label = "on_sale", "On sale"

        products.append({
            "pk": p.pk,
            "name": p.name,
            "brand": p.brand or "—",
            "category": p.category or "—",
            "image": p.image,
            "price_label": f"KSh {p.price:,.0f}",
            "status": st,
            "status_label": st_label,
            "created_at": p.created_at,
        })

    context = base_context(request, "purchase")
    context.update({
        "products": products,
        "page_obj": page_obj,
        "q": q,
        "status": status,
        "kpi": {
            "total_all": total_all,
            "added_this_month": added_this_month,
            "on_sale_now": on_sale_now,
            "sold_total": sold_total,
            "investment_label": f"KSh {total_investment:,.0f}",
            "sold_value_label": f"KSh {sold_value:,.0f}",
        },
        "statuses": [
            ("all", "All"),
            ("on_sale", "On sale"),
            ("sold", "Sold"),
            ("removed", "Removed"),
        ],
    })
    return render(request, "dashboard/purchase.html", context)

# ---------- Reports ----------

REPORT_RANGES = [
    ("7",   "Last 7 days"),
    ("30",  "Last 30 days"),
    ("90",  "Last 90 days"),
    ("all", "All time"),
]


@dashboard_required
def Reports(request):
    # --- Range handling ------------------------------------------------
    range_key = request.GET.get("range", "30")
    valid_keys = {k for k, _ in REPORT_RANGES}
    if range_key not in valid_keys:
        range_key = "30"

    now = timezone.now()
    cutoff = None if range_key == "all" else now - timedelta(days=int(range_key))

    # --- Base querysets -------------------------------------------------
    all_orders_qs = Order.objects.all()
    paid_orders_qs = Order.objects.filter(paid_at__isnull=False)

    if cutoff:
        all_orders_qs = all_orders_qs.filter(created_at__gte=cutoff)
        paid_orders_qs = paid_orders_qs.filter(paid_at__gte=cutoff)

    # --- KPI cards (single aggregate per metric) ------------------------
    total_revenue = paid_orders_qs.aggregate(v=Sum("total"))["v"] or 0
    paid_count = paid_orders_qs.count()
    all_count = all_orders_qs.count()
    aov = (total_revenue / paid_count) if paid_count else 0

    items_sold = (
        OrderItem.objects.filter(order__in=paid_orders_qs)
        .aggregate(q=Sum("quantity"))["q"] or 0
    )

    success_rate = (paid_count / all_count * 100) if all_count else 0

    total_products = Product.all_objects.count()
    sold_products = Product.all_objects.filter(sold_at__isnull=False).count()
    sell_through = (sold_products / total_products * 100) if total_products else 0

    kpi = {
        "revenue_label":      f"KSh {total_revenue:,.0f}",
        "paid_count":         paid_count,
        "aov_label":          f"KSh {aov:,.0f}",
        "items_sold":         items_sold,
        "success_rate_label": f"{success_rate:.1f}%",
        "sell_through_label": f"{sell_through:.1f}%",
    }

    # --- Order status distribution --------------------------------------
    status_counts = (
        all_orders_qs.values("status")
        .annotate(count=Count("id"))
        .order_by("-count")
    )
    status_labels = dict(Order.Status.choices)
    status_breakdown = []
    for row in status_counts:
        pct = (row["count"] / all_count * 100) if all_count else 0
        status_breakdown.append({
            "code": row["status"],
            "label": status_labels.get(row["status"], row["status"]),
            "count": row["count"],
            "pct": pct,
        })

    # --- Top products (by revenue, within range) ------------------------
    top_products = list(
        OrderItem.objects.filter(order__in=paid_orders_qs)
        .values("product_id", "product_name")
        .annotate(
            units=Sum("quantity"),
            revenue=Sum(F("unit_price") * F("quantity")),
        )
        .order_by("-revenue")[:10]
    )

    for row in top_products:
        row["revenue_label"] = f"KSh {row['revenue']:,.0f}"

    # --- Top brands (by revenue, within range) --------------------------
    top_brands = list(
        OrderItem.objects.filter(order__in=paid_orders_qs)
        .values(brand=F("product__brand"))
        .annotate(
            units=Sum("quantity"),
            revenue=Sum(F("unit_price") * F("quantity")),
        )
        .order_by("-revenue")[:8]
    )
    for row in top_brands:
        row["revenue_label"] = f"KSh {row['revenue']:,.0f}"

    # --- Revenue by day (chart data) ------------------------------------
    revenue_by_day = list(
        paid_orders_qs.annotate(day=TruncDate("paid_at"))
        .values("day")
        .annotate(revenue=Sum("total"))
        .order_by("day")
    )
    # Fill zero days so the chart doesn't skip gaps
    if revenue_by_day:
        by_day = {row["day"]: row["revenue"] for row in revenue_by_day}
        start = min(by_day.keys())
        end = max(by_day.keys())
        filled = []
        cursor = start
        while cursor <= end:
            filled.append({"day": cursor, "revenue": by_day.get(cursor, 0)})
            cursor += timedelta(days=1)
        revenue_series = filled
    else:
        revenue_series = []

    chart_payload = {
        "days":    [d["day"].isoformat() for d in revenue_series],
        "revenue": [float(d["revenue"]) for d in revenue_series],
    }

    # --- M-Pesa payment state breakdown ---------------------------------
    mpesa_summary = {
        "paid":    paid_orders_qs.count(),
        "waiting": Order.objects.filter(paid_at__isnull=True, mpesa_checkout_request_id__gt="").count(),
        "failed":  Order.objects.filter(paid_at__isnull=True, payment_result_code__isnull=False).count(),
    }

    # --- Context --------------------------------------------------------
    context = base_context(request, "reports")
    context.update({
        "range_key": range_key,
        "ranges": REPORT_RANGES,
        "kpi": kpi,
        "status_breakdown": status_breakdown,
        "top_products": top_products,
        "top_brands": top_brands,
        "chart_payload": chart_payload,
        "mpesa_summary": mpesa_summary,
    })
    return render(request, "dashboard/reports.html", context)

# ---------- Support ----------

def _whatsapp_url(phone):
    """Build a wa.me deep link from any Kenyan phone format."""
    if not phone:
        return ""
    digits = "".join(ch for ch in str(phone) if ch.isdigit())
    if not digits:
        return ""
    if digits.startswith("0"):
        digits = "254" + digits[1:]
    elif digits.startswith("254"):
        pass
    elif len(digits) == 9:
        digits = "254" + digits
    return f"https://wa.me/{digits}"


@dashboard_required
def Support(request):
    # --- Orders needing attention -------------------------------------
    pending = (
        Order.objects
        .filter(paid_at__isnull=True)
        .exclude(status=Order.Status.CANCELLED)
        .order_by("-created_at")
    )

    waiting = pending.filter(
        mpesa_checkout_request_id__gt="",
        payment_result_code__isnull=True,
    ).count()
    failed = pending.filter(payment_result_code__isnull=False).count()
    unpaid = pending.filter(mpesa_checkout_request_id="").count()

    pending_total = pending.count()

    # Queue rows (capped for the table)
    pending_rows = []
    for o in pending[:25]:
        pending_rows.append({
            "pk": o.pk,
            "reference": o.reference,
            "full_name": o.full_name,
            "phone": o.phone,
            "email": o.email,
            "total_label": f"KSh {o.total:,.0f}",
            "status": o.status,
            "status_label": o.get_status_display(),
            "payment_state": o.payment_state,     # waiting / failed / unpaid
            "created_at": o.created_at,
            "wa_url": _whatsapp_url(o.phone),
            "mail_url": f"mailto:{o.email}" if o.email else "",
        })

    # --- Seller applications ------------------------------------------
    applications = []
    for a in SellerApplication.objects.order_by("-id")[:20]:
        applications.append({
            "name": a.name,
            "email": a.email,
            "business": a.business,
            "mail_url": f"mailto:{a.email}" if a.email else "",
        })

    # --- Context ------------------------------------------------------
    context = base_context(request, "support")
    context.update({
        "kpi": {
            "pending_total":  pending_total,
            "waiting":        waiting,
            "failed":         failed,
            "unpaid":         unpaid,
            "paid_to_process": Order.objects.filter(status=Order.Status.PAID).count(),
            "applications":   SellerApplication.objects.count(),
        },
        "pending_orders": pending_rows,
        "applications":   applications,
        "faqs":           CUSTOMER_CARE_FAQS,
        "sizes":          SIZE_GUIDE,
    })
    return render(request, "dashboard/support.html", context)

# ---------- Settings ----------
@dashboard_required
def Settings(request):
    store = StoreSettings.load()

    if request.method == "POST":
        form = StoreSettingsForm(request.POST, instance=store)
        if form.is_valid():
            obj = form.save(commit=False)
            obj.updated_by = request.user
            obj.save()
            cache.delete(SETTINGS_CACHE_KEY)
            return redirect("dashboard:home")
    else:
        form = StoreSettingsForm(instance=store)

    # Read-only M-Pesa status from .env
    mpesa_env = str(settings.MPESA.get("ENV", "")).strip().lower() or "sandbox"
    mpesa_shortcode = settings.MPESA.get("SHORTCODE", "")
    mpesa_callback = settings.MPESA.get("CALLBACK_URL", "")

    last_paid = (
        Order.objects.filter(paid_at__isnull=False)
        .order_by("-paid_at").first()
    )

    context = base_context(request, "settings")
    context.update({
        "form": form,
        "store": store,
        "mpesa": {
            "env": mpesa_env,
            "shortcode": mpesa_shortcode,
            "callback": mpesa_callback,
            "last_paid_at": last_paid.paid_at if last_paid else None,
            "last_paid_ref": last_paid.reference if last_paid else "",
        },
    })
    return render(request, "dashboard/settings.html", context)


@dashboard_required
@require_POST
def SettingsReleaseHolds(request):
    """Escape hatch: release all active payment holds."""
    Product.all_objects.release_all()   # if you have release_all(); otherwise loop
    cache.delete_many([f"stk_order_{o.pk}" for o in Order.objects.all()])  # optional
    return redirect("dashboard:settings")

@dashboard_required
@require_POST
def SettingsReleaseHolds(request):
    now = timezone.now()
    qs = Product.all_objects.filter(reserved_until__isnull=False) | \
         Product.all_objects.filter(reserved_until__lt=now)

    count = qs.count()
    qs.update(reserved_order=None, reserved_until=None)

    # Clear the per-order prompt cooldowns so customers can retry immediately
    order_ids = Order.objects.filter(paid_at__isnull=True).values_list("pk", flat=True)
    cache.delete_many([f"stk_order_{pk}" for pk in order_ids])

    messages.success(
        request,
        f"Released {count} stuck payment hold{'s' if count != 1 else ''}."
    )
    return redirect("dashboard:settings")


@dashboard_required
@require_POST
def SettingsReleaseHolds(request):
    """Clear stuck payment holds so products return to 'on sale'."""
    now = timezone.now()

    # Anything with a reserved_until that's in the past, or orphaned holds
    stuck_qs = (
        Product.all_objects
        .filter(reserved_until__isnull=False)
        .filter(Q(reserved_until__lt=now) | Q(reserved_order__isnull=True))
    )
    count = stuck_qs.count()
    stuck_qs.update(reserved_order=None, reserved_until=None)

    # Clear per-order prompt cooldowns so customers can retry immediately
    pending_ids = list(
        Order.objects.filter(paid_at__isnull=True).values_list("pk", flat=True)
    )
    cache.delete_many([f"stk_order_{pk}" for pk in pending_ids])

    messages.success(
        request,
        f"Released {count} hold{'s' if count != 1 else ''}."
        if count else "No stuck holds to release."
    )
    return redirect("dashboard:settings")