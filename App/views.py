import json
from decimal import Decimal
from io import BytesIO
from xml.sax.saxutils import escape

from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse, HttpResponseBadRequest, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .forms import CheckoutForm, SignUpForm
from .models import Brand, Category, Order, OrderItem, Product
from .mpesa import MpesaError, stk_push
from .utils import normalize_kenyan_phone

import hmac
import logging
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.views.decorators.csrf import csrf_exempt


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
    """Every word must match at least one field, so 'nike 42' works."""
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
        name = request.POST.get("name", "").strip()
        email = request.POST.get("email", "").strip()
        business = request.POST.get("business", "").strip()

        if name and email and business:
            # TODO: save to a SellerApplication model or email it to yourself
            messages.success(request, "Thanks! We've received your application and will be in touch soon.")
        else:
            messages.error(request, "Please fill in your name, email, and business name.")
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
    {"q": "Which payment methods do you accept?", "a": "We accept major cards and mobile payments. All payments are encrypted."},
    {"q": "How do I track my order?", "a": "You'll receive a tracking link by email once your order ships."},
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
MAX_QTY = 10


def _build_order_lines(cart_json):
    """Turn the browser's cart into order lines. Prices always come from the
    database, never from the browser, so a customer can't change what they pay."""
    try:
        raw = json.loads(cart_json or '[]')
    except ValueError:
        return [], "We couldn't read your cart. Please try again."
    if not isinstance(raw, list) or not raw:
        return [], "Your cart is empty."

    lines = []
    for entry in raw[:50]:
        try:
            product = Product.objects.get(pk=int(entry.get('id')))
        except (AttributeError, TypeError, ValueError, Product.DoesNotExist):
            return [], "An item in your cart is no longer available. Please remove it and try again."
        try:
            qty = max(1, min(MAX_QTY, int(entry.get('qty', 1))))
        except (TypeError, ValueError):
            qty = 1
        lines.append({
            'product': product,
            'size': str(entry.get('size') or '')[:100],
            'qty': qty,
        })
    return lines, None


def _send_stk_push(order):
    """Ask M-Pesa to prompt the customer's phone. Returns an error message, or None on success."""
    try:
        result = stk_push(order.phone, order.total, order.reference)
    except MpesaError as exc:
        return str(exc)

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
        lines, cart_error = _build_order_lines(request.POST.get('cart_json'))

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
        data = json.loads(request.body)
        callback = data['Body']['stkCallback']
        checkout_id = callback['CheckoutRequestID']
        result_code = int(callback['ResultCode'])
        result_desc = str(callback.get('ResultDesc', ''))[:255]
    except (ValueError, KeyError, TypeError):
        return HttpResponseBadRequest("Bad payload")

    accepted = JsonResponse({'ResultCode': 0, 'ResultDesc': 'Accepted'})

    with transaction.atomic():
        order = (Order.objects.select_for_update()
                 .filter(mpesa_checkout_request_id=checkout_id).first())
        if order is None:
            logger.warning("M-Pesa callback for unknown CheckoutRequestID %s", checkout_id)
            return accepted
        if order.is_paid:                       # Safaricom can send the same callback twice
            return accepted

        order.payment_result_code = result_code
        order.payment_result_desc = result_desc
        fields = ['payment_result_code', 'payment_result_desc', 'updated_at']

        if result_code == 0:
            items = {i.get('Name'): i.get('Value')
                     for i in (callback.get('CallbackMetadata') or {}).get('Item', [])
                     if isinstance(i, dict)}
            try:
                amount = Decimal(str(items.get('Amount')))
            except (InvalidOperation, TypeError):
                amount = None

            order.mpesa_receipt = str(items.get('MpesaReceiptNumber', ''))[:30]
            order.paid_amount = amount
            fields += ['mpesa_receipt', 'paid_amount']

            # Only mark Paid if M-Pesa received at least what we asked for
            required = order.total.quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            if amount is not None and amount >= required:
                order.status = Order.Status.PAID
                order.paid_at = timezone.now()
                fields += ['status', 'paid_at']
            else:
                order.payment_result_desc = 'Amount mismatch, review this order manually'
                logger.error("Amount mismatch on %s: got %s, expected %s",
                             order.reference, amount, required)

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