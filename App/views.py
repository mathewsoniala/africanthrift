from django.shortcuts import render,redirect
from django.urls import reverse
from django.contrib import messages

from django.contrib.auth import login, logout
from django.contrib.auth.forms import AuthenticationForm
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .forms import SignUpForm

PRODUCTS = [
    {"name": "Nike Air Force 1 '07", "category": "Men's Shoes", "price": 115, "rating": 4.8, "reviews": "2.4k", "image": "images/products/Air.png"},
    {"name": "Adidas Superstar", "category": "Men's Shoes", "price": 90, "rating": 4.7, "reviews": "1.8k", "image": "images/products/Addidas.png"},
    {"name": "Air Jordan 1 Mid", "category": "Men's Shoes", "price": 140, "rating": 4.9, "reviews": "3.2k", "image": "images/products/hoka.png"},
    {"name": "New Balance 530", "category": "Unisex Shoes", "price": 120, "rating": 4.6, "reviews": "980", "image": "images/products/brooks.png"},
    {"name": "Vans Old Skool", "category": "Unisex Shoes", "price": 70, "rating": 4.7, "reviews": "1.4k", "image": "images/products/mizuno.png"},
]
# Create your views here.

def SignUp(request):
    if request.user.is_authenticated:
        return redirect('home')

    form = SignUpForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.save()
        login(request, user)          # sign them in straight after registering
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

def NavigationBar(request):
    return render(request, 'navbar.html')

def Home(request):
    return render(request, 'home.html',  {"products": PRODUCTS})

def Brands(request):
    return render(request, 'brands.html')

def Categories(request):
    return render(request, 'categories.html')

def New_Arrivals(request):
    return render(request, 'new_arrivals.html')

from django.shortcuts import render

def Products(request):
    return render(request, 'products.html', {"products": PRODUCTS})

def Badges(request):
    return render(request, 'badges.html')

def Footer(request):
    return render(request, 'footer.html')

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

