from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.utils import timezone

from django.urls import reverse
from django.utils.crypto import get_random_string
from django.utils.text import slugify

phone_validator = RegexValidator(
    regex=r'^\+?[0-9\s\-]{9,15}$',
    message="Enter a valid phone number, e.g. +254 700 000 000.",
)


# =====================================================================
# User
# =====================================================================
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
class ProductQuerySet(models.QuerySet):
    def alive(self):
        return self.filter(deleted_at__isnull=True)

    def deleted(self):
        return self.filter(deleted_at__isnull=False)

    def delete(self):
        # Bulk soft delete, e.g. the admin's "Delete selected products"
        count = self.update(deleted_at=timezone.now(), updated_at=timezone.now())
        return count, {self.model._meta.label: count}

    def restore(self):
        return self.update(deleted_at=None, updated_at=timezone.now())


class ProductManager(models.Manager):
    def get_queryset(self):
        # The default manager hides soft-deleted products
        return ProductQuerySet(self.model, using=self._db).alive()


class Product(models.Model):
    name = models.CharField(max_length=150)
    brand = models.CharField(max_length=80)
    category = models.CharField(max_length=80)
    sizes = models.CharField(max_length=100, help_text="Comma separated, e.g. 40,41,42")
    price = models.DecimalField(max_digits=10, decimal_places=2,
                                validators=[MinValueValidator(0)])
    image = models.ImageField(upload_to='products/')
    description = models.TextField(blank=True)

    rating = models.DecimalField(max_digits=2, decimal_places=1, default=0,
                                 validators=[MinValueValidator(0), MaxValueValidator(5)])
    reviews_count = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)

    objects = ProductManager()                      # live products only
    all_objects = ProductQuerySet.as_manager()      # everything, including deleted

    class Meta:
        ordering = ['-created_at']                  # newest first everywhere

    @property
    def size_list(self):
        return [s.strip() for s in self.sizes.split(',') if s.strip()]

    @property
    def is_deleted(self):
        return self.deleted_at is not None

    def save(self, *args, **kwargs):
        # A brand-new product is never "deleted", whatever a form submitted
        if self._state.adding:
            self.deleted_at = None
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        # Soft delete: keep the row, just stamp it
        self.deleted_at = timezone.now()
        self.save(update_fields=['deleted_at', 'updated_at'])

    def restore(self):
        self.deleted_at = None
        self.save(update_fields=['deleted_at', 'updated_at'])

    def hard_delete(self):
        super().delete()

    def __str__(self):
        return self.name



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
            # Scrolls to the products section; becomes a real brand filter once products have a brand
            return f"{reverse('home')}?brand={self.slug}#products"


class Category(models.Model):
    name = models.CharField(max_length=80, unique=True)
    slug = models.SlugField(max_length=90, unique=True, blank=True)
    image = models.ImageField(upload_to='categories/', blank=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0, help_text="Lower numbers appear first.")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)

    objects = ProductManager()                      # live categories only
    all_objects = ProductQuerySet.as_manager()      # everything, including deleted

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

    def __str__(self):
        return self.name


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
            super().save(*args, **kwargs)

        @property
        def is_paid(self):
            return self.paid_at is not None

        @property
        def payment_state(self):
            """'paid', 'failed', 'waiting' (prompt sent, no answer yet) or 'unpaid' (no prompt sent)."""
            if self.is_paid:
                return 'paid'
            if self.payment_result_code not in (None, 0):
                return 'failed'
            return 'waiting' if self.mpesa_checkout_request_id else 'unpaid'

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