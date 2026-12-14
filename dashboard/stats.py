"""Numbers for the dashboard home. Everything is read from the real models."""
import calendar
from datetime import datetime

from django.db.models import DecimalField, ExpressionWrapper, F, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from App.models import Order, OrderItem, Product, User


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

    paid = Order.objects.filter(paid_at__isnull=False)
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
        'revenue_label': f"KSh {revenue:,.0f}",     # ← this is what was missing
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