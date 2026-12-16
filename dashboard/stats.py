"""Numbers for the dashboard home. Everything is read from the real models."""
import calendar
from datetime import datetime, timedelta
from decimal import Decimal

from django.db.models import (
    Count,
    DecimalField,
    ExpressionWrapper,
    F,
    Sum,
)
from django.db.models.functions import TruncDate, TruncMonth
from django.utils import timezone

from App.models import Order, OrderItem, Product, Seller, User


def compact(value):
    """874000 -> '874k', 1250000 -> '1.3M', 42 -> '42'."""
    n = float(value or 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}".rstrip("0").rstrip(".") + "k"
    return f"{n:.0f}"


def _paid_orders():
    """Money actually received and not cancelled (refunded)."""
    return Order.objects.filter(paid_at__isnull=False).exclude(status=Order.Status.CANCELLED)


def overview():
    customers = User.objects.filter(role=User.Role.CUSTOMER, deleted_at__isnull=True).count()

    paid = _paid_orders()
    revenue = paid.aggregate(v=Sum("total"))["v"] or 0

    sellers = User.objects.filter(role=User.Role.SELLER, deleted_at__isnull=True).count()

    return {
        'on_sale': Product.objects.count(),
        'orders': Order.objects.count(),
        'sold': Product.all_objects.filter(sold_at__isnull=False).count(),
        'awaiting': (Order.objects.filter(paid_at__isnull=True)
                     .exclude(status=Order.Status.CANCELLED).count()),
        'customers': customers,
        'customers_label': compact(customers) if customers >= 10_000 else f"{customers:,}",
        'sellers': sellers,
        'sellers_label': compact(sellers) if sellers >= 10_000 else f"{sellers:,}",
        'revenue_label': f"KSh {revenue:,.0f}",
    }


def inventory_split():
    on_sale = Product.objects.count()
    sold = Product.all_objects.filter(sold_at__isnull=False).count()
    total = on_sale + sold
    sold_pct = round(sold * 100 / total) if total else 0
    return {'on_sale': on_sale, 'sold': sold, 'total': total,
            'sold_pct': sold_pct, 'on_sale_pct': (100 - sold_pct) if total else 0}


def revenue_by_month(months=6):
    now = timezone.localtime()
    keys = []
    for back in range(months - 1, -1, -1):
        year, month = now.year, now.month - back
        while month < 1:
            month += 12
            year -= 1
        keys.append((year, month))

    start = timezone.make_aware(datetime(keys[0][0], keys[0][1], 1))
    rows = (_paid_orders().filter(paid_at__gte=start)
            .annotate(month=TruncMonth('paid_at')).values('month')
            .annotate(total=Sum('total')))
    totals = {}
    for r in rows:
        m = timezone.localtime(r['month']) if timezone.is_aware(r['month']) else r['month']
        totals[(m.year, m.month)] = float(r['total'] or 0)

    values = [totals.get(k, 0.0) for k in keys]
    peak = max(range(len(values)), key=values.__getitem__) if any(values) else None
    return {'labels': [calendar.month_abbr[m] for _, m in keys],
            'values': values, 'peak': peak, 'total': sum(values)}


def top_brands(limit=10):
    line_total = ExpressionWrapper(
        F('unit_price') * F('quantity'),
        output_field=DecimalField(max_digits=14, decimal_places=2))
    rows = (OrderItem.objects
            .filter(order__paid_at__isnull=False, product__isnull=False)
            .exclude(order__status=Order.Status.CANCELLED)
            .values('product__brand').annotate(total=Sum(line_total))
            .order_by('-total')[:limit])
    rows = [(r['product__brand'] or 'Unbranded', float(r['total'] or 0)) for r in rows]
    top = max((v for _, v in rows), default=0) or 1
    return [{'name': n, 'value': v, 'label': compact(v), 'pct': max(4, round(v * 100 / top))}
            for n, v in rows]


# =====================================================================
# New functions for the reference-style dashboard
# =====================================================================

def _month_bounds(dt=None):
    """Return (start_of_this_month, start_of_prev_month) as aware datetimes."""
    now = dt or timezone.localtime()
    this_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    prev = this_start - timedelta(days=1)
    prev_start = prev.replace(day=1)
    return this_start, prev_start


def _pct_change(current, previous):
    """Percentage change rounded to 1 dp. None if previous is 0."""
    if not previous:
        return None
    return round((float(current) - float(previous)) / float(previous) * 100, 1)


def _sparkline(series, points=12):
    """Downsample any list of numbers to ~12 points for a tiny sparkline."""
    if not series:
        return []
    step = max(1, len(series) // points)
    sampled = series[::step][:points]
    if len(sampled) < 2:                       # pad a single point into two
        sampled = sampled + sampled
    return [float(v) for v in sampled]


def kpis():
    """The 4 hero cards: value, delta vs. last month, sparkline series, icon + tone."""
    this_start, prev_start = _month_bounds()
    prev_end = this_start

    paid       = _paid_orders()
    paid_this  = paid.filter(paid_at__gte=this_start)
    paid_prev  = paid.filter(paid_at__gte=prev_start, paid_at__lt=prev_end)

    rev_this   = paid_this.aggregate(v=Sum("total"))["v"] or Decimal("0")
    rev_prev   = paid_prev.aggregate(v=Sum("total"))["v"] or Decimal("0")

    # Orders placed this month (paid or not) = "Orders Value"
    ord_this   = Order.objects.filter(created_at__gte=this_start).aggregate(v=Sum("total"))["v"] or Decimal("0")
    ord_prev   = Order.objects.filter(created_at__gte=prev_start, created_at__lt=prev_end).aggregate(v=Sum("total"))["v"] or Decimal("0")

    # Counts for "Daily Orders"
    cnt_this   = Order.objects.filter(created_at__gte=this_start).count()
    cnt_prev   = Order.objects.filter(created_at__gte=prev_start, created_at__lt=prev_end).count()

    # Daily revenue for the last 30 days (sparkline)
    thirty     = timezone.now() - timedelta(days=30)
    rev_days   = (
        paid.filter(paid_at__gte=thirty)
        .annotate(day=TruncDate("paid_at"))
        .values("day").annotate(v=Sum("total")).order_by("day")
    )
    revenue_series = [float(r["v"] or 0) for r in rev_days]

    order_days = (
        Order.objects.filter(created_at__gte=thirty)
        .annotate(day=TruncDate("created_at"))
        .values("day").annotate(v=Sum("total")).order_by("day")
    )
    order_series = [float(r["v"] or 0) for r in order_days]

    return {
        "total_sales": {
            "value":  f"KSh {rev_this:,.0f}",
            "delta":  _pct_change(rev_this, rev_prev),
            "spark":  _sparkline(revenue_series),
            "icon":   "i-chart",
            "tone":   "teal",
            "label":  "Total Sales",
        },
        "orders_value": {
            "value":  f"KSh {ord_this:,.0f}",
            "delta":  _pct_change(ord_this, ord_prev),
            "spark":  _sparkline(order_series),
            "icon":   "i-cart",
            "tone":   "blue",
            "label":  "Orders Value",
        },
        "daily_orders": {
            "value":  f"{cnt_this:,}",
            "delta":  _pct_change(cnt_this, cnt_prev),
            "spark":  _sparkline(order_series),
            "icon":   "i-layers",
            "tone":   "orange",
            "label":  "Daily Orders",
        },
        "daily_revenue": {
            "value":  f"KSh {rev_this:,.0f}",
            "delta":  _pct_change(rev_this, rev_prev),
            "spark":  _sparkline(revenue_series),
            "icon":   "i-trend",
            "tone":   "pink",
            "label":  "Daily Revenue",
        },
    }


def recent_orders(limit=6):
    """Latest orders for the Recent Orders table (thumbnail, ref, date, total, status)."""
    rows = (
        Order.objects
        .select_related("user")
        .prefetch_related("items__product")
        .order_by("-created_at")[:limit]
    )
    out = []
    for o in rows:
        first = o.items.first()
        img = ""
        if first and first.product and first.product.image:
            img = first.product.image.url
        out.append({
            "reference":   o.reference,
            "image":       img,
            "product":     first.product_name if first else "—",
            "date":        o.created_at,
            "total_label": f"KSh {o.total:,.0f}",
            "status":      o.status,
            "status_label": o.get_status_display(),
        })
    return out


def sales_overview(months=12):
    """Monthly revenue for the Sales Overview bar chart."""
    now = timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    keys = []
    for back in range(months - 1, -1, -1):
        year, month = now.year, now.month - back
        while month < 1:
            month += 12
            year -= 1
        keys.append((year, month))

    start = timezone.make_aware(datetime(keys[0][0], keys[0][1], 1))
    rows = (_paid_orders().filter(paid_at__gte=start)
            .annotate(month=TruncMonth("paid_at")).values("month")
            .annotate(v=Sum("total")))
    totals = {}
    for r in rows:
        m = timezone.localtime(r["month"]) if timezone.is_aware(r["month"]) else r["month"]
        totals[(m.year, m.month)] = float(r["v"] or 0)

    series = [
        {"label": calendar.month_abbr[m], "value": totals.get((y, m), 0.0)}
        for y, m in keys
    ]
    peak = max((s["value"] for s in series), default=0) or 1
    return {"series": series, "peak": peak}


def recent_customers(limit=6):
    """Latest customers (avatar/initials, name, email, phone)."""
    rows = (
        User.objects.filter(role=User.Role.CUSTOMER, deleted_at__isnull=True)
        .order_by("-date_joined")[:limit]
    )
    return [
        {
            "name":     u.get_full_name() or u.username,
            "email":    u.email,
            "phone":    u.phone or "",
            "initials": u.initials,
            "avatar":   u.avatar.url if u.avatar else "",
        }
        for u in rows
    ]


def revenue_by_category():
    """Donut chart: revenue grouped by Product.category via OrderItem."""
    line_total = ExpressionWrapper(
        F("unit_price") * F("quantity"),
        output_field=DecimalField(max_digits=14, decimal_places=2),
    )
    rows = (
        OrderItem.objects
        .filter(order__paid_at__isnull=False, product__isnull=False)
        .exclude(order__status=Order.Status.CANCELLED)
        .values("product__category")
        .annotate(v=Sum(line_total))
        .order_by("-v")
    )
    total = float(sum((r["v"] or 0) for r in rows) or 0)

    colors = ["#2dd4bf", "#1d4ed8", "#f97316", "#ec4899", "#8b5cf6", "#0ea5e9"]
    slices = []
    for i, r in enumerate(rows[:6]):
        val = float(r["v"] or 0)
        slices.append({
            "label": r["product__category"] or "Uncategorised",
            "value": val,
            "pct":   round(val / total * 100, 1) if total else 0,
            "color": colors[i % len(colors)],
        })
    return {"total": total, "slices": slices}


def top_sellers(limit=6):
    """Seller performance by paid revenue (uses OrderItem.seller snapshot)."""
    line_total = ExpressionWrapper(
        F("unit_price") * F("quantity"),
        output_field=DecimalField(max_digits=14, decimal_places=2),
    )
    rows = (
        OrderItem.objects
        .filter(order__paid_at__isnull=False, seller__isnull=False)
        .exclude(order__status=Order.Status.CANCELLED)
        .values("seller_id", "seller__business", "seller__user__email")
        .annotate(qty=Sum("quantity"), revenue=Sum(line_total))
        .order_by("-revenue")[:limit]
    )
    out = []
    for r in rows:
        rev = float(r["revenue"] or 0)
        out.append({
            "business":      r["seller__business"],
            "email":         r["seller__user__email"] or "",
            "qty":           r["qty"] or 0,
            "revenue_label": f"KSh {rev:,.0f}",
            "revenue_value": rev,
        })
    return out


def sales_by_county(limit=6):
    """Replace 'User by Continent' — aggregate paid orders by county."""
    rows = (
        _paid_orders()
        .exclude(county="")
        .values("county")
        .annotate(v=Sum("total"), c=Count("id"))
        .order_by("-v")[:limit]
    )
    total = float(sum((r["v"] or 0) for r in rows) or 0) or 1
    return [
        {
            "county":      r["county"] or "Unknown",
            "orders":      r["c"],
            "value_label": f"KSh {(r['v'] or 0):,.0f}",
            "pct":         round(float(r["v"] or 0) / total * 100, 1),
        }
        for r in rows
    ]

def sellers_customers_summary():
    """Compact summary for the Sellers & Customers panel on the dashboard home."""
    now = timezone.localtime()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

    customers_qs = User.objects.filter(role=User.Role.CUSTOMER, deleted_at__isnull=True)
    customers_total = customers_qs.count()
    customers_new = customers_qs.filter(date_joined__gte=month_start).count()

    sellers_qs = User.objects.filter(role=User.Role.SELLER, deleted_at__isnull=True)
    sellers_total = sellers_qs.count()
    sellers_new = sellers_qs.filter(date_joined__gte=month_start).count()

    # Active vs inactive Seller profiles
    try:
        from App.models import Seller, SellerApplication
        active_sellers = Seller.objects.filter(is_active=True).count()
        inactive_sellers = Seller.objects.filter(is_active=False).count()
        pending_apps = SellerApplication.objects.count()
    except Exception:
        active_sellers = sellers_total
        inactive_sellers = 0
        pending_apps = 0

    # Top 3 sellers by paid revenue — from the snapshot FK on OrderItem
    line_total = ExpressionWrapper(
        F("unit_price") * F("quantity"),
        output_field=DecimalField(max_digits=14, decimal_places=2),
    )
    top3 = list(
        OrderItem.objects
        .filter(order__paid_at__isnull=False, seller__isnull=False)
        .exclude(order__status=Order.Status.CANCELLED)
        .values("seller__business", "seller__user__email")
        .annotate(revenue=Sum(line_total), qty=Sum("quantity"))
        .order_by("-revenue")[:3]
    )
    top_sellers = [
        {
            "business": r["seller__business"],
            "email":    r["seller__user__email"] or "",
            "qty":      r["qty"] or 0,
            "revenue_label": f"KSh {(r['revenue'] or 0):,.0f}",
        }
        for r in top3
    ]

    return {
        "customers": {
            "total":      customers_total,
            "new_month":  customers_new,
        },
        "sellers": {
            "total":      sellers_total,
            "active":     active_sellers,
            "inactive":   inactive_sellers,
            "new_month":  sellers_new,
            "pending_apps": pending_apps,
        },
        "top_sellers": top_sellers,
    }