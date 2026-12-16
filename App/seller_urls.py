from django.contrib.auth import views as auth_views
from django.urls import path, reverse_lazy

from . import seller_views as sv

app_name = "seller"

urlpatterns = [
    path("signin/",   sv.SellerSignin,  name="signin"),
    path("signout/",  sv.SellerSignout, name="signout"),

    # Password reset (public)
    path("password-reset/",
         sv.SellerPasswordResetView.as_view(),
         name="password_reset"),
    path("password-reset/done/",
         auth_views.PasswordResetDoneView.as_view(
             template_name="seller/password_reset_done.html",
         ),
         name="password_reset_done"),
    path("reset/<uidb64>/<token>/",
         auth_views.PasswordResetConfirmView.as_view(
             template_name="seller/password_reset_confirm.html",
             success_url=reverse_lazy("seller:password_reset_complete"),
         ),
         name="password_reset_confirm"),
    path("reset/done/",
         auth_views.PasswordResetCompleteView.as_view(
             template_name="seller/password_reset_complete.html",
         ),
         name="password_reset_complete"),

    # Authenticated pages
    path("",                          sv.SellerHome,          name="home"),
    path("products/",                 sv.SellerProducts,      name="products"),
    path("products/add/",             sv.SellerProductAdd,    name="product_add"),
    path("products/<int:pk>/edit/",   sv.SellerProductEdit,   name="product_edit"),
    path("products/<int:pk>/delete/", sv.SellerProductDelete, name="product_delete"),
    path("products/<int:pk>/restore/", sv.SellerProductRestore, name="product_restore"),
    path("orders/",                   sv.SellerOrders,        name="orders"),
    path("earnings/",                 sv.SellerEarnings,      name="earnings"),
    path("earnings/request/",         sv.SellerRequestPayout, name="request_payout"),
    path("password/",                 sv.SellerPassword,      name="password"),
]