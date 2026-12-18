from django.urls import path
from django.contrib.auth import views as auth_views
from django.urls import reverse_lazy

from . import views as v

app_name = 'dashboard'

urlpatterns = [

    # Home & auth
    path('', v.Dashboard, name='home'),
    path('login/', v.AdminLoginView.as_view(), name='login'),
    path('logout/', v.admin_logout, name='logout'),

    # Password reset (public)
    path("password-reset/",
         v.AdminPasswordResetView.as_view(),
         name="password_reset"),
    path("password-reset/done/",
         auth_views.PasswordResetDoneView.as_view(
             template_name="dashboard/password_reset_done.html",
         ),
         name="password_reset_done"),
    path("reset/<uidb64>/<token>/",
         auth_views.PasswordResetConfirmView.as_view(
             template_name="dashboard/password_reset_confirm.html",
             success_url=reverse_lazy("dashboard:password_reset_complete"),
         ),
         name="password_reset_confirm"),
    path("reset/done/",
         auth_views.PasswordResetCompleteView.as_view(
             template_name="dashboard/password_reset_complete.html",
         ),
         name="password_reset_complete"),

    # Inventory
    path('inventory/',                  v.Inventory,        name='inventory'),
    path('inventory/add/',              v.ProductAdd,       name='product_add'),
    path('inventory/<int:pk>/edit/',    v.ProductEdit,      name='product_edit'),
    path('inventory/<int:pk>/detail/',  v.ProductDetail,    name='product_detail'),
    path('inventory/<int:pk>/discount/', v.ProductDiscount, name='product_discount'),
    path('inventory/<int:pk>/delete/',  v.ProductDelete,    name='product_delete'),

    # On sale (offers)
    path('on-sale/',                    v.on_sale,         name='on_sale'),
    path('on-sale/<int:pk>/toggle/',    v.on_sale_toggle,  name='on_sale_toggle'),
    path('on-sale/<int:pk>/delete/',    v.on_sale_delete,  name='on_sale_delete'),

    # Orders
    path('orders/',                     v.Orders,          name='orders'),
    path('orders/<int:pk>/',            v.OrderDetail,     name='order_detail'),
    path('orders/<int:pk>/status/',     v.OrderSetStatus,  name='order_set_status'),

    # Purchase
    path('purchase/',                   v.Purchase,       name='purchase'),

    # Reports
    path('reports/',                    v.Reports,        name='reports'),

    # Support
    path('support/',                    v.Support,        name='support'),

    # Settings
    path('settings/',                   v.Settings,              name='settings'),
    path('settings/release-holds/',     v.SettingsReleaseHolds,  name='settings_release_holds'),

    # Password change
    path('password/change/',
         auth_views.PasswordChangeView.as_view(
             template_name='dashboard/password_change.html',
             success_url='/dashboard/password/change/done/',
         ),
         name='password_change'),
    path('password/change/done/',
         auth_views.PasswordChangeDoneView.as_view(
             template_name='dashboard/password_change_done.html',
         ),
         name='password_change_done'),

    # Payouts
    path('payouts/',                    v.Payouts,         name='payouts'),
    path('payouts/<int:pk>/paid/',      v.PayoutMarkPaid,  name='payout_mark_paid'),

    # Sellers
    path('sellers/',                     v.Sellers,          name='sellers'),
    path('sellers/<int:pk>/',            v.SellerDetail,     name='seller_detail'),
    path('sellers/<int:pk>/approve/',    v.SellerApprove,    name='seller_approve'),
    path('sellers/<int:pk>/deactivate/', v.SellerDeactivate, name='seller_deactivate'),
    path('sellers/<int:pk>/activate/',   v.SellerActivate,   name='seller_activate'),

    # Brands
    path('brands/',                  v.Brands,       name='brands'),
    path('brands/add/',              v.BrandAdd,     name='brand_add'),
    path('brands/<int:pk>/edit/',    v.BrandEdit,    name='brand_edit'),
    path('brands/<int:pk>/delete/',  v.BrandDelete,  name='brand_delete'),

    # Categories
    path('categories/',                  v.Categories,    name='categories'),
    path('categories/add/',              v.CategoryAdd,   name='category_add'),
    path('categories/<int:pk>/edit/',    v.CategoryEdit,  name='category_edit'),
    path('categories/<int:pk>/delete/',  v.CategoryDelete, name='category_delete'),
]