"""Ask M-Pesa about prompts whose callback never arrived.

Save as App/management/commands/check_payments.py and run every few minutes:
    python manage.py check_payments
"""
import logging
import time
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from App.models import Order, Product
from App.mpesa import MpesaError, stk_query

logger = logging.getLogger('App.check_payments')


class Command(BaseCommand):
    help = "Settle orders that are still waiting for an M-Pesa callback."

    def handle(self, *args, **options):
        now = timezone.now()
        waiting = Order.objects.filter(
            status=Order.Status.PENDING, paid_at__isnull=True,
            payment_result_code__isnull=True,
            updated_at__lt=now - timedelta(minutes=2),     # give the callback time
            created_at__gt=now - timedelta(days=2),
        ).exclude(mpesa_checkout_request_id='').exclude(
            payment_result_desc=Order.AWAITING_CHECK)

        for order in waiting:
            checkout_id = order.mpesa_checkout_request_id
            try:
                result = stk_query(checkout_id)
            except MpesaError as exc:
                logger.warning("Could not check %s: %s", order.reference, exc)
                continue
            if result is not None:
                self.settle(order.pk, checkout_id, result)
            time.sleep(1)                                  # stay under Daraja's rate limit

    def settle(self, pk, checkout_id, result):
        with transaction.atomic():
            # Re-read under a lock: the callback or a resend may have got there first
            order = Order.objects.select_for_update().get(pk=pk)
            if (order.is_paid or order.payment_result_code is not None
                    or order.mpesa_checkout_request_id != checkout_id):
                return

            if result['result_code'] == 0:
                # The query has no amount or receipt, so a person confirms this one
                order.payment_result_desc = Order.AWAITING_CHECK
                order.save(update_fields=['payment_result_desc', 'updated_at'])
                product_ids = order.items.values_list('product_id', flat=True)
                Product.objects.filter(pk__in=product_ids).reserve(order, minutes=24 * 60)
                logger.error("Order %s: M-Pesa says paid but no callback. Check the statement "
                             "and mark it Paid in the admin.", order.reference)
            else:
                order.payment_result_code = result['result_code']
                order.payment_result_desc = result['result_desc'][:255]
                order.save(update_fields=['payment_result_code', 'payment_result_desc',
                                          'updated_at'])
                Product.all_objects.release(order)