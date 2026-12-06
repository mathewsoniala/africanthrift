"""
URL configuration for EliteHockey project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.conf import settings
from django.conf.urls.static import static

from django.contrib import admin
from django.urls import path
from App.views import *
from django.urls import path, include
urlpatterns = [
    path('accounts/', include('allauth.urls')),
    path('signup/', SignUp, name='signup'),
    path('signin/', Signin, name='signin'),
    path('signout/', Signout, name='signout'),
    path('admin/', admin.site.urls),
    path('', Home, name = 'home'),
    path('navigation/', NavigationBar , name = 'navbar'),
    path('brands/', Brands, name = 'brands'),
    path('categories/', Categories, name = 'categories'),
    path('new_arrivals/', New_Arrivals, name = 'new_arrivals'),
    path('products/', Products, name='products'),
    path('badges/', Badges, name = 'badges'),
    path('footer/', Footer, name = 'Footer'),
    path('about/', About, name='about'),
    path('customer_care/', CustomerCare, name='customer_care'),
    path('search/', search, name='search'),
    path('search/suggest/', search_suggest, name='search_suggest'),
    path('checkout/', Checkout, name='checkout'),
    path('order/<str:reference>/', OrderConfirmation, name='order_confirmation'),
    path('order/<str:reference>/receipt/', OrderReceipt, name='order_receipt'),
    path('order/<str:reference>/pay/', OrderPay, name='order_pay'),
    path('order/<str:reference>/payment-status/', OrderPaymentStatus, name='order_payment_status'),
    path('payments/callback/<str:secret>/', MpesaCallback, name='mpesa_callback'),
    path('api/availability/', ProductAvailability, name='product_availability'),
    path('orders/',    MyOrders,    name='my_orders'),
    path('wishlist/',  MyWishlist,  name='my_wishlist'),
    path('addresses/', MyAddresses, name='my_addresses'),
    path('payments/',  MyPayments,  name='my_payments'),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)