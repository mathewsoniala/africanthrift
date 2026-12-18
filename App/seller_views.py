"""Seller-facing views.

All endpoints here are protected by `seller_required`, which only allows
authenticated users whose `Seller` profile exists and is active.
"""
from functools import wraps

from django.contrib import messages
from django.contrib.auth import login, logout, update_session_auth_hash
from django.contrib.auth.forms import AuthenticationForm, PasswordChangeForm
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .finance import seller_finance
from .models import OrderItem, Payout, Product, get_store_settings

from django.shortcuts import get_object_or_404
from dashboard.forms import ProductForm
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import PasswordResetForm


from django.contrib.auth import views as auth_views
from django.urls import reverse_lazy



# ---------------------------------------------------------------------
# Decorator
# ---------------------------------------------------------------------
def seller_required(view):
    """Only active sellers may pass. Anonymous → seller sign-in; others → 403."""
    @wraps(view)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect("seller:signin")
        profile = getattr(request.user, "seller_profile", None)
        if not profile or not profile.is_active:
            raise PermissionDenied
        return view(request, *args, **kwargs)
    return _wrapped


# ---------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------
def _nav():
    return [
        ("home",     "Overview", "seller:home",     "i-grid"),
        ("products", "Products", "seller:products", "i-box"),
        ("orders",   "Orders",   "seller:orders",   "i-layers"),
        ("earnings", "Earnings", "seller:earnings", "i-chart"),
    ]


def _ctx(request, active):
    profile = getattr(request.user, "seller_profile", None)
    return {
        "nav": _nav(),
        "active": active,
        "seller": profile,
        "store_name": get_store_settings().store_name,
    }


def _seller_redirect_target(request, default="seller:home"):
    """Return ?next= if it's on this host; otherwise None (caller uses default)."""
    next_url = request.POST.get("next") or request.GET.get("next") or ""
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return next_url
    return None


# ---------------------------------------------------------------------
# Sign in / out
# ---------------------------------------------------------------------
def SellerSignin(request):
    """Sign in as an approved seller → redirect to /seller/."""
    # Already signed in as a seller → go straight in
    if request.user.is_authenticated and getattr(request.user, "seller_profile", None):
        return redirect("seller:home")

    next_url = request.POST.get("next") or request.GET.get("next") or ""
    form = AuthenticationForm(request, data=request.POST or None)

    if request.method == "POST" and form.is_valid():
        user = form.get_user()
        profile = getattr(user, "seller_profile", None)

        if not profile or not profile.is_active:
            if user.is_staff:
                form.add_error(None, "Admins should sign in at the admin dashboard.")
            else:
                form.add_error(
                    None,
                    "This account is not an active seller. Contact the store admin.",
                )
        else:
            login(request, user)
            if not request.POST.get("remember"):
                request.session.set_expiry(0)
            target = _seller_redirect_target(request) or "seller:home"
            return redirect(target)

    return render(request, "seller/signin.html", {
        "form": form,
        "next": next_url,
        "store_name": get_store_settings().store_name,
    })


@require_POST
def SellerSignout(request):
    logout(request)
    return redirect("seller:signin")


# ---------------------------------------------------------------------
# Dashboard pages
# ---------------------------------------------------------------------
@seller_required
def SellerHome(request):
    seller = request.user.seller_profile
    fin = seller_finance(seller)

    paid_orders = (
        OrderItem.objects
        .filter(seller=seller, order__paid_at__isnull=False)
        .values("order_id")
        .distinct()
        .count()
    )

    context = _ctx(request, "home")
    context.update({
        "fin": fin,
        "kpi": {
            "gross_label":    f"KSh {fin['gross']:,.0f}",
            "earnings_label": f"KSh {fin['earnings']:,.0f}",
            "balance_label":  f"KSh {fin['balance']:,.0f}",
            "orders":         paid_orders,
            "products":       Product.objects.filter(seller=seller).count(),
            "on_hold":        Product.objects.filter(seller=seller).on_hold().count(),
        },
        "recent_items": (
            OrderItem.objects
            .filter(seller=seller)
            .select_related("order", "product")
            .order_by("-id")[:10]
        ),
    })
    return render(request, "seller/home.html", context)


@seller_required
def SellerProducts(request):
    seller = request.user.seller_profile
    context = _ctx(request, "products")
    context["products"] = (
        Product.all_objects
        .filter(seller=seller)
        .order_by("-created_at")
    )
    return render(request, "seller/products.html", context)


@seller_required
def SellerOrders(request):
    seller = request.user.seller_profile
    context = _ctx(request, "orders")
    context["items"] = (
        OrderItem.objects
        .filter(seller=seller)
        .select_related("order", "product")
        .order_by("-id")
    )
    return render(request, "seller/orders.html", context)


@seller_required
def SellerEarnings(request):
    seller = request.user.seller_profile
    fin = seller_finance(seller)
    payouts = seller.payouts.all()
    can_request = (
        fin["balance"] >= fin["min_payout"]
        and not payouts.filter(status=Payout.Status.PENDING).exists()
    )
    context = _ctx(request, "earnings")
    context.update({
        "fin": fin,
        "payouts": payouts,
        "can_request": can_request,
    })
    return render(request, "seller/earnings.html", context)


@seller_required
@require_POST
def SellerRequestPayout(request):
    seller = request.user.seller_profile
    fin = seller_finance(seller)

    if fin["balance"] < fin["min_payout"]:
        messages.error(
            request,
            f"Minimum payout is KSh {fin['min_payout']:,.0f}.",
        )
        return redirect("seller:earnings")

    if seller.payouts.filter(status=Payout.Status.PENDING).exists():
        messages.info(
            request,
            "You already have a payout pending. Wait for it to be processed.",
        )
        return redirect("seller:earnings")

    with transaction.atomic():
        Payout.objects.create(seller=seller, amount=fin["balance"])

    messages.success(request, "Payout requested. The admin will process it shortly.")
    return redirect("seller:earnings")


# ---------------------------------------------------------------------
# Password change — replaces the temporary password given by the admin
# ---------------------------------------------------------------------
@seller_required
def SellerPassword(request):
    if request.method == "POST":
        form = PasswordChangeForm(request.user, request.POST)
        if form.is_valid():
            user = form.save()
            update_session_auth_hash(request, user)   # keep the seller logged in
            messages.success(request, "Password updated.")
            return redirect("seller:home")
    else:
        form = PasswordChangeForm(request.user)

    context = _ctx(request, "home")
    context["form"] = form
    return render(request, "seller/password.html", context)

@seller_required
@seller_required
def SellerProductAdd(request):
    if request.method == "POST":
        form = ProductForm(request.POST, request.FILES)
        if form.is_valid():
            product = form.save(commit=False)
            product.seller = request.user.seller_profile
            product.save()
            messages.success(request, "Product added.")
            return redirect("seller:products")
        else:
            print("=== FORM ERRORS ===")
            print(dict(form.errors))
            print("=== FILES ===", request.FILES)
    else:
        form = ProductForm()

    context = _ctx(request, "products")
    context.update({"form": form, "is_edit": False})
    return render(request, "seller/product_form.html", context)

@seller_required
def SellerProductEdit(request, pk):
    product = get_object_or_404(
        Product.all_objects, pk=pk, seller=request.user.seller_profile,
    )
    if product.sold_at:
        messages.error(request, "Sold products can't be edited.")
        return redirect("seller:products")

    if request.method == "POST":
        form = ProductForm(request.POST, request.FILES, instance=product)
        if form.is_valid():
            form.save()
            messages.success(request, "Product updated.")
            return redirect("seller:products")
    else:
        form = ProductForm(instance=product)

    context = _ctx(request, "products")
    context.update({"form": form, "is_edit": True, "product": product})
    return render(request, "seller/product_form.html", context)


@seller_required
@require_POST
def SellerProductDelete(request, pk):
    product = get_object_or_404(
        Product.all_objects, pk=pk, seller=request.user.seller_profile,
    )
    if product.sold_at:
        messages.error(request, "Sold products cannot be removed.")
        return redirect("seller:products")
    product.delete()       # soft delete
    messages.success(request, f"Removed {product.name}.")
    return redirect("seller:products")


@seller_required
@require_POST
def SellerProductRestore(request, pk):
    product = get_object_or_404(
        Product.all_objects, pk=pk, seller=request.user.seller_profile,
    )
    if product.sold_at:
        messages.error(request, "Sold products cannot be restored.")
        return redirect("seller:products")
    product.restore()
    messages.success(request, f"Restored {product.name} to the shop.")
    return redirect("seller:products")


# ---------------------------------------------------------------------
# Password reset (link emailed by SMTP, the link works via PasswordResetConfirmView)
# ---------------------------------------------------------------------
class SellerPasswordResetForm(PasswordResetForm):
    """
    Same as Django's PasswordResetForm, but includes users whose password
    is unusable (created without a password). Sellers are often approved
    with a random/temporary password that is never actually set, so
    has_usable_password() can be False.
    """
    def get_users(self, email):
        User = get_user_model()
        return User.objects.filter(email__iexact=email, is_active=True)


class SellerPasswordResetView(auth_views.PasswordResetView):
    template_name = "seller/password_reset_form.html"
    email_template_name = "seller/password_reset_email.html"
    subject_template_name = "seller/password_reset_subject.txt"
    success_url = reverse_lazy("seller:password_reset_done")
    form_class = SellerPasswordResetForm           # ← key line

    @property
    def extra_email_context(self):
        return {"store_name": get_store_settings().store_name}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["store_name"] = get_store_settings().store_name
        return context