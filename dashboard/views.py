import secrets
from datetime import timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth import get_user_model, logout
from django.contrib.auth import views as auth_views
from django.contrib.auth.views import LoginView
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Exists, F, OuterRef, Q, Sum
from django.db.models.functions import Coalesce, TruncDate
from django.shortcuts import get_object_or_404, redirect, render, resolve_url
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from App.finance import seller_finance
from App.models import (Order, OrderItem, Payout, Product, SETTINGS_CACHE_KEY,
                        Seller, SellerApplication, StoreSettings, Brand, Category, Offer)
from App.views import CUSTOMER_CARE_FAQS, SIZE_GUIDE, STORE_NAME

from . import stats
from .forms import (AdminAuthenticationForm, ProductForm, StoreSettingsForm,
                    BrandForm, CategoryForm, AdminPasswordResetForm, OfferForm)


LOGIN_TEMPLATE = 'dashboard/login.html'

REMEMBER_DAYS = 7
MAX_FAILED_LOGINS = 5
LOCKOUT_SECONDS = 15 * 60

NAV = [
    ('dashboard',  'Dashboard',  'dashboard:home',       'i-grid'),
    ('inventory',  'Inventory',  'dashboard:inventory',  'i-box'),
    ('brands',     'Brands',     'dashboard:brands',     'i-trend'),
    ('categories', 'Categories', 'dashboard:categories', 'i-layers'),
    ('orders',     'Orders',     'dashboard:orders',     'i-layers'),
    ('sale',       'On Sale',    'dashboard:on_sale',    'i-tag'),
    ('purchase',   'Purchase',   'dashboard:purchase',   'i-cart'),
    ('reports',    'Reporting',  'dashboard:reports',    'i-chart'),
    ('payouts',    'Payouts',    'dashboard:payouts',    'i-cash'),
    ('sellers',    'Sellers',    'dashboard:sellers',    'i-users'),
    ('support',    'Support',    'dashboard:support',    'i-wrench'),
    ('settings',   'Settings',   'dashboard:settings',   'i-gear'),
]

_S = Order.Status
_NOT_CANCELLED = ~Q(status=_S.CANCELLED)

ORDER_FILTERS = {
    "all":        ("All",              Q()),
    "to_process": ("To process",       Q(paid_at__isnull=False, status__in=[_S.PENDING, _S.PAID])),
    "awaiting":   ("Awaiting payment", Q(paid_at__isnull=True) & _NOT_CANCELLED),
    "processing": ("Processing",       Q(status__in=[_S.PROCESSING, _S.SHIPPED])),
    "delivered":  ("Delivered",        Q(status=_S.DELIVERED)),
    "cancelled":  ("Cancelled",        Q(status=_S.CANCELLED)),
}

REVENUE_Q = Q(paid_at__isnull=False) & _NOT_CANCELLED


def dashboard_required(view):
    return staff_member_required(view, login_url='dashboard:login')


def base_context(request, active):
    return {
        'store_name': STORE_NAME,
        'nav': NAV,
        'active': active,
        'to_process': Order.objects.filter(ORDER_FILTERS['to_process'][1]).count(),
    }


def _safe_next(request, fallback_name):
    """Return validated ?next= URL or resolve fallback route name."""
    target = request.POST.get('next') or request.GET.get('next') or ''
    if target and url_has_allowed_host_and_scheme(
        target,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return target
    return reverse(fallback_name)


# ---------- Sign in / out ----------
def _fail_key(request, username):
    ip = request.META.get('REMOTE_ADDR', '')
    return f"dash_login_fail:{ip}:{(username or '').strip().lower()[:150]}"


class AdminLoginView(LoginView):
    template_name = LOGIN_TEMPLATE
    authentication_form = AdminAuthenticationForm
    redirect_authenticated_user = False

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and request.user.is_staff:
            return redirect(self.get_success_url())
        return super().dispatch(request, *args, **kwargs)

    def get_default_redirect_url(self):
        return resolve_url('dashboard:home')

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['store_name'] = STORE_NAME
        return context

    def post(self, request, *args, **kwargs):
        key = _fail_key(request, request.POST.get('username'))
        if cache.get(key, 0) >= MAX_FAILED_LOGINS:
            form = self.authentication_form(request=request)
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
        self.request.session.set_expiry(
            60 * 60 * 24 * REMEMBER_DAYS if form.cleaned_data.get('remember_me') else 0)
        return response


@require_POST
def admin_logout(request):
    logout(request)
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
        kpis=stats.kpis(),
        recent_orders=stats.recent_orders(),
        sales_overview=stats.sales_overview(),
        recent_customers=stats.recent_customers(),
        revenue_cat=stats.revenue_by_category(),
        top_sellers=stats.top_sellers(),
        sales_county=stats.sales_by_county(),
        people_summary=stats.sellers_customers_summary(),
    )
    return render(request, 'dashboard/index.html', context)


# ---------- Inventory ----------
@dashboard_required
def Inventory(request):
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "on_sale")
    now = timezone.now()

    live_qs = Product.objects.all()
    all_qs = Product.all_objects.all()

    if q:
        search = Q(name__icontains=q) | Q(brand__icontains=q) | Q(category__icontains=q)
        live_qs = live_qs.filter(search)
        all_qs = all_qs.filter(search)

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

    qs = qs.select_related("reserved_order").prefetch_related("offers").order_by("-created_at")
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
            "price_label": f"KSh {p.current_price:,.0f}",
            "old_price_label": f"KSh {p.price:,.0f}" if p.is_discounted else "",
            "discount_percent": p.discount_percent,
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
            product = form.save()
            messages.success(request, f"Product “{product.name}” added.")
            return redirect(_safe_next(request, "dashboard:inventory"))
    else:
        form = ProductForm()

    context = base_context(request, "inventory")
    context.update({
        "form": form,
        "is_edit": False,
        "next": request.GET.get("next", ""),
    })
    return render(request, "dashboard/product_form.html", context)


@dashboard_required
def ProductDetail(request, pk):
    product = get_object_or_404(
        Product.all_objects.prefetch_related("reserved_order", "offers"), pk=pk,
    )
    context = base_context(request, "inventory")
    context.update({
        "product": product,
        "status": product.inventory_status,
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
    product = get_object_or_404(Product.all_objects, pk=pk)

    if request.method == "POST":
        form = ProductForm(request.POST, request.FILES, instance=product)
        if form.is_valid():
            product = form.save()
            messages.success(request, f"Product “{product.name}” updated.")
            return redirect(_safe_next(request, "dashboard:inventory"))
    else:
        form = ProductForm(instance=product)

    context = base_context(request, "inventory")
    context.update({
        "form": form,
        "is_edit": True,
        "product": product,
        "next": request.GET.get("next", ""),
    })
    return render(request, "dashboard/product_form.html", context)


@dashboard_required
@require_POST
def ProductDelete(request, pk):
    product = get_object_or_404(Product.all_objects, pk=pk)
    name = product.name
    product.delete()
    messages.success(request, f"Product “{name}” moved to Removed.")
    return redirect("dashboard:inventory")


@dashboard_required
def ProductDiscount(request, pk):
    """Jump to the On Sale page with this product preselected in the offer form."""
    product = get_object_or_404(Product.all_objects, pk=pk)
    if Offer.objects.live().filter(product=product).exists():
        messages.info(request, f"{product.name} already has a live offer.")
        return redirect("dashboard:on_sale")
    return redirect(f"{reverse('dashboard:on_sale')}?product={product.pk}")


# ---------- On sale (offers) ----------
@dashboard_required
def on_sale(request):
    initial = {}
    product_id = request.GET.get("product")
    if product_id:
        initial["product"] = product_id

    form = OfferForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        offer = form.save(commit=False)
        offer.created_by = request.user
        offer.full_clean()
        offer.save()
        messages.success(request, f"Offer created for {offer.product.name}.")
        return redirect("dashboard:on_sale")

    live_product_ids = Offer.objects.live().values_list("product_id", flat=True)
    available = Product.objects.exclude(pk__in=live_product_ids)

    context = base_context(request, "sale")
    context.update({
        "form": form,
        "offers": Offer.objects.select_related("product"),
        "live_count": Offer.objects.live().count(),
        "available_count": available.count(),
        "prices": {str(p.pk): float(p.price) for p in available},
    })
    return render(request, "dashboard/on_sale.html", context)


@dashboard_required
@require_POST
def on_sale_toggle(request, pk):
    offer = get_object_or_404(Offer, pk=pk)
    offer.is_active = not offer.is_active
    offer.save(update_fields=["is_active", "updated_at"])
    messages.success(
        request,
        f"Offer for {offer.product.name} {'resumed' if offer.is_active else 'paused'}.")
    return redirect("dashboard:on_sale")


@dashboard_required
@require_POST
def on_sale_delete(request, pk):
    offer = get_object_or_404(Offer, pk=pk)
    name = offer.product.name
    offer.delete()
    messages.success(request, f"Offer for {name} removed.")
    return redirect("dashboard:on_sale")


# ---------- Orders ----------
def _orders_query(status, q, **extra):
    return urlencode({"status": status, **({"q": q} if q else {}), **extra})


def _redirect_back(request, fallback):
    target = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(
            target, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        target = fallback
    return redirect(target)


@dashboard_required
def Orders(request):
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "all")
    if status not in ORDER_FILTERS:
        status = "all"

    qs = Order.objects.filter(ORDER_FILTERS[status][1])
    if q:
        qs = qs.filter(
            Q(reference__icontains=q)
            | Q(full_name__icontains=q)
            | Q(email__icontains=q)
            | Q(phone__icontains=q)
            | Q(mpesa_receipt__icontains=q)
            | Exists(OrderItem.objects.filter(order=OuterRef("pk"), product_name__icontains=q))
        )
    qs = qs.annotate(item_count=Coalesce(Sum("items__quantity"), 0)).order_by("-created_at")
    page_obj = Paginator(qs, 20).get_page(request.GET.get("page"))

    counts = Order.objects.aggregate(
        orders_total=Count("pk"),
        revenue=Sum("total", filter=REVENUE_Q),
        **{key: Count("pk", filter=cond)
           for key, (_label, cond) in ORDER_FILTERS.items() if key != "all"},
    )
    kpi = {**counts, "revenue_label": f"KSh {counts['revenue'] or 0:,.0f}"}

    filters = [{
        "label": label,
        "count": counts["orders_total" if key == "all" else key],
        "href": "?" + _orders_query(key, q),
        "active": key == status,
    } for key, (label, _cond) in ORDER_FILTERS.items()]

    context = base_context(request, "orders")
    context.update(page_obj=page_obj, q=q, status=status, kpi=kpi, filters=filters,
                   query_base=_orders_query(status, q))
    return render(request, "dashboard/orders.html", context)


@dashboard_required
def OrderDetail(request, pk):
    order = get_object_or_404(Order.objects.prefetch_related("items__product"), pk=pk)
    context = base_context(request, "orders")
    context.update(order=order, items=order.items.all(),
                   status_changes=order.available_status_changes())
    return render(request, "dashboard/order_detail.html", context)


@dashboard_required
@require_POST
def OrderSetStatus(request, pk):
    order = get_object_or_404(Order, pk=pk)
    new_status = request.POST.get("status", "")

    if new_status == order.status:
        messages.info(request, f"Order {order.reference} is already {order.get_status_display().lower()}.")
    elif new_status not in {s.value for s in Order.DASHBOARD_STATUSES}:
        messages.error(request, "That status can't be set from the dashboard.")
    else:
        try:
            order = order.change_status(new_status)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
        else:
            messages.success(request, f"Order {order.reference} is now {order.get_status_display().lower()}.")
            if new_status == Order.Status.CANCELLED and order.is_paid:
                messages.warning(
                    request, "This order was paid. Refund the customer, then restore the products in the admin.")

    return _redirect_back(request, fallback=reverse("dashboard:order_detail", args=[order.pk]))


# ---------- Purchases ----------
@dashboard_required
def Purchase(request):
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "all")

    base = Product.all_objects.all()

    if q:
        search = (Q(name__icontains=q) | Q(brand__icontains=q)
                  | Q(category__icontains=q) | Q(sizes__icontains=q))
        base = base.filter(search)

    if status == "on_sale":
        base = base.filter(deleted_at__isnull=True, sold_at__isnull=True)
    elif status == "sold":
        base = base.filter(sold_at__isnull=False)
    elif status == "removed":
        base = base.filter(deleted_at__isnull=False, sold_at__isnull=True)

    base = base.order_by("-created_at")

    paginator = Paginator(base, 25)
    page_obj = paginator.get_page(request.GET.get("page"))

    now = timezone.now()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    total_all = Product.all_objects.count()
    added_this_month = Product.all_objects.filter(created_at__gte=month_start).count()
    on_sale_now = Product.objects.count()
    sold_total = Product.all_objects.filter(sold_at__isnull=False).count()

    total_investment = Product.all_objects.aggregate(v=Sum("price"))["v"] or 0
    sold_value = Product.all_objects.filter(sold_at__isnull=False).aggregate(v=Sum("price"))["v"] or 0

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
    range_key = request.GET.get("range", "30")
    valid_keys = {k for k, _ in REPORT_RANGES}
    if range_key not in valid_keys:
        range_key = "30"

    now = timezone.now()
    cutoff = None if range_key == "all" else now - timedelta(days=int(range_key))

    all_orders_qs = Order.objects.all()
    paid_orders_qs = Order.objects.filter(REVENUE_Q)

    if cutoff:
        all_orders_qs = all_orders_qs.filter(created_at__gte=cutoff)
        paid_orders_qs = paid_orders_qs.filter(paid_at__gte=cutoff)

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

    status_counts = (
        all_orders_qs.values("status").annotate(count=Count("id")).order_by("-count")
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

    top_products = list(
        OrderItem.objects.filter(order__in=paid_orders_qs)
        .values("product_id", "product_name")
        .annotate(units=Sum("quantity"), revenue=Sum(F("unit_price") * F("quantity")))
        .order_by("-revenue")[:10]
    )
    for row in top_products:
        row["revenue_label"] = f"KSh {row['revenue']:,.0f}"

    top_brands = list(
        OrderItem.objects.filter(order__in=paid_orders_qs)
        .values(brand=F("product__brand"))
        .annotate(units=Sum("quantity"), revenue=Sum(F("unit_price") * F("quantity")))
        .order_by("-revenue")[:8]
    )
    for row in top_brands:
        row["revenue_label"] = f"KSh {row['revenue']:,.0f}"

    revenue_by_day = list(
        paid_orders_qs.annotate(day=TruncDate("paid_at"))
        .values("day").annotate(revenue=Sum("total")).order_by("day")
    )
    if revenue_by_day:
        by_day = {row["day"]: row["revenue"] for row in revenue_by_day}
        start, end = min(by_day.keys()), max(by_day.keys())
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

    mpesa_summary = {
        "paid":    paid_orders_qs.count(),
        "waiting": Order.objects.filter(paid_at__isnull=True, mpesa_checkout_request_id__gt="").count(),
        "failed":  Order.objects.filter(paid_at__isnull=True, payment_result_code__isnull=False).count(),
    }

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
    pending = (
        Order.objects
        .filter(paid_at__isnull=True)
        .exclude(status=Order.Status.CANCELLED)
        .order_by("-created_at")
    )

    waiting = pending.filter(mpesa_checkout_request_id__gt="", payment_result_code__isnull=True).count()
    failed = pending.filter(payment_result_code__isnull=False).count()
    unpaid = pending.filter(mpesa_checkout_request_id="").count()
    pending_total = pending.count()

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
            "payment_state": o.payment_state,
            "created_at": o.created_at,
            "wa_url": _whatsapp_url(o.phone),
            "mail_url": f"mailto:{o.email}" if o.email else "",
        })

    applications = []
    for a in SellerApplication.objects.order_by("-id")[:20]:
        applications.append({
            "name": a.name,
            "email": a.email,
            "business": a.business,
            "mail_url": f"mailto:{a.email}" if a.email else "",
        })

    context = base_context(request, "support")
    context.update({
        "kpi": {
            "pending_total":   pending_total,
            "waiting":         waiting,
            "failed":          failed,
            "unpaid":          unpaid,
            "paid_to_process": Order.objects.filter(ORDER_FILTERS["to_process"][1]).count(),
            "applications":    SellerApplication.objects.count(),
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

    mpesa_env = str(settings.MPESA.get("ENV", "")).strip().lower() or "sandbox"
    mpesa_shortcode = settings.MPESA.get("SHORTCODE", "")
    mpesa_callback = settings.MPESA.get("CALLBACK_URL", "")

    last_paid = Order.objects.filter(paid_at__isnull=False).order_by("-paid_at").first()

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
    now = timezone.now()
    stuck_qs = (
        Product.all_objects
        .filter(reserved_until__isnull=False)
        .filter(Q(reserved_until__lt=now) | Q(reserved_order__isnull=True))
    )
    count = stuck_qs.count()
    stuck_qs.update(reserved_order=None, reserved_until=None)

    pending_ids = list(Order.objects.filter(paid_at__isnull=True).values_list("pk", flat=True))
    cache.delete_many([f"stk_order_{pk}" for pk in pending_ids])

    messages.success(
        request,
        f"Released {count} hold{'s' if count != 1 else ''}." if count else "No stuck holds to release."
    )
    return redirect("dashboard:settings")


# ---------- Payouts ----------
@dashboard_required
def Payouts(request):
    pending = list(
        Payout.objects.filter(status=Payout.Status.PENDING)
        .select_related("seller__user").order_by("-created_at")
    )
    history = list(
        Payout.objects.filter(status=Payout.Status.PAID)
        .select_related("seller__user").order_by("-paid_at")[:20]
    )

    sellers_rows = []
    total_owed = 0
    for s in Seller.objects.filter(is_active=True).select_related("user"):
        fin = seller_finance(s)
        total_owed += fin["balance"]
        sellers_rows.append({
            "seller":     s,
            "gross":      f"KSh {fin['gross']:,.0f}",
            "commission": f"KSh {fin['commission']:,.0f}",
            "earnings":   f"KSh {fin['earnings']:,.0f}",
            "paid_out":   f"KSh {fin['paid_out']:,.0f}",
            "balance":    f"KSh {fin['balance']:,.0f}",
        })

    context = base_context(request, "payouts")
    context.update({
        "pending":      pending,
        "history":      history,
        "sellers_rows": sellers_rows,
        "kpi": {
            "pending_count": len(pending),
            "owed_label":    f"KSh {total_owed:,.0f}",
        },
    })
    return render(request, "dashboard/payouts.html", context)


@dashboard_required
@require_POST
def PayoutMarkPaid(request, pk):
    payout = get_object_or_404(Payout, pk=pk)
    receipt = request.POST.get("reference", "").strip()[:30]
    if not receipt:
        messages.error(request, "Enter the M-Pesa receipt before marking paid.")
        return redirect("dashboard:payouts")

    try:
        payout.mark_paid(receipt)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        messages.success(request, f"Payout to {payout.seller.business} marked paid ({receipt}).")
    return redirect("dashboard:payouts")


# ---------- Sellers ----------
@dashboard_required
def Sellers(request):
    apps = SellerApplication.objects.order_by("-id")[:50]
    sellers = Seller.objects.select_related("user").order_by("-id")

    welcome = request.session.pop("seller_welcome", None)

    context = base_context(request, "sellers")
    context.update({
        "applications": apps,
        "sellers":      sellers,
        "welcome":      welcome,
        "kpi": {
            "applications": SellerApplication.objects.count(),
            "active":       Seller.objects.filter(is_active=True).count(),
        },
    })
    return render(request, "dashboard/sellers.html", context)


@dashboard_required
@require_POST
def SellerApprove(request, pk):
    app = get_object_or_404(SellerApplication, pk=pk)

    with transaction.atomic():
        User = get_user_model()
        user = User.objects.filter(email__iexact=app.email).first()
        temp_password = None

        if user is None:
            username = app.email
            counter = 1
            while User.objects.filter(username=username).exists():
                username = f"{app.email}+{counter}"
                counter += 1
            first = app.name.split()[0] if app.name else ""
            last = " ".join(app.name.split()[1:]) if app.name and len(app.name.split()) > 1 else ""

            temp_password = secrets.token_urlsafe(9)
            user = User.objects.create_user(
                username=username,
                email=app.email,
                first_name=first,
                last_name=last,
                password=temp_password,
            )
            if hasattr(user, "role"):
                user.role = "seller"
                user.save(update_fields=["role"])
            if hasattr(user, "business_name"):
                user.business_name = app.business
                user.save(update_fields=["business_name"])

        seller, _ = Seller.objects.get_or_create(
            user=user,
            defaults={"business": app.business},
        )
        seller.business = app.business
        seller.is_active = True
        seller.save()
        seller.approve()

        business_name = app.business
        email = app.email
        app.delete()

    if temp_password:
        request.session["seller_welcome"] = {
            "business": business_name,
            "email":    email,
            "password": temp_password,
        }

    messages.success(
        request,
        f"Approved {business_name}. Copy the login details on this page and send them to the seller.",
    )
    return redirect("dashboard:sellers")


@dashboard_required
def SellerDetail(request, pk):
    seller = get_object_or_404(Seller.objects.select_related("user"), pk=pk)
    fin = seller_finance(seller)

    products = Product.all_objects.filter(seller=seller).order_by("-created_at")[:50]
    recent_items = (
        OrderItem.objects.filter(seller=seller)
        .select_related("order", "product").order_by("-id")[:25]
    )
    payouts = seller.payouts.all()[:25]

    context = base_context(request, "sellers")
    context.update({
        "seller": seller,
        "fin": fin,
        "products": products,
        "recent_items": recent_items,
        "payouts": payouts,
    })
    return render(request, "dashboard/seller_detail.html", context)


@dashboard_required
@require_POST
def SellerDeactivate(request, pk):
    seller = get_object_or_404(Seller, pk=pk)

    if seller.payouts.filter(status=Payout.Status.PENDING).exists():
        messages.error(
            request,
            f"{seller.business} has a pending payout. Mark it paid before deactivating."
        )
        return redirect("dashboard:seller_detail", pk=seller.pk)

    seller.is_active = False
    seller.save(update_fields=["is_active", "updated_at"])
    messages.success(request, f"{seller.business} deactivated.")
    return redirect("dashboard:sellers")


@dashboard_required
@require_POST
def SellerActivate(request, pk):
    seller = get_object_or_404(Seller, pk=pk)
    seller.is_active = True
    if not seller.approved_at:
        seller.approved_at = timezone.now()
    seller.save(update_fields=["is_active", "approved_at", "updated_at"])
    messages.success(request, f"{seller.business} reactivated.")
    return redirect("dashboard:seller_detail", pk=seller.pk)


# ---------- Brands ----------
@dashboard_required
def Brands(request):
    q = request.GET.get("q", "").strip()
    qs = Brand.objects.all().order_by("display_order", "name")
    if q:
        qs = qs.filter(name__icontains=q)
    context = base_context(request, "brands")
    context.update({
        "brands": qs,
        "q": q,
        "kpi": {
            "total":  Brand.objects.count(),
            "active": Brand.objects.filter(is_active=True).count(),
        },
    })
    return render(request, "dashboard/brands.html", context)


@dashboard_required
def BrandAdd(request):
    if request.method == "POST":
        form = BrandForm(request.POST, request.FILES)
        if form.is_valid():
            brand = form.save()
            messages.success(request, f"Brand “{brand.name}” added.")
            return redirect("dashboard:brands")
    else:
        form = BrandForm()

    context = base_context(request, "brands")
    context.update({"form": form, "is_edit": False})
    return render(request, "dashboard/brand_form.html", context)


@dashboard_required
def BrandEdit(request, pk):
    brand = get_object_or_404(Brand, pk=pk)
    if request.method == "POST":
        form = BrandForm(request.POST, request.FILES, instance=brand)
        if form.is_valid():
            brand = form.save()
            messages.success(request, f"Brand “{brand.name}” updated.")
            return redirect("dashboard:brands")
    else:
        form = BrandForm(instance=brand)

    context = base_context(request, "brands")
    context.update({"form": form, "is_edit": True, "brand": brand})
    return render(request, "dashboard/brand_form.html", context)


@dashboard_required
@require_POST
def BrandDelete(request, pk):
    brand = get_object_or_404(Brand, pk=pk)
    name = brand.name
    brand.delete()
    messages.success(request, f"Brand “{name}” deleted.")
    return redirect("dashboard:brands")


# ---------- Categories ----------
@dashboard_required
def Categories(request):
    q = request.GET.get("q", "").strip()
    qs = Category.objects.all().order_by("sort_order", "name")
    if q:
        qs = qs.filter(name__icontains=q)
    context = base_context(request, "categories")
    context.update({
        "categories": qs,
        "q": q,
        "kpi": {
            "total":  Category.objects.count(),
            "active": Category.objects.filter(is_active=True).count(),
        },
    })
    return render(request, "dashboard/categories.html", context)


@dashboard_required
def CategoryAdd(request):
    if request.method == "POST":
        form = CategoryForm(request.POST, request.FILES)
        if form.is_valid():
            cat = form.save()
            messages.success(request, f"Category “{cat.name}” added.")
            return redirect("dashboard:categories")
    else:
        form = CategoryForm()

    context = base_context(request, "categories")
    context.update({"form": form, "is_edit": False})
    return render(request, "dashboard/category_form.html", context)


@dashboard_required
def CategoryEdit(request, pk):
    cat = get_object_or_404(Category.all_objects, pk=pk)
    if request.method == "POST":
        form = CategoryForm(request.POST, request.FILES, instance=cat)
        if form.is_valid():
            cat = form.save()
            messages.success(request, f"Category “{cat.name}” updated.")
            return redirect("dashboard:categories")
    else:
        form = CategoryForm(instance=cat)

    context = base_context(request, "categories")
    context.update({"form": form, "is_edit": True, "category": cat})
    return render(request, "dashboard/category_form.html", context)


@dashboard_required
@require_POST
def CategoryDelete(request, pk):
    cat = get_object_or_404(Category.all_objects, pk=pk)
    name = cat.name
    cat.delete()
    messages.success(request, f"Category “{name}” removed.")
    return redirect("dashboard:categories")


# ---------- Password reset (admins) ----------
class AdminPasswordResetView(auth_views.PasswordResetView):
    template_name       = "dashboard/password_reset_form.html"
    email_template_name = "dashboard/password_reset_email.html"
    subject_template_name = "dashboard/password_reset_subject.txt"
    form_class          = AdminPasswordResetForm
    success_url         = reverse_lazy("dashboard:password_reset_done")

    @property
    def extra_email_context(self):
        return {"store_name": STORE_NAME}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["store_name"] = STORE_NAME
        return context