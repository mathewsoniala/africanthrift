from django.urls import path

from . import views as v

app_name = 'dashboard'

urlpatterns = [
    path('', v.Dashboard, name='home'),
    path('login/', v.AdminLoginView.as_view(), name='login'),
    path('logout/', v.admin_logout, name='logout'),

    # Built one by one. Swap each Section entry for its own view when it's ready.
    path('inventory/', v.Section, {'key': 'inventory', 'title': 'Inventory'}, name='inventory'),
    path('orders/',    v.Section, {'key': 'orders',    'title': 'Orders'},    name='orders'),
    path('purchase/',  v.Section, {'key': 'purchase',  'title': 'Purchase'},  name='purchase'),
    path('reports/',   v.Section, {'key': 'reports',   'title': 'Reporting'}, name='reports'),
    path('support/',   v.Section, {'key': 'support',   'title': 'Support'},   name='support'),
    path('settings/',  v.Section, {'key': 'settings',  'title': 'Settings'},  name='settings'),
]
