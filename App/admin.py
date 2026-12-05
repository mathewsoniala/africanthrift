from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.utils.html import format_html

from .models import *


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
    search_fields = ('name', 'brand')   # if Product.brand is a ForeignKey to Brand, use 'brand__name' here
    actions = ['restore_products']

    def get_queryset(self, request):
        return Product.all_objects.all()   # include soft-deleted products

    @admin.action(description="Restore selected products")
    def restore_products(self, request, queryset):
        count = queryset.update(deleted_at=None)
        self.message_user(request, f"{count} product(s) restored.")


# Separate class: it starts at the left margin, NOT inside ProductAdmin
@admin.register(Brand)
class BrandAdmin(admin.ModelAdmin):
    list_display = ('name', 'logo_preview', 'display_order', 'is_active')
    list_editable = ('display_order', 'is_active')   # change order and visibility from the list
    list_filter = ('is_active',)
    search_fields = ('name',)
    prepopulated_fields = {'slug': ('name',)}

    @admin.display(description='Logo')
    def logo_preview(self, obj):
        if obj.logo:
            return format_html('<img src="{}" height="28" alt="">', obj.logo.url)
        return '-'



@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'is_active', 'sort_order', 'deleted_at')
    list_editable = ('is_active', 'sort_order')
    prepopulated_fields = {'slug': ('name',)}
    search_fields = ('name',)
    readonly_fields = ('deleted_at',)
    actions = ['restore_categories']

    def get_queryset(self, request):
        return Category.all_objects.all()

    @admin.action(description="Restore selected categories")
    def restore_categories(self, request, queryset):
        count = queryset.update(deleted_at=None)
        self.message_user(request, f"{count} categories restored.")


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    can_delete = False
    readonly_fields = ('product', 'product_name', 'unit_price', 'size', 'quantity')


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ('reference', 'full_name', 'phone', 'total', 'status', 'mpesa_receipt', 'created_at')
    list_filter = ('status',)
    list_editable = ('status',)
    search_fields = ('reference', 'full_name', 'email', 'phone', 'mpesa_receipt')
    readonly_fields = (
        'reference', 'user', 'subtotal', 'delivery_fee', 'total',
        'mpesa_checkout_request_id', 'mpesa_merchant_request_id', 'mpesa_receipt',
        'payment_result_code', 'payment_result_desc', 'paid_amount', 'paid_at',
        'created_at', 'updated_at',
    )
    inlines = [OrderItemInline]