from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import User, Product


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = ('username', 'first_name', 'last_name', 'email', 'role',
                    'is_seller_verified', 'is_active', 'created_at')
    list_filter = ('role', 'is_active', 'is_seller_verified', 'email_verified')
    search_fields = ('username', 'first_name', 'last_name', 'email', 'phone', 'business_name')

    fieldsets = UserAdmin.fieldsets + (
        ('Profile', {'fields': ('role', 'date_of_birth', 'gender', 'avatar')}),
        ('Contact', {'fields': ('phone', 'address', 'city', 'county', 'postal_code', 'country')}),
        ('Verification', {'fields': ('email_verified', 'phone_verified', 'marketing_opt_in')}),
        ('Seller', {'fields': ('business_name', 'business_description', 'is_seller_verified')}),
        ('Lifecycle', {'fields': ('deleted_at',)}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        (None, {'fields': ('first_name', 'last_name', 'email', 'role')}),
    )


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ('name', 'brand', 'price', 'created_at', 'deleted_at')
    list_filter = ('brand', 'category')
    search_fields = ('name', 'brand')
    actions = ['restore_products']

    def get_queryset(self, request):
        return Product.all_objects.all()   # include soft-deleted products

    @admin.action(description="Restore selected products")
    def restore_products(self, request, queryset):
        count = queryset.update(deleted_at=None)
        self.message_user(request, f"{count} product(s) restored.")