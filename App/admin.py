from django import forms
from django.contrib import admin, messages
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.core.exceptions import ValidationError
from django.utils.html import format_html

from .models import (
    Brand, Category, Order, OrderItem, PaymentAttempt, Product, SellerApplication, User,
)


# =====================================================================
# Users
# =====================================================================
@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    list_display = ('username', 'email', 'first_name', 'last_name', 'role',
                    'is_seller_verified', 'is_active', 'deleted_at')
    list_filter = ('role', 'is_seller_verified', 'is_active')
    search_fields = ('username', 'email', 'first_name', 'last_name', 'business_name')
    ordering = ('-created_at',)

    fieldsets = DjangoUserAdmin.fieldsets + (
        ('Role', {'fields': ('role',)}),
        ('Contact', {'fields': ('phone', 'address', 'city', 'county', 'postal_code', 'country')}),
        ('Profile', {'fields': ('date_of_birth', 'gender', 'avatar')}),
        ('Seller', {'fields': ('business_name', 'business_description', 'is_seller_verified')}),
        ('Verification', {'fields': ('email_verified', 'phone_verified', 'marketing_opt_in')}),
        ('Removed accounts', {'fields': ('deleted_at',)}),
    )
    # Email is unique and required, so the "add user" page has to ask for it
    add_fieldsets = DjangoUserAdmin.add_fieldsets + (
        ('Details', {'fields': ('email', 'first_name', 'last_name')}),
    )

    actions = ['make_sellers', 'make_customers', 'restore_users']

    # ---------- Only a superuser can change roles and permissions ----------
    def get_readonly_fields(self, request, obj=None):
        readonly = list(super().get_readonly_fields(request, obj)) + ['deleted_at']
        if not request.user.is_superuser:
            readonly += ['role', 'is_seller_verified', 'is_staff', 'is_superuser',
                         'groups', 'user_permissions']
        return readonly

    # Other staff must not edit or remove a superuser (or reset their password)
    def has_change_permission(self, request, obj=None):
        if obj is not None and obj.is_superuser and not request.user.is_superuser:
            return False
        return super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        if obj is not None and obj.is_superuser and not request.user.is_superuser:
            return False
        return super().has_delete_permission(request, obj)

    def delete_queryset(self, request, queryset):
        if not request.user.is_superuser:
            queryset = queryset.exclude(is_superuser=True)
        queryset.delete()                       # soft delete

    @admin.action(description="Make selected users sellers", permissions=['change'])
    def make_sellers(self, request, queryset):
        if not request.user.is_superuser:
            self.message_user(request, "Only an admin can change roles.", messages.ERROR)
            return

        done = 0
        for user in queryset.exclude(role=User.Role.ADMIN):
            try:
                user.make_seller()
                done += 1
            except ValidationError:
                self.message_user(
                    request,
                    f"{user.username} has no business name yet, so they were skipped.",
                    messages.WARNING)
        if done:
            self.message_user(request, f"{done} user(s) are now sellers.", messages.SUCCESS)

    @admin.action(description="Make selected users customers", permissions=['change'])
    def make_customers(self, request, queryset):
        if not request.user.is_superuser:
            self.message_user(request, "Only an admin can change roles.", messages.ERROR)
            return

        done = 0
        for user in queryset.exclude(role=User.Role.ADMIN):
            user.make_customer()
            done += 1
        self.message_user(request, f"{done} user(s) are now customers.", messages.SUCCESS)

    @admin.action(description="Restore selected users", permissions=['change'])
    def restore_users(self, request, queryset):
        if not request.user.is_superuser:
            self.message_user(request, "Only an admin can restore accounts.", messages.ERROR)
            return
        removed = queryset.filter(deleted_at__isnull=False)
        count = 0
        for user in removed:
            user.restore()
            count += 1
        self.message_user(request, f"{count} user(s) restored.")


# =====================================================================
# Products
# =====================================================================
@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ('name', 'brand', 'price', 'created_at', 'sold_at',
                    'reserved_until', 'deleted_at')
    list_filter = ('brand', 'category')
    search_fields = ('name', 'brand')
    readonly_fields = ('deleted_at', 'sold_at')     # use delete and restore instead
    actions = ['restore_products']

    def get_queryset(self, request):
        return Product.all_objects.all()   # include soft-deleted products

    @admin.action(description="Restore selected products", permissions=['change'])
    def restore_products(self, request, queryset):
        # A pair that belongs to a paid order (not cancelled) stays off sale
        sold_ids = set(OrderItem.objects
                       .filter(order__paid_at__isnull=False, product__in=queryset)
                       .exclude(order__status=Order.Status.CANCELLED)
                       .values_list('product_id', flat=True))
        count = queryset.exclude(pk__in=sold_ids).restore()
        self.message_user(request, f"{count} product(s) restored.")
        if sold_ids:
            self.message_user(
                request,
                f"{len(sold_ids)} product(s) are on paid orders and were not restored. "
                "Cancel the order (and refund) first.",
                messages.WARNING)


# =====================================================================
# Brands and categories
# =====================================================================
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

    @admin.action(description="Restore selected categories", permissions=['change'])
    def restore_categories(self, request, queryset):
        count = queryset.restore()
        self.message_user(request, f"{count} categories restored.")


# =====================================================================
# Orders
# =====================================================================
S = Order.Status

# Which status can follow which. Anything else is refused.
ALLOWED_STATUS_CHANGES = {
    S.PENDING: {S.PAID, S.CANCELLED},
    S.PAID: {S.PROCESSING, S.SHIPPED, S.DELIVERED, S.CANCELLED},
    S.PROCESSING: {S.SHIPPED, S.DELIVERED, S.CANCELLED},
    S.SHIPPED: {S.DELIVERED},
    S.DELIVERED: set(),
    S.CANCELLED: set(),
}


class OrderAdminForm(forms.ModelForm):
    def clean(self):
        data = super().clean()
        order = self.instance                  # still holds the values in the database
        old, new = order.status, data.get('status', order.status)
        receipt = (data.get('mpesa_receipt') or '').strip().upper()

        if new != old and new not in ALLOWED_STATUS_CHANGES.get(old, set()):
            raise ValidationError(
                f"An order cannot go from {S(old).label} to {S(new).label}. "
                "Reload the page to see its latest status.")

        if 'mpesa_receipt' in self.fields:     # only shown to superusers on unpaid orders
            data['mpesa_receipt'] = receipt
            if new == S.PAID and not receipt:
                self.add_error('mpesa_receipt',
                               "Enter the receipt code from your M-Pesa statement.")
            if receipt != order.mpesa_receipt and new != S.PAID:
                self.add_error('mpesa_receipt', "Only add a receipt when marking the order Paid.")
        elif new == S.PAID and not order.is_paid:
            raise ValidationError("Only an admin can mark an order Paid by hand.")
        return data


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0
    can_delete = False
    readonly_fields = ('product', 'product_name', 'unit_price', 'size', 'quantity')

    def has_add_permission(self, request, obj=None):
        return False


class PaymentAttemptInline(admin.TabularInline):
    model = PaymentAttempt
    extra = 0
    can_delete = False
    readonly_fields = ('checkout_request_id', 'created_at')

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    form = OrderAdminForm
    list_display = ('reference', 'full_name', 'phone', 'total', 'status', 'mpesa_receipt', 'created_at')
    list_filter = ('status',)
    search_fields = ('reference', 'full_name', 'email', 'phone', 'mpesa_receipt')
    readonly_fields = (
        'reference', 'user', 'subtotal', 'delivery_fee', 'total',
        'mpesa_checkout_request_id', 'mpesa_merchant_request_id', 'mpesa_receipt',
        'payment_result_code', 'payment_result_desc', 'paid_amount', 'paid_at',
        'created_at', 'updated_at',
    )
    inlines = [OrderItemInline, PaymentAttemptInline]

    def get_readonly_fields(self, request, obj=None):
        readonly = list(self.readonly_fields)
        # For a payment whose callback never arrived
        if obj and not obj.is_paid and obj.status == S.PENDING and request.user.is_superuser:
            readonly.remove('mpesa_receipt')
        return readonly

    def get_object(self, request, object_id, from_field=None):
        obj = super().get_object(request, object_id, from_field)
        if obj and request.method == 'POST':
            # Lock the row so a callback cannot change it while we save
            obj = Order.objects.select_for_update().get(pk=obj.pk)
        return obj

    # Orders are financial records: created by checkout, cancelled rather than deleted
    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def save_model(self, request, obj, form, change):
        old = form.initial.get('status')
        newly_paid = obj.status == S.PAID and old != S.PAID
        newly_cancelled = obj.status == S.CANCELLED and old != S.CANCELLED

        if newly_paid:
            obj.paid_amount = obj.total
            obj.payment_result_code = 0
            obj.payment_result_desc = f"Marked paid by {request.user.get_username()}"[:255]

        super().save_model(request, obj, form, change)

        if newly_paid and obj.mark_items_sold():
            self.message_user(
                request, "An item on this order was already sold. Refund the customer.",
                messages.ERROR)
        if newly_cancelled:
            Product.all_objects.release(obj)
            if obj.is_paid:
                self.message_user(
                    request,
                    "This order was paid. Refund the customer, then restore the products.",
                    messages.WARNING)


# =====================================================================
# Records kept for reference
# =====================================================================
@admin.register(PaymentAttempt)
class PaymentAttemptAdmin(admin.ModelAdmin):
    list_display = ('checkout_request_id', 'order', 'created_at')
    search_fields = ('checkout_request_id', 'order__reference')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SellerApplication)
class SellerApplicationAdmin(admin.ModelAdmin):
    list_display = ('business', 'name', 'email', 'created_at')
    search_fields = ('business', 'name', 'email')
    readonly_fields = ('name', 'email', 'business', 'created_at')

    def has_add_permission(self, request):
        return False