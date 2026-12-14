from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import AbstractUser, UserManager
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.utils.text import slugify
from django.core.cache import cache

phone_validator = RegexValidator(
    regex=r'^\+?[0-9\s\-]{9,15}$',
    message="Enter a valid phone number, e.g. +254 700 000 000.",
)

# How long a pair stays locked for the customer who has been sent an M-Pesa prompt.
# The STK prompt on the phone expires in about a minute or two, so 5 minutes is safe.
# If the customer never pays, the lock simply runs out and the pair goes back on sale.
PAYMENT_HOLD_MINUTES = 5


# =====================================================================
# Soft delete helpers (shared by Product and Category)
# =====================================================================
class SoftDeleteQuerySet(models.QuerySet):
    def alive(self):
        return self.filter(deleted_at__isnull=True)

    def deleted(self):
        return self.filter(deleted_at__isnull=False)

    def delete(self):
        # Bulk soft delete, e.g. the admin's "Delete selected ..."
        now = timezone.now()
        count = self.update(deleted_at=now, updated_at=now)
        return count, {self.model._meta.label: count}

    def restore(self):
        return self.update(deleted_at=None, updated_at=timezone.now())


class SoftDeleteManager(models.Manager):
    queryset_class = SoftDeleteQuerySet

    def get_queryset(self):
        # The default manager hides soft-deleted rows
        return self.queryset_class(self.model, using=self._db).alive()


# =====================================================================
# User
# =====================================================================
class UserQuerySet(models.QuerySet):
    def delete(self):
        # Without this, "Delete selected users" in the admin removes the rows for good
        now = timezone.now()
        count = self.update(deleted_at=now, is_active=False, updated_at=now)
        return count, {self.model._meta.label: count}


class SoftDeleteUserManager(UserManager.from_queryset(UserQuerySet)):
    pass      # a named class, so migrations can import it


class User(AbstractUser):
    class Role(models.TextChoices):
        CUSTOMER = 'customer', 'Customer'
        SELLER = 'seller', 'Seller'
        ADMIN = 'admin', 'Admin'

    class Gender(models.TextChoices):
        MALE = 'male', 'Male'
        FEMALE = 'female', 'Female'
        OTHER = 'other', 'Other'
        UNSPECIFIED = '', 'Prefer not to say'

    # ---------- Identity ----------
    first_name = models.CharField(max_length=150)          # required in forms
    last_name = models.CharField(max_length=150)           # required in forms
    email = models.EmailField(unique=True)
    role = models.CharField(max_length=10, choices=Role.choices,
                            default=Role.CUSTOMER, db_index=True)
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=10, choices=Gender.choices, blank=True)
    avatar = models.ImageField(upload_to='avatars/', blank=True)

    # ---------- Contact ----------
    phone = models.CharField(max_length=20, blank=True, validators=[phone_validator])
    address = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    county = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    country = models.CharField(max_length=100, default='Kenya')

    # ---------- Verification and preferences ----------
    email_verified = models.BooleanField(default=False)
    phone_verified = models.BooleanField(default=False)
    marketing_opt_in = models.BooleanField(default=False)

    # ---------- Seller only ----------
    business_name = models.CharField(max_length=150, blank=True)
    business_description = models.TextField(blank=True)
    is_seller_verified = models.BooleanField(
        default=False, help_text="Set by an admin after reviewing the seller.")

    # ---------- Timestamps ----------
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)

    objects = SoftDeleteUserManager()
    REQUIRED_FIELDS = ['email', 'first_name', 'last_name']   # asked by createsuperuser

    # ---------- Role helpers ----------
    @property
    def is_customer(self):
        return self.role == self.Role.CUSTOMER

    @property
    def is_seller(self):
        return self.role == self.Role.SELLER

    @property
    def is_admin_role(self):
        return self.role == self.Role.ADMIN

    @property
    def initials(self):
        return f"{self.first_name[:1]}{self.last_name[:1]}".upper() or self.username[:1].upper()

    @property
    def is_deleted(self):
        return self.deleted_at is not None

    # ---------- Validation ----------
    def clean(self):
        super().clean()
        if self.role == self.Role.SELLER and not self.business_name:
            raise ValidationError({'business_name': 'Sellers must provide a business name.'})

    def save(self, *args, **kwargs):
        # A brand-new account is never "deleted", whatever a form submitted
        if self._state.adding:
            self.deleted_at = None
        if self.is_superuser:
            self.role = self.Role.ADMIN
        if self.role == self.Role.ADMIN:
            self.is_staff = True
        super().save(*args, **kwargs)

    # ---------- Soft delete ----------
    def delete(self, *args, **kwargs):
        self.deleted_at = timezone.now()
        self.is_active = False                  # blocks login
        self.save(update_fields=['deleted_at', 'is_active', 'updated_at'])

    def restore(self):
        self.deleted_at = None
        self.is_active = True
        self.save(update_fields=['deleted_at', 'is_active', 'updated_at'])

    def __str__(self):
        return f"{self.get_full_name() or self.username} ({self.get_role_display()})"


# =====================================================================
# Product
# =====================================================================
class ProductQuerySet(SoftDeleteQuerySet):
    # ---------- Selling ----------
    def mark_sold(self):
        """Take products off sale because they were sold. Only touches products that are
        still on sale and returns how many were changed, so a pair that was already
        sold (or removed) is never counted twice. Also clears any payment hold."""
        now = timezone.now()
        return self.filter(deleted_at__isnull=True).update(
            deleted_at=now, sold_at=now, updated_at=now,
            reserved_order=None, reserved_until=None)

    def restore(self):
        # Putting a pair back on sale also clears its "sold" stamp and any hold
        return self.update(deleted_at=None, sold_at=None,
                           reserved_order=None, reserved_until=None,
                           updated_at=timezone.now())

    # ---------- Payment hold (stops two orders being paid for the same pair) ----------
    def on_hold(self):
        """Products that someone is being asked to pay for right now."""
        return self.filter(reserved_until__gt=timezone.now())

    def reserve(self, order, minutes=PAYMENT_HOLD_MINUTES):
        """Lock these products for `order`. Returns how many were locked.

        A product can be locked only if it is free, its old hold has run out, or
        this same order already holds it. Another order of the same customer cannot
        take it over, because its M-Pesa prompt may still be open.
        This is one UPDATE statement, so the database decides the winner when two
        customers try at the same moment."""
        now = timezone.now()
        return (self.filter(deleted_at__isnull=True)
                .filter(Q(reserved_until__isnull=True)
                        | Q(reserved_until__lte=now)
                        | Q(reserved_order=order))
                .update(reserved_order=order,
                        reserved_until=now + timedelta(minutes=minutes)))

    def release(self, order):
        """Give back the products that `order` was holding (payment failed or cancelled)."""
        return self.filter(reserved_order=order).update(
            reserved_order=None, reserved_until=None)

    # on ProductQuerySet
    def release_all(self):
        now = timezone.now()
        return self.filter(
            Q(reserved_until__isnull=False) & Q(reserved_until__lt=now) |
            Q(reserved_until__isnull=False)  # also catch orphaned holds
        ).update(reserved_order=None, reserved_until=None)


class ProductManager(SoftDeleteManager):
    queryset_class = ProductQuerySet


class Product(models.Model):
    # Changed only by selling, holding, delete() and restore()
    STOCK_FIELDS = {'deleted_at', 'sold_at', 'reserved_order', 'reserved_until'}

    name = models.CharField(max_length=150)
    brand = models.CharField(max_length=80)
    category = models.CharField(max_length=80)
    sizes = models.CharField(max_length=100, help_text="Comma separated, e.g. 40,41,42")
    price = models.DecimalField(max_digits=10, decimal_places=2,
                                validators=[MinValueValidator(1)])   # M-Pesa minimum
    image = models.ImageField(upload_to='products/')
    description = models.TextField(blank=True)

    rating = models.DecimalField(max_digits=2, decimal_places=1, default=0,
                                 validators=[MinValueValidator(0), MaxValueValidator(5)])
    reviews_count = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)
    sold_at = models.DateTimeField(
        null=True, blank=True, db_index=True,
        help_text="Set automatically when the item is paid for. Sold items are also hidden (deleted_at).")

    # ---------- Payment hold (set automatically, never edited by hand) ----------
    reserved_order = models.ForeignKey(
        'Order', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='reserved_products', editable=False,
        help_text="The unpaid order that is currently being paid for this item.")
    reserved_until = models.DateTimeField(
        null=True, blank=True, db_index=True, editable=False,
        help_text="While this time is in the future, nobody else can pay for this item.")

    objects = ProductManager()                      # live products only
    all_objects = ProductQuerySet.as_manager()      # everything, including deleted and sold

    class Meta:
        ordering = ['-created_at']                  # newest first everywhere

    @property
    def size_list(self):
        return [s.strip() for s in self.sizes.split(',') if s.strip()]

    @property
    def is_deleted(self):
        return self.deleted_at is not None

    @property
    def is_sold(self):
        return self.sold_at is not None

    @property
    def is_on_hold(self):
        """True while a customer is being asked to pay for this pair."""
        return bool(self.reserved_until and self.reserved_until > timezone.now())

    def save(self, *args, **kwargs):
        if self._state.adding:
            # A brand-new product is never "deleted", "sold" or "on hold"
            self.deleted_at = None
            self.sold_at = None
            self.reserved_order = None
            self.reserved_until = None
        elif not args and kwargs.get('update_fields') is None:
            # An ordinary edit (e.g. the admin) must not write back old stock values:
            # that could put a pair that was just sold back on sale
            kwargs['update_fields'] = [
                f.name for f in self._meta.concrete_fields
                if not f.primary_key and f.name not in self.STOCK_FIELDS]
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        # Soft delete: keep the row, just stamp it
        self.deleted_at = timezone.now()
        self.save(update_fields=['deleted_at', 'updated_at'])

    def mark_sold(self):
        """Soft-delete this product because it was sold.
        Returns False if it was already sold or removed."""
        return Product.all_objects.filter(pk=self.pk).mark_sold() == 1

    def restore(self):
        self.deleted_at = None
        self.sold_at = None
        self.reserved_order = None
        self.reserved_until = None
        self.save(update_fields=['deleted_at', 'sold_at', 'reserved_order',
                                 'reserved_until', 'updated_at'])

    def hard_delete(self):
        super().delete()

    def __str__(self):
        return self.name

    @property
    def inventory_status(self):
        if self.is_sold:
            return "sold"
        if self.is_deleted:
            return "deleted"
        if self.is_on_hold:
            return "reserved"
        return "on_sale"


# =====================================================================
# Brand
# =====================================================================
class Brand(models.Model):
    name = models.CharField(max_length=60, unique=True)
    slug = models.SlugField(max_length=70, unique=True, blank=True)
    logo = models.ImageField(
        upload_to='brands/', blank=True,
        help_text="Transparent PNG, about 300x112 px. If empty, the brand name is shown as text.",
    )
    display_order = models.PositiveSmallIntegerField(
        default=0, help_text="Lower numbers appear first in the strip.",
    )
    is_active = models.BooleanField(default=True, help_text="Untick to hide it without deleting.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['display_order', 'name']

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        # The home page filters its products by this brand's name (Home view, ?brand=)
        return f"{reverse('home')}?brand={self.slug}#products"


# =====================================================================
# Category
# =====================================================================
class Category(models.Model):
    name = models.CharField(max_length=80, unique=True)
    slug = models.SlugField(max_length=90, unique=True, blank=True)
    image = models.ImageField(upload_to='categories/', blank=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0, help_text="Lower numbers appear first.")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)

    objects = SoftDeleteManager()                       # live categories only
    all_objects = SoftDeleteQuerySet.as_manager()       # everything, including deleted

    class Meta:
        ordering = ['sort_order', 'name']
        verbose_name_plural = 'categories'

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.deleted_at = None                  # new records are never "deleted"
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self.deleted_at = timezone.now()
        self.save(update_fields=['deleted_at', 'updated_at'])

    def restore(self):
        self.deleted_at = None
        self.save(update_fields=['deleted_at', 'updated_at'])

    def get_absolute_url(self):
        # The home page pre-selects this category's chip (Home view, ?category=)
        return f"{reverse('home')}?category={self.slug}#products"

    def __str__(self):
        return self.name


# =====================================================================
# Orders
# =====================================================================
class Order(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'Pending'
        PAID = 'paid', 'Paid'
        PROCESSING = 'processing', 'Processing'
        SHIPPED = 'shipped', 'Shipped'
        DELIVERED = 'delivered', 'Delivered'
        CANCELLED = 'cancelled', 'Cancelled'

    class PaymentMethod(models.TextChoices):
        MPESA = 'mpesa', 'M-Pesa'

    reference = models.CharField(max_length=12, unique=True, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL,
                             null=True, blank=True, related_name='orders')

    full_name = models.CharField(max_length=150)
    email = models.EmailField()
    phone = models.CharField(max_length=20, validators=[phone_validator])
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=100)
    county = models.CharField(max_length=100, blank=True)
    notes = models.TextField(blank=True)

    payment_method = models.CharField(max_length=10, choices=PaymentMethod.choices,
                                      default=PaymentMethod.MPESA)
    status = models.CharField(max_length=12, choices=Status.choices,
                              default=Status.PENDING, db_index=True)

    subtotal = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    delivery_fee = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    total = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    # ---------- M-Pesa payment tracking ----------
    mpesa_checkout_request_id = models.CharField(max_length=100, blank=True, db_index=True)
    mpesa_merchant_request_id = models.CharField(max_length=100, blank=True)
    mpesa_receipt = models.CharField(max_length=30, blank=True)
    payment_result_code = models.IntegerField(null=True, blank=True)  # 0 = success
    payment_result_desc = models.CharField(max_length=255, blank=True)
    paid_amount = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['mpesa_receipt'],
                condition=~models.Q(mpesa_receipt=''),
                name='unique_mpesa_receipt_when_set',
            ),
        ]

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = 'EH-' + get_random_string(8, 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789')
        # Marking an order Paid (in the admin, say) always stamps the time
        if self.status == self.Status.PAID and not self.paid_at:
            self.paid_at = timezone.now()
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = set(kwargs['update_fields']) | {'paid_at'}
        super().save(*args, **kwargs)

    @property
    def is_paid(self):
        return self.paid_at is not None

    @property
    def payment_state(self):
        """'paid', 'failed', 'waiting' (prompt sent, no answer yet) or 'unpaid' (no prompt sent)."""
        if self.is_paid:
            return 'paid'
        # Any answer that did not mark the order paid, including an amount mismatch
        if self.payment_result_code is not None:
            return 'failed'
        return 'waiting' if self.mpesa_checkout_request_id else 'unpaid'

    def __str__(self):
        return self.reference


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='order_items')
    # Copied at purchase time, so later edits to the product never change old orders
    product_name = models.CharField(max_length=150)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    size = models.CharField(max_length=100, blank=True)
    quantity = models.PositiveIntegerField(default=1)

    @property
    def line_total(self):
        return self.unit_price * self.quantity

    def __str__(self):
        return f"{self.quantity} x {self.product_name}"


class PaymentAttempt(models.Model):
    """One STK prompt. Kept so a late callback can still find its order."""
    # PROTECT: an order that was asked for money cannot be deleted by accident
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name='payment_attempts')
    checkout_request_id = models.CharField(max_length=100, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.order.reference} - {self.checkout_request_id}"


# =====================================================================
# Seller applications (from the Company page)
# =====================================================================
class SellerApplication(models.Model):
    name = models.CharField(max_length=150)
    email = models.EmailField()
    business = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.business} ({self.name})"


class StoreSettings(models.Model):
    """Single-row store settings. Use StoreSettings.load()."""
    store_name        = models.CharField(max_length=120, default="EliteHockey")
    store_email       = models.EmailField(blank=True)
    store_phone       = models.CharField(max_length=20, blank=True)
    currency_label    = models.CharField(max_length=8, default="KSh")

    delivery_fee      = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    commission_rate   = models.DecimalField(max_digits=5, decimal_places=4, default="0.10")
    min_payout_amount = models.DecimalField(max_digits=10, decimal_places=2, default=1000)

    updated_at        = models.DateTimeField(auto_now=True)
    updated_by        = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        verbose_name = "Store settings"
        verbose_name_plural = "Store settings"

    def save(self, *args, **kwargs):
        self.pk = 1          # enforce singleton
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return


SETTINGS_CACHE_KEY = "store_settings_v1"
SETTINGS_CACHE_SECONDS = 60

def get_store_settings():
    """Return the singleton StoreSettings, cached for 60s."""
    data = cache.get(SETTINGS_CACHE_KEY)
    if data is None:
        data = StoreSettings.load()
        cache.set(SETTINGS_CACHE_KEY, data, SETTINGS_CACHE_SECONDS)
    return data