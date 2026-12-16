from decimal import Decimal

from django.db.models import Sum, F

from .models import OrderItem, Payout, get_store_settings


def seller_finance(seller):
    """Return gross / commission / earnings / paid-out / pending / balance for one seller."""
    store = get_store_settings()
    rate = store.commission_rate

    gross = (
        OrderItem.objects
        .filter(seller=seller, order__paid_at__isnull=False)
        .aggregate(v=Sum(F("unit_price") * F("quantity")))["v"]
        or Decimal("0")
    )

    commission = (gross * rate).quantize(Decimal("1"))
    earnings   = gross - commission

    paid_out = (
        Payout.objects
        .filter(seller=seller, status=Payout.Status.PAID)
        .aggregate(v=Sum("amount"))["v"]
        or Decimal("0")
    )

    pending = (
        Payout.objects
        .filter(seller=seller, status=Payout.Status.PENDING)
        .aggregate(v=Sum("amount"))["v"]
        or Decimal("0")
    )

    balance = earnings - paid_out - pending

    return {
        "gross":      gross,
        "commission": commission,
        "earnings":   earnings,
        "paid_out":   paid_out,
        "pending":    pending,
        "balance":    balance,
        "min_payout": store.min_payout_amount,
    }