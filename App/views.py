import hashlib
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
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .forms import AddressForm, CheckoutForm, MpesaNumberForm, SignUpForm
from .models import (
    Brand, Category, Order, OrderItem, PaymentAttempt, Product,
    SellerApplication, get_store_settings,
)
from .mpesa import MpesaError, stk_push
from .utils import normalize_kenyan_phone

logger = logging.getLogger(__name__)


# ---------- Auth ----------
LOGIN_MAX_ATTEMPTS = 10
LOGIN_LOCK_SECONDS = 15 * 60


def _login_key(username):
    digest = hashlib.sha256(username.strip().lower().encode()).hexdigest()
    return f"login_attempts:{digest}"


@sensitive_post_parameters('password1', 'password2')
@never_cache
def SignUp(request):
    if request.user.is_authenticated:
        return redirect('home')

    form = SignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user, backend='django.contrib.auth.backends.ModelBackend')
        return redirect('home')

    return render(request, 'signup.html', {"form": form})


@sensitive_post_parameters('password')
@never_cache
def Signin(request):
    if request.user.is_authenticated:
        return redirect('home')

    next_url = request.POST.get('next') or request.GET.get('next') or ''

    def show(form, **extra):
        status = 429 if extra.get('locked') else 200
        context = {'form': form, 'next': next_url, **extra}
        return render(request, 'signin.html', context, status=status)

    if request.method != 'POST':
        return show(AuthenticationForm(request))

    key = _login_key(request.POST.get('username', ''))
    attempts = cache.get(key, 0)
    if attempts >= LOGIN_MAX_ATTEMPTS:
        logger.warning("Sign-in blocked after too many failed attempts")
        return show(AuthenticationForm(request), locked=True)

    # Count the attempt before checking the password; success clears it.
    cache.set(key, attempts + 1, LOGIN_LOCK_SECONDS)

    form = AuthenticationForm(request, data=request.POST)
    if not form.is_valid():
        return show(form)

    cache.delete(key)
    login(request, form.get_user())
    if not request.POST.get('remember'):
        request.session.set_expiry(0)

    if next_url and url_has_allowed_host_and_scheme(
            next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return redirect(next_url)
    return redirect('home')


@require_POST
def Signout(request):
    logout(request)
    return redirect('home')


# ---------- Search ----------
MAX_SEARCH_LENGTH = 100
MAX_SEARCH_TERMS = 8


def _search_query(request):
    return request.GET.get('q', '').strip()[:MAX_SEARCH_LENGTH]


def _search_products(q):
    products = Product.objects.all()
    for term in q.split()[:MAX_SEARCH_TERMS]:
        products = products.filter(
            Q(name__icontains=term) |
            Q(brand__icontains=term) |
            Q(category__icontains=term) |
            Q(sizes__icontains=term)
        )
    return products


def search(request):
    q = _search_query(request)
    products = _search_products(q) if q else Product.objects.none()
    return render(request, 'search_results.html', {
        'query': q,
        'products': products,
        'count': products.count(),
    })


def search_suggest(request):
    q = _search_query(request)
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
    products = Product.objects.order_by('-created_at')

    active_brand = None
    brand_slug = request.GET.get('brand', '').strip()
    if brand_slug:
        active_brand = Brand.objects.filter(slug=brand_slug, is_active=True).first()
        if active_brand:
            products = products.filter(brand__iexact=active_brand.name)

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
    qs = Product.objects.all().prefetch_related("offers")

    sort = request.GET.get("sort", "")
    heading = "Featured Products"

    if sort == "latest":
        qs = qs.order_by("-created_at")
        heading = "Latest Products"
    elif sort == "price-asc":
        qs = qs.order_by("price")
    elif sort == "price-desc":
        qs = qs.order_by("-price")
    elif sort == "rating":
        qs = qs.order_by("-rating")

    return render(request, "products_page.html", {
        "products": qs,
        "heading": heading,
    })


def SaleProducts(request):
    """Storefront page showing only products with a live offer."""
    products = (
        Product.objects
        .with_offers()
        .discounted()
        .select_related("reserved_order")
        .order_by("-created_at")
    )
    return render(request, "sale_products.html", {"products": products})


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


# ---------- Stock availability ----------
def ProductAvailability(request):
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
    {"title": "Store Associate", "type": "Full-time", "location": "On-site",
     "desc": "Help customers find the right fit and keep the shop floor tidy."},
    {"title": "Customer Support Agent", "type": "Full-time", "location": "Remote",
     "desc": "Answer orders and returns questions by email and chat."},
    {"title": "Product Photographer", "type": "Contract", "location": "On-site",
     "desc": "Shoot clean, consistent product photos for the catalogue."},
]

BLOG_POSTS = [
    {"title": "How to Choose the Right Running Shoe", "category": "Guides",
     "date": "Nov 20, 2026", "excerpt": "Cushioning, drop, and fit: what actually matters before you buy."},
    {"title": "Spotting Authentic Sneakers", "category": "Tips",
     "date": "Nov 8, 2026", "excerpt": "Five checks that help you tell the real thing from a fake."},
    {"title": "Caring for Your Shoes", "category": "Care",
     "date": "Oct 25, 2026", "excerpt": "Simple cleaning habits that make a pair last twice as long."},
]

STORES = [
    {"name": "Main Store", "address": "123 Example Street, City Centre",
     "hours": "Mon-Sat, 9am-7pm", "phone": "+254 700 000 001"},
    {"name": "Mall Branch", "address": "Level 2, Example Mall",
     "hours": "Daily, 10am-8pm", "phone": "+254 700 000 002"},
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
        "jobs": JOBS, "posts": BLOG_POSTS, "stores": STORES,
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
        "faqs": CUSTOMER_CARE_FAQS, "sizes": SIZE_GUIDE,
    })


# ---------- Checkout ----------
MAX_QTY = 1
PROMPT_COOLDOWN = 60


class _HoldFailed(Exception):
    """Raised inside a transaction so a half-finished hold is rolled back."""


def _held_by_user(product, user):
    if not product.reserved_order_id:
        return False
    return Order.objects.filter(pk=product.reserved_order_id, user=user).exists()


def _build_order_lines(cart_json, user):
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
        if product.pk in seen:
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
    return [i.product_name for i in order.items.select_related('product')
            if i.product is None or i.product.deleted_at is not None]


def _mark_items_sold(order):
    product_ids = set(_order_product_ids(order))
    if not product_ids:
        return False
    sold_now = Product.all_objects.filter(pk__in=product_ids).mark_sold()
    return sold_now < len(product_ids)


def _hold_items(order):
    product_ids = _order_product_ids(order)
    if not product_ids:
        return False
    try:
        with transaction.atomic():
            locked = Product.objects.filter(pk__in=product_ids).reserve(order)
            if locked < len(product_ids):
                raise _HoldFailed()
    except _HoldFailed:
        return False
    return True


def _sold_message(names):
    return (f"Sorry, {', '.join(names)} {'has' if len(names) == 1 else 'have'} just been sold. "
            "Please remove it from your cart and place a new order.")


def _cooldown_keys(order):
    return [f"stk_order_{order.pk}", f"stk_phone_{order.phone}"]


def _start_cooldown(order):
    taken = []
    for key in _cooldown_keys(order):
        if not cache.add(key, 1, PROMPT_COOLDOWN):
            cache.delete_many(taken)
            return False
        taken.append(key)
    return True


def _send_stk_push(order):
    if order.status == Order.Status.CANCELLED:
        return "This order was cancelled. Please place a new one."
    if order.mpesa_receipt:
        return "We already received a payment for this order. Please contact us."

    gone = _sold_out_items(order)
    if gone:
        return _sold_message(gone)

    if not _start_cooldown(order):
        return "A payment prompt was just sent. Please answer it, or wait a minute and try again."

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
        # Only release the hold if we are sure no prompt went out
        if not getattr(exc, 'maybe_sent', False):
            Product.all_objects.release(order)
            cache.delete_many(_cooldown_keys(order))
        return str(exc)

    PaymentAttempt.objects.create(order=order, checkout_request_id=result['checkout_request_id'])
    order.mpesa_checkout_request_id = result['checkout_request_id']
    order.mpesa_merchant_request_id = result['merchant_request_id']
    order.payment_result_code = None
    order.payment_result_desc = ''
    order.save(update_fields=[
        'mpesa_checkout_request_id', 'mpesa_merchant_request_id',
        'payment_result_code', 'payment_result_desc', 'updated_at',
    ])
    return None


@login_required
def Checkout(request):
    u = request.user
    store = get_store_settings()
    delivery_fee = store.delivery_fee

    initial = {
        'full_name': u.get_full_name(), 'email': u.email, 'phone': u.phone,
        'address': u.address, 'city': u.city, 'county': u.county,
    }
    form = CheckoutForm(request.POST or None, initial=initial)
    cart_error = None

    if request.method == 'POST':
        lines, cart_error = _build_order_lines(request.POST.get('cart_json'), u)

        if form.is_valid() and not cart_error:
            with transaction.atomic():
                order = form.save(commit=False)
                order.payment_method = Order.PaymentMethod.MPESA
                order.user = u
                order.subtotal = sum(
                    (line['product'].price * line['qty'] for line in lines), Decimal('0'))
                order.delivery_fee = delivery_fee  # snapshot into the order
                order.total = order.subtotal + order.delivery_fee
                order.save()

                OrderItem.objects.bulk_create([
                    OrderItem(order=order, product=line['product'],
                              product_name=line['product'].name,
                              unit_price=line['product'].price,
                              size=line['size'], quantity=line['qty'],
                              seller=line['product'].seller)
                    for line in lines
                ])

            error = _send_stk_push(order)
            if error:
                request.session['pay_error'] = error
            return redirect('order_pay', reference=order.reference)

    return render(request, 'checkout.html', {
        'form': form,
        'cart_error': cart_error,
        'delivery_fee': delivery_fee,
    })


@login_required
def OrderPay(request, reference):
    order = get_object_or_404(Order, reference=reference, user=request.user)
    if order.is_paid:
        return redirect('order_confirmation', reference=order.reference)

    error = request.session.pop('pay_error', None)

    if request.method == 'POST':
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


# ---------- M-Pesa callback ----------
@csrf_exempt
@require_POST
def MpesaCallback(request, secret):
    """Safaricom POSTs here after the customer answers or ignores the STK prompt.

    Responsibilities:
      1. Validate the shared secret in the URL path.
      2. Parse the callback JSON safely.
      3. Find the Order via PaymentAttempt (preferred) or by CheckoutRequestID.
      4. Idempotency: ignore duplicate callbacks for an already-paid order.
      5. On success + correct amount: mark PAID, stamp paid_at, save receipt + amount,
         and mark the pair(s) sold so they leave the storefront.
      6. On failure: release held items so others can buy them.
      7. Always return {"ResultCode": 0} so Safaricom stops retrying.
    """
    # 1. Shared-secret check (path segment)
    expected = settings.MPESA.get('CALLBACK_SECRET', '')
    if not expected or not hmac.compare_digest(str(secret), expected):
        logger.warning("M-Pesa callback: invalid secret")
        raise Http404

    # 2. Parse the callback payload
    try:
        callback = json.loads(request.body)['Body']['stkCallback']
        checkout_id = str(callback['CheckoutRequestID'] or '')
        result_code = int(callback['ResultCode'])
        result_desc = str(callback.get('ResultDesc', ''))[:255]
        items = {
            i.get('Name'): i.get('Value')
            for i in (callback.get('CallbackMetadata') or {}).get('Item', [])
            if isinstance(i, dict)
        }
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        logger.warning("M-Pesa callback: bad payload (%s)", exc)
        return HttpResponseBadRequest("Bad payload")

    if not checkout_id:
        return HttpResponseBadRequest("Bad payload")

    receipt = str(items.get('MpesaReceiptNumber') or '')[:30]
    accepted = JsonResponse({'ResultCode': 0, 'ResultDesc': 'Accepted'})
    logger.info("M-Pesa callback: checkout=%s result=%s receipt=%s",
                checkout_id, result_code, receipt or '-')

    # 3. Lock and update the order atomically
    with transaction.atomic():
        attempt = PaymentAttempt.objects.filter(checkout_request_id=checkout_id).first()
        lookup = ({'pk': attempt.order_id} if attempt
                  else {'mpesa_checkout_request_id': checkout_id})
        order = Order.objects.select_for_update().filter(**lookup).first()

        if order is None:
            logger.error("M-Pesa callback: no order for checkout=%s result=%s receipt=%s",
                         checkout_id, result_code, receipt or '-')
            return accepted

        # 4. Duplicate callback for an already-paid order
        if order.is_paid:
            if result_code == 0 and receipt and receipt != order.mpesa_receipt:
                logger.error("Order %s paid twice. Refund receipt %s",
                             order.reference, receipt)
            return accepted

        # 5. Ignore a stale failure when a newer prompt is still open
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

            required = order.total.quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            if amount is not None and amount.is_finite() and amount >= required:
                order.status = Order.Status.PAID
                order.paid_at = timezone.now()
                fields += ['status', 'paid_at']

                # Mark the pair(s) sold: clears hold and removes from storefront
                if _mark_items_sold(order):
                    order.payment_result_desc = 'Paid, but an item was already sold. Refund this customer.'
                    logger.error("Order %s contains an item that was already sold", order.reference)
                else:
                    logger.info("Order %s marked PAID (receipt=%s amount=%s)",
                                order.reference, receipt, amount)
            else:
                order.payment_result_desc = 'Amount mismatch, review this order manually'
                logger.error("Amount mismatch on %s: got %s, expected %s",
                             order.reference, amount, required)
        else:
            # Failed/cancelled prompt: release holds so others can buy
            Product.all_objects.release(order)
            cache.delete_many(_cooldown_keys(order))
            logger.info("Order %s payment failed: result=%s desc=%s",
                        order.reference, result_code, result_desc)

        order.save(update_fields=fields)

    return accepted


@login_required
def OrderConfirmation(request, reference):
    order = get_object_or_404(Order, reference=reference, user=request.user)
    return render(request, 'order_confirmation.html', {'order': order})


# ---------- Receipt (PDF) ----------
STORE_NAME = "African Thrift"


def _kes(value):
    return f"KES {value:,.0f}"


@login_required
def OrderReceipt(request, reference):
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


# ---------- Account ----------
ORDERS_PER_PAGE = 8
ORDER_FILTERS = [
    ('all', 'All'),
    ('unpaid', 'Awaiting payment'),
    ('paid', 'Paid'),
    ('cancelled', 'Cancelled'),
]


@login_required
def MyOrders(request):
    show = request.GET.get('show', 'all')
    orders = (Order.objects.filter(user=request.user)
              .prefetch_related('items__product')
              .order_by('-created_at'))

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
        'page_obj': page, 'show': show, 'filters': ORDER_FILTERS,
    })


@login_required
def MyWishlist(request):
    return render(request, 'wishlist.html')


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


@login_required
def MyPayments(request):
    user = request.user
    form = MpesaNumberForm(request.POST or None, initial={'phone': user.phone})
    if request.method == 'POST' and form.is_valid():
        user.phone = form.cleaned_data['phone']
        user.save(update_fields=['phone', 'updated_at'])
        messages.success(request, "Your M-Pesa number has been saved.")
        return redirect('my_payments')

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