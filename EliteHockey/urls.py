"""URL configuration for EliteHockey project."""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.http import HttpResponse
from django.urls import include, path
from django.views.generic import RedirectView


from App import views

urlpatterns = [
    # One sign-in and one sign-up page. These must come before the allauth include,
    # whose own forms would create accounts without a first and last name.
    path("health/", lambda request: HttpResponse("ok")),
    path('accounts/login/', RedirectView.as_view(pattern_name='signin', query_string=True)),
    path('accounts/signup/', RedirectView.as_view(pattern_name='signup', query_string=True)),
    path('accounts/', include('allauth.urls')),          # Google sign-in, password reset
    path('signup/', views.SignUp, name='signup'),
    path('signin/', views.Signin, name='signin'),
    path('signout/', views.Signout, name='signout'),
    path('admin/', admin.site.urls),

    path('dashboard/', include('dashboard.urls')),
    path('', views.Home, name='home'),
    path('navigation/', views.NavigationBar, name='navbar'),
    path('brands/', views.Brands, name='brands'),
    path('categories/', views.Categories, name='categories'),
    path('new_arrivals/', views.New_Arrivals, name='new_arrivals'),
    path('products/', views.Products, name='products'),
    path('badges/', views.Badges, name='badges'),
    path('footer/', views.Footer, name='Footer'),
    path('about/', views.About, name='about'),
    path('customer_care/', views.CustomerCare, name='customer_care'),
    path('search/', views.search, name='search'),
    path('search/suggest/', views.search_suggest, name='search_suggest'),
    path('api/availability/', views.ProductAvailability, name='product_availability'),

    path('checkout/', views.Checkout, name='checkout'),
    path('order/<str:reference>/', views.OrderConfirmation, name='order_confirmation'),
    path('order/<str:reference>/receipt/', views.OrderReceipt, name='order_receipt'),
    path('order/<str:reference>/pay/', views.OrderPay, name='order_pay'),
    path('order/<str:reference>/payment-status/', views.OrderPaymentStatus,
         name='order_payment_status'),
    # MPESA_CALLBACK_URL must be this full address, including the secret and final slash
    path('payments/callback/<str:secret>/', views.MpesaCallback, name='mpesa_callback'),

    path('orders/', views.MyOrders, name='my_orders'),
    path('wishlist/', views.MyWishlist, name='my_wishlist'),
    path('addresses/', views.MyAddresses, name='my_addresses'),
    path('payments/', views.MyPayments, name='my_payments'),
    path("seller/",    include("App.seller_urls")),
    path("sale/", views.SaleProducts, name="sale_products"),

]

# Development only: static() adds nothing when DEBUG is False
urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)