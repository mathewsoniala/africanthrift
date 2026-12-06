from django.contrib import admin, messages
from django.utils.html import format_html
from .models import *
from django.contrib.auth.admin import UserAdmin as DjangoUserAdmin
from django.core.exceptions import ValidationError




@admin.register(User)
class UserAdmin(DjangoUserAdmin):
    list_display = ('username', 'email', 'first_name', 'last_name', 'role',
                    'is_seller_verified', 'is_active')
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

    actions = ['make_sellers', 'make_customers']

    # ---------- Only a superuser can change roles ----------
    def get_readonly_fields(self, request, obj=None):
        readonly = list(super().get_readonly_fields(request, obj))
        if not request.user.is_superuser:
            # Other staff can look at the role, but not change it
            readonly += ['role', 'is_seller_verified']
        return readonly

    @admin.action(description="Make selected users sellers")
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

    @admin.action(description="Make selected users customers")
    def make_customers(self, request, queryset):
        if not request.user.is_superuser:
            self.message_user(request, "Only an admin can change roles.", messages.ERROR)
            return

        done = 0
        for user in queryset.exclude(role=User.Role.ADMIN):
            user.make_customer()
            done += 1
        self.message_user(request, f"{done} user(s) are now customers.", messages.SUCCESS)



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