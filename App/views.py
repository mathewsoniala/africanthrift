from django.shortcuts import render, redirect
from django.urls import reverse
from django.contrib import messages

from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from django.db.models import Q
from django.http import JsonResponse

from .models import Product
from .forms import SignUpForm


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
    products = Product.objects.all()[:8]        # newest 8 for the featured grid
    return render(request, 'home.html', {"products": products})


def Products(request):
    return render(request, 'products.html', {"products": Product.objects.all()})


def Brands(request):
    return render(request, 'brands.html')


def Categories(request):
    return render(request, 'categories.html')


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