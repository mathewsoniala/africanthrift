import hmac
import json
import logging
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from io import BytesIO
from xml.sax.saxutils import escape

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q, Sum
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .forms import AddressForm, CheckoutForm, MpesaNumberForm, SignUpForm
from .models import *
from .mpesa import MpesaError, stk_push
from .utils import normalize_kenyan_phone

logger = logging.getLogger(__name__)


# ---------- Auth ----------
def SignUp(request):
    if request.user.is_authenticated:
        return redirect('home')

    form = SignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        # backend is required because two auth backends are configured (Django + allauth)
        login(request, user, backend='django.contrib.auth.backends.ModelBackend')
        return redirect('home')

    return render(request, 'signup.html', {"form": form})


def Signin(request):
    if request.user.is_authenticated:
        return redirect('home')

    next_url = request.POST.get('next') or request.GET.get('next') or ''
    form = AuthenticationForm(request, data=request.POST or None)

    if request.method == 'POST' and form.is_valid():
        login(request, form.get_user())
        if not request.POST.get('remember'):
            request.session.set_expiry(0)      # session ends when the browser closes

        # Only follow "next" if it stays on your own site
        if next_url and url_has_allowed_host_and_scheme(
                next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
            return redirect(next_url)
        return redirect('home')

    return render(request, 'signin.html', {'form': form, 'next': next_url})


@require_POST
def Signout(request):
    logout(request)
    return redirect('home')


# ---------- Search ----------
def _search_products(q):
    """Every word must match at least one field, so 'nike 42' works.
    Product.objects only returns products still on sale, so sold pairs never show up."""
    products = Product.objects.all()
    for term in q.split():
        products = products.filter(
            Q(name__icontains=term) |
            Q(brand__icontains=term) |
            Q(category__icontains=term) |
            Q(sizes__icontains=term)
        )
    return products


def search(request):
    q = request.GET.get('q', '').strip()
    products = _search_products(q) if q else Product.objects.none()
    return render(request, 'search_results.html', {
        'query': q,
        'products': products,
        'count': products.count(),
    })


def search_suggest(request):
    q = request.GET.get('q', '').strip()
    if len(q) < 2:
        return JsonResponse({'results': []})
    results = [
        {'name': p.name, 'price': str(p.price),
         'image': p.image.url if p.image else ''}
        for p in _search_products(q)[:6]
    ]
    return JsonResponse({'results': results})


# ---------- Pages ----------
def NavigationBar(request):
    return render(request, 'navbar.html')


def Home(request):
    # Product.objects only returns products still on sale: sold or removed ones are hidden
    products = Product.objects.order_by('-created_at')

    active_brand = None
    brand_slug = request.GET.get('brand', '').strip()
    if brand_slug:
        active_brand = Brand.objects.filter(slug=brand_slug, is_active=True).first()
        if active_brand:
            products = products.filter(brand__iexact=active_brand.name)

    # The category strip links to /?category=<slug>#products
    active_category = None
    category_slug = request.GET.get('category', '').strip()
    if category_slug:
        active_category = Category.objects.filter(slug=category_slug, is_active=True).first()
        if active_category:
            products = products.filter(category__iexact=active_category.name)

    return render(request, 'home.html', {
        "products": products,
        "brands": Brand.objects.filter(is_active=True),
        "active_brand": active_brand,
        "categories": Category.objects.filter(is_active=True),
        "active_category": active_category,
    })



def Products(request):
    return render(request, 'products.html', {"products": Product.objects.all()})


def Brands(request):
    return render(request, 'brands.html', {
        "brands": Brand.objects.filter(is_active=True),
    })


def Categories(request):
    return render(request, 'categories.html', {
        "categories": Category.objects.filter(is_active=True),
    })


def New_Arrivals(request):
    return render(request, 'new_arrivals.html')


def Badges(request):
    return render(request, 'badges.html')


def Footer(request):
    return render(request, 'footer.html')


# ---------- Stock: which products can still be bought ----------
def ProductAvailability(request):
    """The products section asks this every 30 seconds, so a pair that was just sold
    disappears from pages that are already open.
    Example: /api/availability/?ids=3,7,9

    'available' = still on sale (anything missing from it was sold or removed).
    'on_hold'   = on sale, but another customer is paying for it right now."""
    ids = [int(i) for i in request.GET.get('ids', '').split(',') if i.strip().isdecimal()][:300]
    live = Product.objects.filter(pk__in=ids)
    response = JsonResponse({
        'available': list(live.values_list('pk', flat=True)),
        'on_hold': list(live.on_hold().values_list('pk', flat=True)),
    })
    response['Cache-Control'] = 'no-store'
    return response


# ---------- Company / About ----------
JOBS = [
    {"title": "Store Associate", "type": "Full-time", "location": "On-site", "desc": "Help customers find the right fit and keep the shop floor tidy."},
    {"title": "Customer Support Agent", "type": "Full-time", "location": "Remote", "desc": "Answer orders and returns questions by email and chat."},
    {"title": "Product Photographer", "type": "Contract", "location": "On-site", "desc": "Shoot clean, consistent product photos for the catalogue."},
]

BLOG_POSTS = [
    {"title": "How to Choose the Right Running Shoe", "category": "Guides", "date": "Nov 20, 2026", "excerpt": "Cushioning, drop, and fit: what actually matters before you buy."},
    {"title": "Spotting Authentic Sneakers", "category": "Tips", "date": "Nov 8, 2026", "excerpt": "Five checks that help you tell the real thing from a fake."},
    {"title": "Caring for Your Shoes", "category": "Care", "date": "Oct 25, 2026", "excerpt": "Simple cleaning habits that make a pair last twice as long."},
]

STORES = [
    {"name": "Main Store", "address": "123 Example Street, City Centre", "hours": "Mon-Sat, 9am-7pm", "phone": "+254 700 000 001"},
    {"name": "Mall Branch", "address": "Level 2, Example Mall", "hours": "Daily, 10am-8pm", "phone": "+254 700 000 002"},
]


def About(request):
    if request.method == "POST":
        name = request.POST.get("name", "").strip()[:150]
        email = request.POST.get("email", "").strip()
        business = request.POST.get("business", "").strip()[:200]
        try:
            validate_email(email)
        except ValidationError:
            email = ""

        if name and email and business:
            SellerApplication.objects.create(name=name, email=email, business=business)
            messages.success(request, "Thanks! We've received your application and will be in touch soon.")
        else:
            messages.error(request, "Please fill in your name, a valid email, and business name.")
        return redirect(f"{reverse('about')}#seller")

    return render(request, 'about.html', {
        "jobs": JOBS,
        "posts": BLOG_POSTS,
        "stores": STORES,
    })


# ---------- Customer care ----------
CUSTOMER_CARE_FAQS = [
    {"q": "How long does delivery take?", "a": "Standard delivery takes 3-5 business days. Express delivery takes 1-2 business days."},
    {"q": "Can I change or cancel my order?", "a": "Yes, within 1 hour of placing it. Contact us as soon as possible and we'll help."},
    {"q": "Are your products authentic?", "a": "Yes. Every item is sourced directly from the brand or an authorized distributor."},
    {"q": "Which payment methods do you accept?", "a": "We accept M-Pesa. You'll get a payment prompt on your phone at checkout."},
    {"q": "How do I track my order?", "a": "Sign in and open My Orders to see your order."},
]

SIZE_GUIDE = [
    {"us": "7",  "uk": "6",  "eu": "40",   "cm": "25"},
    {"us": "8",  "uk": "7",  "eu": "41",   "cm": "26"},
    {"us": "9",  "uk": "8",  "eu": "42.5", "cm": "27"},
    {"us": "10", "uk": "9",  "eu": "44",   "cm": "28"},
    {"us": "11", "uk": "10", "eu": "45",   "cm": "29"},
    {"us": "12", "uk": "11", "eu": "46",   "cm": "30"},
]


def CustomerCare(request):
    return render(request, 'customer_care.html', {
        "faqs": CUSTOMER_CARE_FAQS,
        "sizes": SIZE_GUIDE,
    })


# ---------- Checkout ----------
DELIVERY_FEE = Decimal('0')     # set your delivery price here, e.g. Decimal('300')
MAX_QTY = 1                     # each listing is a single pair; keep in step with MAX_QTY in cart_modal.html
PROMPT_COOLDOWN = 60            # seconds between prompts for one order or one phone


class _HoldFailed(Exception):
    """Raised inside a transaction so a half-finished hold is rolled back."""


def _held_by_user(product, user):
    """True if the hold on this product belongs to one of this customer's own orders."""
    if not product.reserved_order_id:
        return False
    return Order.objects.filter(pk=product.reserved_order_id, user=user).exists()


def _build_order_lines(cart_json, user):
    """Turn the browser's cart into order lines. Prices always come from the
    database, never from the browser, so a customer can't change what they pay.
    Product.objects only finds products still on sale, so sold pairs are refused here.
    Pairs that another customer is paying for right now are refused too."""
    try:
        raw = json.loads(cart_json or '[]')
    except ValueError:
        return [], "We couldn't read your cart. Please try again."
    if not isinstance(raw, list) or not raw:
        return [], "Your cart is empty."

    lines = []
    seen = set()
    for entry in raw[:50]:
        try:
            product = Product.objects.get(pk=int(entry.get('id')))
        except (AttributeError, TypeError, ValueError, OverflowError, Product.DoesNotExist):
            return [], "An item in your cart is no longer available. Please remove it and try again."
        if product.pk in seen:                  # the same pair can only be ordered once
            continue
        seen.add(product.pk)

        if product.is_on_hold and not _held_by_user(product, user):
            return [], (f"{product.name} is being paid for by another customer right now. "
                        "Please remove it from your cart, or check back in a few minutes.")

        try:
            qty = max(1, min(MAX_QTY, int(entry.get('qty', 1))))
        except (TypeError, ValueError, OverflowError):
            qty = 1
        lines.append({
            'product': product,
            'size': str(entry.get('size') or '')[:100],
            'qty': qty,
        })
    return lines, None


def _order_product_ids(order):
    return list({pid for pid in order.items.values_list('product_id', flat=True) if pid})


def _sold_out_items(order):
    """Names of items in this order that are no longer on sale (sold to someone else or removed)."""
    return [i.product_name for i in order.items.select_related('product')
            if i.product is None or i.product.deleted_at is not None]


def _mark_items_sold(order):
    """Take every product in a paid order off sale (soft delete + sold_at).
    Returns True if one of them had already been sold to someone else."""
    product_ids = set(_order_product_ids(order))
    if not product_ids:
        return False
    sold_now = Product.all_objects.filter(pk__in=product_ids).mark_sold()
    return sold_now < len(product_ids)


def _hold_items(order):
    """Lock every pair in this order for the customer, all or nothing.
    Returns False if even one pair is held by somebody else or was just sold."""
    product_ids = _order_product_ids(order)
    if not product_ids:
        return False
    try:
        with transaction.atomic():
            locked = Product.objects.filter(pk__in=product_ids).reserve(order)
            if locked < len(product_ids):
                raise _HoldFailed()           # undoes the pairs that did get locked
    except _HoldFailed:
        return False
    return True


def _sold_message(names):
    return (f"Sorry, {', '.join(names)} {'has' if len(names) == 1 else 'have'} just been sold. "
            "Please remove it from your cart and place a new order.")


def _cooldown_keys(order):
    return [f"stk_order_{order.pk}", f"stk_phone_{order.phone}"]


def _start_cooldown(order):
    """False if a prompt went to this order or phone moments ago."""
    taken = []
    for key in _cooldown_keys(order):
        if not cache.add(key, 1, PROMPT_COOLDOWN):
            cache.delete_many(taken)
            return False
        taken.append(key)
    return True


def _send_stk_push(order):
    """Ask M-Pesa to prompt the customer's phone. Returns an error message, or None on success."""
    if order.status == Order.Status.CANCELLED:
        return "This order was cancelled. Please place a new one."
    if order.mpesa_receipt:      # money already arrived, e.g. an amount mismatch
        return "We already received a payment for this order. Please contact us."

    # Don't ask anyone to pay for a pair that has just been sold
    gone = _sold_out_items(order)
    if gone:
        return _sold_message(gone)

    if not _start_cooldown(order):
        return "A payment prompt was just sent. Please answer it, or wait a minute and try again."

    # Lock the pairs first: only one customer at a time can be asked to pay for a pair
    if not _hold_items(order):
        cache.delete_many(_cooldown_keys(order))
        gone = _sold_out_items(order)
        if gone:
            return _sold_message(gone)
        held = list(Product.objects.filter(pk__in=_order_product_ids(order))
                    .on_hold().values_list('name', flat=True))
        names = ", ".join(held) if held else "An item in your cart"
        return (f"{names} {'is' if len(held) <= 1 else 'are'} being paid for by another customer "
                "right now. Please try again in a few minutes. If they don't complete the "
                "payment, it will be available again.")

    try:
        result = stk_push(order.phone, order.total, order.reference)
    except MpesaError as exc:
        if not exc.maybe_sent:   # only free the pairs if no prompt can be open
            Product.all_objects.release(order)
            cache.delete_many(_cooldown_keys(order))
        return str(exc)

    # Keep every ID, so a late callback for an older prompt still finds the order
    PaymentAttempt.objects.create(order=order, checkout_request_id=result['checkout_request_id'])
    order.mpesa_checkout_request_id = result['checkout_request_id']
    order.mpesa_merchant_request_id = result['merchant_request_id']
    order.payment_result_code = None          # clear any earlier failure
    order.payment_result_desc = ''
    order.save(update_fields=[
        'mpesa_checkout_request_id', 'mpesa_merchant_request_id',
        'payment_result_code', 'payment_result_desc', 'updated_at',
    ])
    return None


@login_required
def Checkout(request):
    u = request.user
    initial = {
        'full_name': u.get_full_name(), 'email': u.email, 'phone': u.phone,
        'address': u.address, 'city': u.city, 'county': u.county,
    }

    form = CheckoutForm(request.POST or None, initial=initial)
    cart_error = None

    if request.method == 'POST':
        lines, cart_error = _build_order_lines(request.POST.get('cart_json'), request.user)

        if form.is_valid() and not cart_error:
            with transaction.atomic():
                order = form.save(commit=False)
                order.payment_method = Order.PaymentMethod.MPESA
                order.user = request.user
                order.subtotal = sum((l['product'].price * l['qty'] for l in lines), Decimal('0'))
                order.delivery_fee = DELIVERY_FEE
                order.total = order.subtotal + order.delivery_fee
                order.save()

                OrderItem.objects.bulk_create([
                    OrderItem(order=order, product=l['product'],
                              product_name=l['product'].name,
                              unit_price=l['product'].price,
                              size=l['size'], quantity=l['qty'])
                    for l in lines
                ])

            # The prompt is a network call, so it is sent after the order is safely saved
            error = _send_stk_push(order)
            if error:
                request.session['pay_error'] = error
            return redirect('order_pay', reference=order.reference)

    return render(request, 'checkout.html', {
        'form': form, 'cart_error': cart_error, 'delivery_fee': DELIVERY_FEE,
    })


@login_required
def OrderPay(request, reference):
    order = get_object_or_404(Order, reference=reference, user=request.user)
    if order.is_paid:
        return redirect('order_confirmation', reference=order.reference)

    error = request.session.pop('pay_error', None)

    if request.method == 'POST':                         # "send the prompt again"
        phone = normalize_kenyan_phone(request.POST.get('phone'))
        if not phone:
            error = "Enter a valid M-Pesa number, e.g. 0712 345 678."
        else:
            if phone != order.phone:
                order.phone = phone
                order.save(update_fields=['phone', 'updated_at'])
            error = _send_stk_push(order)
            if not error:
                return redirect('order_pay', reference=order.reference)

    return render(request, 'order_pay.html', {
        'order': order, 'state': order.payment_state, 'error': error,
    })


@login_required
def OrderPaymentStatus(request, reference):
    order = get_object_or_404(Order, reference=reference, user=request.user)
    return JsonResponse({'state': order.payment_state, 'message': order.payment_result_desc})


@csrf_exempt
@require_POST
def MpesaCallback(request, secret):
    """Safaricom calls this after the customer answers (or ignores) the STK prompt."""
    expected = settings.MPESA.get('CALLBACK_SECRET', '')
    if not expected or not hmac.compare_digest(secret.encode(), expected.encode()):
        raise Http404

    try:
        callback = json.loads(request.body)['Body']['stkCallback']
        checkout_id = str(callback['CheckoutRequestID'] or '')
        result_code = int(callback['ResultCode'])
        result_desc = str(callback.get('ResultDesc', ''))[:255]
        items = {i.get('Name'): i.get('Value')
                 for i in (callback.get('CallbackMetadata') or {}).get('Item', [])
                 if isinstance(i, dict)}
    except (ValueError, KeyError, TypeError, AttributeError):
        return HttpResponseBadRequest("Bad payload")
    if not checkout_id:          # '' would match orders that never had a prompt
        return HttpResponseBadRequest("Bad payload")

    receipt = str(items.get('MpesaReceiptNumber') or '')[:30]
    accepted = JsonResponse({'ResultCode': 0, 'ResultDesc': 'Accepted'})

    with transaction.atomic():
        attempt = PaymentAttempt.objects.filter(checkout_request_id=checkout_id).first()
        lookup = ({'pk': attempt.order_id} if attempt
                  else {'mpesa_checkout_request_id': checkout_id})   # orders made before this change
        order = Order.objects.select_for_update().filter(**lookup).first()

        if order is None:
            logger.error("M-Pesa callback for unknown request %s (result %s, receipt %s)",
                         checkout_id, result_code, receipt or '-')
            return accepted

        if order.is_paid:        # Safaricom can send the same callback twice
            if result_code == 0 and receipt and receipt != order.mpesa_receipt:
                logger.error("Order %s paid twice. Refund receipt %s", order.reference, receipt)
            return accepted

        # An older prompt failing must not undo a newer one that is still open
        if result_code != 0 and checkout_id != order.mpesa_checkout_request_id:
            return accepted

        order.payment_result_code = result_code
        order.payment_result_desc = result_desc
        fields = ['payment_result_code', 'payment_result_desc', 'updated_at']

        if result_code == 0:
            try:
                amount = Decimal(str(items.get('Amount')))
            except (InvalidOperation, TypeError):
                amount = None

            order.mpesa_receipt = receipt
            order.paid_amount = amount
            fields += ['mpesa_receipt', 'paid_amount']

            # Only mark Paid if M-Pesa received at least what we asked for
            required = order.total.quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            if amount is not None and amount.is_finite() and amount >= required:
                order.status = Order.Status.PAID
                order.paid_at = timezone.now()
                fields += ['status', 'paid_at']

                # Payment confirmed: take the pairs off sale so they leave the shop
                # (this also clears the payment hold)
                if _mark_items_sold(order):
                    # Safety net: e.g. a payment arriving after the hold ran out
                    order.payment_result_desc = 'Paid, but an item was already sold. Refund this customer.'
                    logger.error("Order %s contains an item that was already sold", order.reference)
            else:
                order.payment_result_desc = 'Amount mismatch, review this order manually'
                logger.error("Amount mismatch on %s: got %s, expected %s",
                             order.reference, amount, required)
        else:
            # Cancelled, wrong PIN, timed out...: free the pairs so others can buy them
            Product.all_objects.release(order)
            cache.delete_many(_cooldown_keys(order))     # let them retry at once

        order.save(update_fields=fields)

    return accepted


@login_required
def OrderConfirmation(request, reference):
    # Only the customer who placed the order can open this page
    order = get_object_or_404(Order, reference=reference, user=request.user)
    return render(request, 'order_confirmation.html', {'order': order})


# ---------- Receipt (PDF) ----------
STORE_NAME = "African Thrift"      # change to your shop name


def _kes(value):
    return f"KES {value:,.0f}"


@login_required
def OrderReceipt(request, reference):
    # Only the customer who placed the order can download its receipt
    order = get_object_or_404(Order, reference=reference, user=request.user)
    items = list(order.items.all())

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4,
        leftMargin=18 * mm, rightMargin=18 * mm, topMargin=18 * mm, bottomMargin=18 * mm,
        title=f"Receipt {order.reference}",
    )

    base = getSampleStyleSheet()['Normal']
    title = ParagraphStyle('title', parent=base, fontName='Helvetica-Bold', fontSize=20, leading=24)
    label = ParagraphStyle('label', parent=base, fontName='Helvetica-Bold', fontSize=8,
                           textColor=colors.HexColor('#777777'), spaceAfter=3)
    small = ParagraphStyle('small', parent=base, fontSize=9, leading=12)
    right = ParagraphStyle('right', parent=small, alignment=2)

    ink = colors.HexColor('#111111')
    lime = colors.HexColor('#c4e538')
    rule = colors.HexColor('#e3e3e3')

    # ---- Header ----
    placed = timezone.localtime(order.created_at).strftime('%d %b %Y, %H:%M')
    header = Table([[
        [Paragraph(escape(STORE_NAME), title), Paragraph("Order receipt", small)],
        [Paragraph(f"<b>{order.reference}</b>", right), Paragraph(placed, right)],
    ]], colWidths=[100 * mm, 74 * mm])
    header.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LINEBELOW', (0, 0), (-1, 0), 2, lime),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
    ]))

    # ---- Delivery + payment ----
    place = ", ".join(p for p in (order.city, order.county) if p)
    address_lines = [order.full_name, order.address, place, order.phone, order.email]
    deliver = [Paragraph("DELIVER TO", label)] + [
        Paragraph(escape(line), small) for line in address_lines if line]
    payment = [
        Paragraph("PAYMENT", label),
        Paragraph(escape(order.get_payment_method_display()), small),
        Paragraph(f"Status: {escape(order.get_status_display())}", small),
    ]
    info = Table([[deliver, payment]], colWidths=[100 * mm, 74 * mm])
    info.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP')]))

    # ---- Items ----
    rows = [["ITEM", "SIZE", "QTY", "PRICE", "TOTAL"]]
    for it in items:
        rows.append([
            Paragraph(escape(it.product_name), small),
            Paragraph(escape(it.size or "-"), small),
            str(it.quantity), _kes(it.unit_price), _kes(it.line_total),
        ])
    table = Table(rows, colWidths=[72 * mm, 26 * mm, 14 * mm, 31 * mm, 31 * mm], repeatRows=1)
    table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.HexColor('#777777')),
        ('LINEBELOW', (0, 0), (-1, 0), 0.8, ink),
        ('LINEBELOW', (0, 1), (-1, -1), 0.4, rule),
        ('ALIGN', (2, 0), (-1, -1), 'RIGHT'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))

    # ---- Totals ----
    delivery_text = _kes(order.delivery_fee) if order.delivery_fee > 0 else "Free"
    totals = Table([
        ["Subtotal", _kes(order.subtotal)],
        ["Delivery", delivery_text],
        ["Total", _kes(order.total)],
    ], colWidths=[40 * mm, 34 * mm], hAlign='RIGHT')
    totals.setStyle(TableStyle([
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
        ('FONTNAME', (0, 2), (-1, 2), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 2), (-1, 2), 11),
        ('LINEABOVE', (0, 2), (-1, 2), 0.8, ink),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))

    thanks = Paragraph(
        "Thank you for shopping with us. Keep this receipt and quote your reference "
        "for returns and support.", small)

    doc.build([
        header, Spacer(1, 8 * mm), info, Spacer(1, 8 * mm),
        table, Spacer(1, 6 * mm), totals, Spacer(1, 12 * mm), thanks,
    ])

    response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="receipt-{order.reference}.pdf"'
    return response


ORDERS_PER_PAGE = 8

ORDER_FILTERS = [
    ('all', 'All'),
    ('unpaid', 'Awaiting payment'),
    ('paid', 'Paid'),
    ('cancelled', 'Cancelled'),
]


# ---------- My orders ----------
@login_required
def MyOrders(request):
    show = request.GET.get('show', 'all')

    orders = (Order.objects.filter(user=request.user)
              .prefetch_related('items__product'))  # one query for items + pictures

    if show == 'unpaid':
        orders = orders.filter(paid_at__isnull=True).exclude(status=Order.Status.CANCELLED)
    elif show == 'paid':
        orders = orders.filter(paid_at__isnull=False)
    elif show == 'cancelled':
        orders = orders.filter(status=Order.Status.CANCELLED)
    else:
        show = 'all'

    page = Paginator(orders, ORDERS_PER_PAGE).get_page(request.GET.get('page'))

    return render(request, 'orders.html', {
        'page_obj': page,
        'show': show,
        'filters': ORDER_FILTERS,
    })


# ---------- Wishlist ----------
@login_required
def MyWishlist(request):
    # The hearts on the shop save to the browser, so this page reads them there (see the template)
    return render(request, 'wishlist.html')


# ---------- Addresses ----------
@login_required
def MyAddresses(request):
    user = request.user
    form = AddressForm(request.POST or None, initial={
        'address': user.address, 'city': user.city, 'county': user.county,
        'postal_code': user.postal_code, 'country': user.country or 'Kenya',
    })

    if request.method == 'POST' and form.is_valid():
        form.save(user)
        messages.success(request, "Your delivery address has been saved.")
        return redirect('my_addresses')

    return render(request, 'addresses.html', {
        'form': form,
        'has_address': bool(user.address and user.city),
    })


# ---------- Payments ----------
@login_required
def MyPayments(request):
    user = request.user

    form = MpesaNumberForm(request.POST or None, initial={'phone': user.phone})
    if request.method == 'POST' and form.is_valid():
        user.phone = form.cleaned_data['phone']
        user.save(update_fields=['phone', 'updated_at'])
        messages.success(request, "Your M-Pesa number has been saved.")
        return redirect('my_payments')

    # Every order that has had a payment prompt, plus every paid order
    attempts = (Order.objects.filter(user=user)
                .filter(Q(paid_at__isnull=False) | ~Q(mpesa_checkout_request_id=''))
                .order_by('-created_at'))

    paid = attempts.filter(paid_at__isnull=False)
    total_paid = paid.aggregate(total=Sum('total'))['total'] or 0

    return render(request, 'payments.html', {
        'form': form,
        'payments': attempts[:30],
        'paid_count': paid.count(),
        'total_paid': total_paid,
    })