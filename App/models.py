from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.contrib.auth.models import AbstractUser, UserManager
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models, transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.utils.text import slugify

phone_validator = RegexValidator(
    regex=r'^\+?[0-9\s\-]{9,15}$',
    message="Enter a valid phone number, e.g. +254 700 000 000.",
)

PAYMENT_HOLD_MINUTES = 5


# =====================================================================
# Soft delete helpers
# =====================================================================
class SoftDeleteQuerySet(models.QuerySet):
    def alive(self):
        return self.filter(deleted_at__isnull=True)

    def deleted(self):
        return self.filter(deleted_at__isnull=False)

    def delete(self):
        now = timezone.now()
        count = self.update(deleted_at=now, updated_at=now)
        return count, {self.model._meta.label: count}

    def restore(self):
        return self.update(deleted_at=None, updated_at=timezone.now())


class SoftDeleteManager(models.Manager):
    queryset_class = SoftDeleteQuerySet

    def get_queryset(self):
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

    # Allow blank so Google OAuth auto-signup never fails when names are omitted
    first_name = models.CharField(max_length=150, blank=True, default='')
    last_name = models.CharField(max_length=150, blank=True, default='')
    email = models.EmailField(unique=True)
    role = models.CharField(max_length=10, choices=Role.choices,
                            default=Role.CUSTOMER, db_index=True)
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=10, choices=Gender.choices, blank=True)
    avatar = models.ImageField(upload_to='avatars/', blank=True)

    phone = models.CharField(max_length=20, blank=True, validators=[phone_validator])
    address = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    county = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)
    country = models.CharField(max_length=100, default='Kenya')

    email_verified = models.BooleanField(default=False)
    phone_verified = models.BooleanField(default=False)
    marketing_opt_in = models.BooleanField(default=False)

    business_name = models.CharField(max_length=150, blank=True)
    business_description = models.TextField(blank=True)
    is_seller_verified = models.BooleanField(
        default=False,
        help_text="Mirrors Seller.approved_at. Approve sellers with Seller.approve(); "
                  "the dashboard checks Seller.is_approved.")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)

    objects = SoftDeleteUserManager()
    REQUIRED_FIELDS = ['email', 'first_name', 'last_name']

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

    # ---------- Role changes (used by the admin) ----------
    def make_seller(self):
        """Raises ValidationError if the user has no business name."""
        if not self.business_name:
            raise ValidationError({'business_name': 'Sellers must provide a business name.'})
        self.role = self.Role.SELLER
        self.save(update_fields=['role', 'updated_at'])

    def make_customer(self):
        self.role = self.Role.CUSTOMER
        self.is_seller_verified = False
        self.save(update_fields=['role', 'is_seller_verified', 'updated_at'])

    # ---------- Validation ----------
    def clean(self):
        super().clean()
        if self.role == self.Role.SELLER and not self.business_name:
            raise ValidationError({'business_name': 'Sellers must provide a business name.'})

    def save(self, *args, **kwargs):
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
        self.is_active = False
        self.save(update_fields=['deleted_at', 'is_active', 'updated_at'])

    def restore(self):
        self.deleted_at = None
        self.is_active = True
        self.save(update_fields=['deleted_at', 'is_active', 'updated_at'])

    def __str__(self):
        return f"{self.get_full_name() or self.username} ({self.get_role_display()})"


# =====================================================================
# Seller
# =====================================================================
class Seller(models.Model):
    """One-to-one profile of a user with the SELLER role."""
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="seller_profile",
    )
    business     = models.CharField(max_length=150)
    phone        = models.CharField(max_length=20, blank=True, validators=[phone_validator])
    mpesa_number = models.CharField(max_length=20, blank=True, validators=[phone_validator])
    is_active    = models.BooleanField(default=True, db_index=True)
    approved_at  = models.DateTimeField(null=True, blank=True)
    created_at   = models.DateTimeField(auto_now_add=True)
    updated_at   = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(fields=["business"], name="unique_seller_business"),
        ]

    def clean(self):
        super().clean()
        if not self.user.is_seller:
            raise ValidationError({"user": "Seller profile can only be attached to a SELLER user."})

    def save(self, *args, **kwargs):
        # Keep the linked user's business_name in sync with this profile
        if self.user_id and self.user.business_name != self.business:
            self.user.business_name = self.business
            self.user.save(update_fields=["business_name", "updated_at"])
        super().save(*args, **kwargs)

    # ---------- Approval: approved_at is the one source of truth ----------
    @property
    def is_approved(self):
        return self.is_active and self.approved_at is not None

    def approve(self):
        self.approved_at = self.approved_at or timezone.now()
        self.save()
        if not self.user.is_seller_verified:
            self.user.is_seller_verified = True
            self.user.save(update_fields=['is_seller_verified', 'updated_at'])

    # ---------- Earnings ----------
    def available_items(self):
        """Sold items that are delivered and not yet part of a payout."""
        return OrderItem.objects.filter(
            seller=self, payout__isnull=True,
            order__paid_at__isnull=False, order__status=Order.Status.DELIVERED)

    def pending_items(self):
        """Paid items still being fulfilled: earned, but not yet withdrawable."""
        return OrderItem.objects.filter(
            seller=self, payout__isnull=True, order__paid_at__isnull=False,
            order__status__in=[Order.Status.PAID, Order.Status.PROCESSING, Order.Status.SHIPPED])

    @staticmethod
    def _total(items):
        return sum((i.seller_earnings for i in items), Decimal('0'))

    def available_balance(self):
        return self._total(self.available_items())

    def pending_balance(self):
        return self._total(self.pending_items())

    def paid_out_total(self):
        return sum((p.amount for p in self.payouts.filter(status=Payout.Status.PAID)), Decimal('0'))

    def request_payout(self):
        """Group every available sale into one pending payout. Raises ValidationError."""
        minimum = StoreSettings.load().min_payout_amount
        with transaction.atomic():
            seller = Seller.objects.select_for_update().get(pk=self.pk)   # one request at a time
            if not seller.is_approved:
                raise ValidationError("Your seller account has not been approved yet.")
            if not seller.mpesa_number:
                raise ValidationError("Add your M-Pesa number before requesting a payout.")
            if seller.payouts.filter(status=Payout.Status.PENDING).exists():
                raise ValidationError("You already have a payout waiting to be paid.")

            items = list(seller.available_items().select_for_update(of=('self',)))
            amount = self._total(items)
            if amount < max(minimum, Decimal('1')):
                raise ValidationError(
                    f"The minimum payout is {minimum:,.0f}. You have {amount:,.0f} available.")

            payout = Payout.objects.create(seller=seller, amount=amount)
            OrderItem.objects.filter(pk__in=[i.pk for i in items]).update(payout=payout)
            return payout

    def __str__(self):
        return f"{self.business} ({self.user.email})"


# =====================================================================
# Product
# =====================================================================
class ProductQuerySet(SoftDeleteQuerySet):
    def mark_sold(self):
        now = timezone.now()
        return self.filter(deleted_at__isnull=True).update(
            deleted_at=now, sold_at=now, updated_at=now,
            reserved_order=None, reserved_until=None)

    def restore(self):
        return self.update(
            deleted_at=None, sold_at=None,
            reserved_order=None, reserved_until=None,
            updated_at=timezone.now())

    def on_hold(self):
        return self.filter(reserved_until__gt=timezone.now())

    def reserve(self, order, minutes=PAYMENT_HOLD_MINUTES):
        now = timezone.now()
        return (self.filter(deleted_at__isnull=True)
                .filter(Q(reserved_until__isnull=True)
                        | Q(reserved_until__lte=now)
                        | Q(reserved_order=order))
                .update(reserved_order=order,
                        reserved_until=now + timedelta(minutes=minutes)))

    def release(self, order):
        return self.filter(reserved_order=order).update(
            reserved_order=None, reserved_until=None)

    def release_expired(self):
        """Clear holds that have run out. Live holds are never touched."""
        return self.filter(reserved_until__lt=timezone.now()).update(
            reserved_order=None, reserved_until=None)

    # ---------- Offers ----------
    def with_offers(self):
        """Prefetch offers so Product.current_offer / current_price cost no extra queries."""
        return self.prefetch_related('offers')

    def discounted(self):
        """Products that have a live offer right now."""
        live_ids = Offer.objects.live().values('product_id')
        return self.filter(pk__in=live_ids)


class ProductManager(models.Manager.from_queryset(ProductQuerySet)):
    """Exposes every ProductQuerySet method on Product.objects and hides soft-deleted rows."""

    def get_queryset(self):
        return super().get_queryset().alive()


class Product(models.Model):
    STOCK_FIELDS = {'deleted_at', 'sold_at', 'reserved_order', 'reserved_until'}

    name = models.CharField(max_length=150)
    brand = models.CharField(max_length=80)
    category = models.CharField(max_length=80)
    sizes = models.CharField(max_length=100, help_text="Comma separated, e.g. 40,41,42")
    price = models.DecimalField(max_digits=10, decimal_places=2,
                                validators=[MinValueValidator(1)],
                                help_text="Regular price. Offers never change this value.")
    image = models.ImageField(upload_to='products/')
    description = models.TextField(blank=True)

    rating = models.DecimalField(max_digits=2, decimal_places=1, default=0,
                                 validators=[MinValueValidator(0), MaxValueValidator(5)])
    reviews_count = models.PositiveIntegerField(default=0)

    # Owner: blank means the shop itself owns this pair.
    # PROTECT so removing a seller can never turn their pairs into shop stock.
    seller = models.ForeignKey(
        "Seller",
        null=True, blank=True,
        on_delete=models.PROTECT,
        related_name="products",
        help_text="Leave blank for items the shop owns directly.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)
    sold_at = models.DateTimeField(null=True, blank=True, db_index=True)

    reserved_order = models.ForeignKey(
        'Order', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='reserved_products', editable=False)
    reserved_until = models.DateTimeField(null=True, blank=True, db_index=True, editable=False)

    objects = ProductManager()
    all_objects = ProductQuerySet.as_manager()

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=["seller", "deleted_at"]),
        ]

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
        return bool(self.reserved_until and self.reserved_until > timezone.now())

    @property
    def inventory_status(self):
        if self.is_sold:
            return "sold"
        if self.is_deleted:
            return "deleted"
        if self.is_on_hold:
            return "reserved"
        return "on_sale"

    # ---------- Offers and pricing ----------
    @property
    def current_offer(self):
        """The live offer for this product, or None.

        Uses prefetched offers when available (see ProductQuerySet.with_offers),
        otherwise runs one query.
        """
        now = timezone.now()
        for offer in self.offers.all():
            if offer.is_live_at(now):
                return offer
        return None

    @property
    def is_discounted(self):
        return self.current_offer is not None

    @property
    def discount_percent(self):
        offer = self.current_offer
        return offer.discount_percent if offer else 0

    @property
    def current_price(self):
        """What a customer pays right now. USE THIS when creating an OrderItem."""
        offer = self.current_offer
        return offer.sale_price if offer else self.price

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.deleted_at = None
            self.sold_at = None
            self.reserved_order = None
            self.reserved_until = None
        elif not args and kwargs.get('update_fields') is None:
            # An ordinary edit must not write back old stock values
            kwargs['update_fields'] = [
                f.name for f in self._meta.concrete_fields
                if not f.primary_key and f.name not in self.STOCK_FIELDS]
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self.deleted_at = timezone.now()
        self.save(update_fields=['deleted_at', 'updated_at'])

    def mark_sold(self):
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


# =====================================================================
# Offer (on-sale discounts, created by an admin from the dashboard)
# =====================================================================
class OfferQuerySet(models.QuerySet):
    def live(self):
        """Active, started, not ended, and the pair is still available."""
        now = timezone.now()
        return (self.filter(is_active=True,
                            starts_at__lte=now,
                            product__deleted_at__isnull=True)   # sold pairs are soft deleted too
                .filter(Q(ends_at__isnull=True) | Q(ends_at__gt=now)))


class Offer(models.Model):
    """A percentage discount on one product for a period of time.

    The product's own `price` is never changed: the sale price is computed from it,
    so ending or deleting an offer puts the regular price straight back.
    """
    product = models.ForeignKey(
        Product, on_delete=models.CASCADE, related_name="offers")
    discount_percent = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(90)],
        help_text="Percentage taken off the regular price, 1 to 90.")
    starts_at = models.DateTimeField(default=timezone.now)
    ends_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Leave empty to run until an admin pauses or deletes it.")
    is_active = models.BooleanField(default=True, help_text="Untick to pause the offer.")

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = OfferQuerySet.as_manager()

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["product", "is_active"]),
        ]

    # ---------- Price ----------
    @property
    def sale_price(self):
        """Whole shillings (M-Pesa takes whole amounts), never below 1."""
        raw = self.product.price * (Decimal(100) - self.discount_percent) / Decimal(100)
        return max(raw.quantize(Decimal('1'), ROUND_HALF_UP), Decimal('1'))

    @property
    def saving(self):
        return self.product.price - self.sale_price

    # ---------- State ----------
    def is_live_at(self, when):
        return (self.is_active
                and self.starts_at <= when
                and (self.ends_at is None or self.ends_at > when))

    @property
    def is_live(self):
        return self.is_live_at(timezone.now())

    @property
    def state(self):
        """live / scheduled / paused / expired, used for the dashboard badge."""
        now = timezone.now()
        if not self.is_active:
            return "paused"
        if self.ends_at and self.ends_at <= now:
            return "expired"
        if self.starts_at > now:
            return "scheduled"
        return "live"

    # ---------- Validation ----------
    def clean(self):
        super().clean()
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValidationError({"ends_at": "End must be after the start."})

        # No two active offers for the same pair may overlap in time
        if self.product_id and self.is_active and self.starts_at:
            clashes = Offer.objects.filter(product_id=self.product_id, is_active=True)
            if self.pk:
                clashes = clashes.exclude(pk=self.pk)
            if self.ends_at:
                clashes = clashes.filter(starts_at__lt=self.ends_at)
            clashes = clashes.filter(Q(ends_at__isnull=True) | Q(ends_at__gt=self.starts_at))
            if clashes.exists():
                raise ValidationError(
                    "This product already has an offer running in that period.")

    def __str__(self):
        return f"{self.product.name}: {self.discount_percent}% off"


# =====================================================================
# Brand
# =====================================================================
class Brand(models.Model):
    name = models.CharField(max_length=60, unique=True)
    slug = models.SlugField(max_length=70, unique=True, blank=True)
    logo = models.ImageField(upload_to='brands/', blank=True)
    display_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['display_order', 'name']

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            base = slugify(self.name) or "brand"
            slug = base
            n = 2
            while Brand.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base}-{n}"
                n += 1
            self.slug = slug
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        return f"{reverse('home')}?brand={self.slug}#products"


# =====================================================================
# Category
# =====================================================================
class Category(models.Model):
    name = models.CharField(max_length=80, unique=True)
    slug = models.SlugField(max_length=90, unique=True, blank=True)
    image = models.ImageField(upload_to='categories/', blank=True)
    is_active = models.BooleanField(default=True)
    sort_order = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    deleted_at = models.DateTimeField(null=True, blank=True, db_index=True)

    objects = SoftDeleteManager()
    all_objects = SoftDeleteQuerySet.as_manager()

    class Meta:
        ordering = ['sort_order', 'name']
        verbose_name_plural = 'categories'

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.deleted_at = None

        # auto-generate slug if missing or not provided
        if not self.slug:
            base = slugify(self.name) or "category"
            slug = base
            n = 2
            while Category.all_objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug = f"{base}-{n}"
                n += 1
            self.slug = slug

        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self.deleted_at = timezone.now()
        self.save(update_fields=['deleted_at', 'updated_at'])

    def restore(self):
        self.deleted_at = None
        self.save(update_fields=['deleted_at', 'updated_at'])

    def get_absolute_url(self):
        return f"{reverse('home')}?category={self.slug}#products"

    def __str__(self):
        return self.name


# =====================================================================
# Orders
# =====================================================================
class Order(models.Model):
    class Status(models.TextChoices):
        PENDING    = 'pending',    'Pending'
        PAID       = 'paid',       'Paid'
        PROCESSING = 'processing', 'Processing'
        SHIPPED    = 'shipped',    'Shipped'
        DELIVERED  = 'delivered',  'Delivered'
        CANCELLED  = 'cancelled',  'Cancelled'

    class PaymentMethod(models.TextChoices):
        MPESA = 'mpesa', 'M-Pesa'

    class PaymentState(models.TextChoices):
        PAID    = 'paid',    'Paid'
        WAITING = 'waiting', 'Awaiting M-Pesa'
        FAILED  = 'failed',  'Payment failed'
        UNPAID  = 'unpaid',  'Unpaid'

    # PAID and SHIPPED stay in Status so existing rows and the Django admin keep
    # working, but the dashboard only lets staff pick these four.
    DASHBOARD_STATUSES = (Status.PENDING, Status.PROCESSING, Status.DELIVERED, Status.CANCELLED)

    # Which status may follow which. Anything else is refused.
    TRANSITIONS = {
        Status.PENDING:    {Status.PAID, Status.PROCESSING, Status.CANCELLED},
        Status.PAID:       {Status.PROCESSING, Status.SHIPPED, Status.DELIVERED, Status.CANCELLED},
        Status.PROCESSING: {Status.SHIPPED, Status.DELIVERED, Status.CANCELLED},
        Status.SHIPPED:    {Status.DELIVERED},
        Status.DELIVERED:  set(),
        Status.CANCELLED:  set(),
    }
    # An order that has not been paid for is never fulfilled.
    REQUIRES_PAYMENT = frozenset({Status.PROCESSING, Status.SHIPPED, Status.DELIVERED})

    # Set by the check_payments command when M-Pesa says paid but the callback never came
    AWAITING_CHECK = 'We are confirming your payment. Please do not pay again.'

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

    mpesa_checkout_request_id = models.CharField(max_length=100, blank=True, db_index=True)
    mpesa_merchant_request_id = models.CharField(max_length=100, blank=True)
    mpesa_receipt = models.CharField(max_length=30, blank=True)
    payment_result_code = models.IntegerField(null=True, blank=True)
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
        if self.status == self.Status.PAID and not self.paid_at:
            self.paid_at = timezone.now()
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = set(kwargs['update_fields']) | {'paid_at'}
        super().save(*args, **kwargs)

    # ---------- Payment ----------
    @property
    def is_paid(self):
        return self.paid_at is not None

    @property
    def payment_state(self):
        if self.is_paid:
            return self.PaymentState.PAID
        if self.payment_result_code is not None:
            return self.PaymentState.FAILED
        if self.mpesa_checkout_request_id:
            return self.PaymentState.WAITING
        return self.PaymentState.UNPAID

    def get_payment_state_display(self):
        return self.PaymentState(self.payment_state).label

    def mark_items_sold(self):
        """Take this order's products off sale.
        Returns True if one of them had already been sold or removed."""
        product_ids = {pid for pid in self.items.values_list('product_id', flat=True) if pid}
        if not product_ids:
            return False
        sold_now = Product.all_objects.filter(pk__in=product_ids).mark_sold()
        return sold_now < len(product_ids)

    # ---------- Status changes ----------
    def status_change_error(self, new_status):
        """Why `new_status` is not allowed right now, or None if it is."""
        if new_status not in self.Status.values:
            return "Unknown status."
        if new_status == self.Status.PAID:
            # Money is recorded only by the M-Pesa callback or an admin with the receipt code
            return "Payment is recorded by M-Pesa, or by an admin with the receipt code."
        if new_status not in self.TRANSITIONS.get(self.status, ()):
            return (f"An order cannot go from {self.get_status_display()} "
                    f"to {self.Status(new_status).label}.")
        if new_status in self.REQUIRES_PAYMENT and not self.is_paid:
            return "Payment has not been received, so this order cannot be processed yet."
        return None

    def available_status_changes(self):
        """(value, label) pairs the dashboard may offer for this order right now."""
        return [(s.value, s.label) for s in self.DASHBOARD_STATUSES
                if self.status_change_error(s) is None]

    def change_status(self, new_status):
        """Validate under a row lock, save, then run side effects.

        Raises ValidationError if the change is not allowed. The lock means a
        payment callback cannot slip in between the check and the save.
        """
        with transaction.atomic():
            order = Order.objects.select_for_update().get(pk=self.pk)  # fresh state
            if error := order.status_change_error(new_status):
                raise ValidationError(error)
            order.status = new_status
            order.save(update_fields=['status', 'updated_at'])
            if new_status == self.Status.CANCELLED:
                Product.all_objects.release(order)   # put held pairs back on sale
        # Keep the caller's instance in sync with what was saved
        self.status, self.updated_at = order.status, order.updated_at
        return order

    def __str__(self):
        return self.reference


class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='order_items')
    product_name = models.CharField(max_length=150)
    # Price actually charged. When an offer is live, set this from Product.current_price.
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    # What the pair cost without the offer, and the discount applied. Snapshots for reports.
    original_price = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True,
        help_text="Regular price at purchase time. Empty on orders made before offers existed.")
    discount_percent = models.PositiveSmallIntegerField(
        default=0, help_text="Offer discount applied at purchase time.")
    size = models.CharField(max_length=100, blank=True)
    quantity = models.PositiveIntegerField(default=1)

    # Copied from the product and the store settings when the order is made,
    # so later changes never rewrite what a seller earned on an old sale.
    seller = models.ForeignKey(
        "Seller",
        null=True, blank=True,
        on_delete=models.PROTECT,
        related_name="order_items",
        help_text="Snapshot of Product.seller at purchase time.",
    )
    commission_rate = models.DecimalField(
        max_digits=5, decimal_places=4, default=0,
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        help_text="Share kept by the shop, e.g. 0.10 = 10%. Snapshot at purchase time.",
    )
    # Set when this sale is included in a payout request
    payout = models.ForeignKey(
        "Payout", null=True, blank=True, on_delete=models.PROTECT, related_name="items",
    )

    class Meta:
        indexes = [
            models.Index(fields=["seller", "order"]),
        ]

    @classmethod
    def price_fields_for(cls, product):
        """Price snapshot for a new line: {'unit_price', 'original_price', 'discount_percent'}.

        Use it where orders are created, e.g.
            OrderItem(order=order, product=p, product_name=p.name, ...,
                      **OrderItem.price_fields_for(p))
        """
        offer = product.current_offer
        return {
            'unit_price': offer.sale_price if offer else product.price,
            'original_price': product.price,
            'discount_percent': offer.discount_percent if offer else 0,
        }

    @property
    def line_total(self):
        return self.unit_price * self.quantity

    @property
    def commission_amount(self):
        # Commission is taken on what the customer paid, so it already reflects any offer.
        return (self.line_total * self.commission_rate).quantize(Decimal('0.01'), ROUND_HALF_UP)

    @property
    def seller_earnings(self):
        """What the seller is owed for this line, or 0 for shop-owned pairs."""
        if not self.seller_id:
            return Decimal('0')
        return self.line_total - self.commission_amount

    def __str__(self):
        return f"{self.quantity} x {self.product_name}"


class PaymentAttempt(models.Model):
    order = models.ForeignKey(Order, on_delete=models.PROTECT, related_name='payment_attempts')
    checkout_request_id = models.CharField(max_length=100, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.order.reference} - {self.checkout_request_id}"


# =====================================================================
# Payout
# =====================================================================
class Payout(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PAID    = "paid",    "Paid"
        FAILED  = "failed",  "Failed"

    seller     = models.ForeignKey(Seller, on_delete=models.PROTECT, related_name="payouts")
    amount     = models.DecimalField(max_digits=10, decimal_places=2,
                                     validators=[MinValueValidator(1)])
    status     = models.CharField(max_length=10, choices=Status.choices,
                                  default=Status.PENDING, db_index=True)
    reference  = models.CharField(max_length=30, blank=True)
    notes      = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    paid_at    = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            # One pending payout per seller, enforced by the database
            models.UniqueConstraint(
                fields=["seller"],
                condition=models.Q(status="pending"),
                name="one_pending_payout_per_seller",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.status == self.Status.PAID and not self.paid_at:
            self.paid_at = timezone.now()
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = set(kwargs['update_fields']) | {'paid_at'}
        super().save(*args, **kwargs)

    # ---------- Settling a pending payout ----------
    def mark_paid(self, reference):
        """Record that the money was sent. `reference` is the M-Pesa receipt code."""
        reference = (reference or '').strip().upper()
        if not reference:
            raise ValidationError("Enter the M-Pesa receipt code for this payout.")
        with transaction.atomic():
            payout = Payout.objects.select_for_update().get(pk=self.pk)
            if payout.status != self.Status.PENDING:
                raise ValidationError("Only a pending payout can be marked paid.")
            payout.status = self.Status.PAID
            payout.reference = reference[:30]
            payout.save()
        self.status, self.reference, self.paid_at = payout.status, payout.reference, payout.paid_at

    def mark_failed(self, notes=''):
        """The payout was not sent: its sales become available again."""
        with transaction.atomic():
            payout = Payout.objects.select_for_update().get(pk=self.pk)
            if payout.status != self.Status.PENDING:
                raise ValidationError("Only a pending payout can be marked failed.")
            payout.status = self.Status.FAILED
            payout.notes = notes or payout.notes
            payout.save()
            payout.items.update(payout=None)
        self.status, self.notes = payout.status, payout.notes

    def __str__(self):
        return f"{self.seller.business} · KSh {self.amount:,.0f} · {self.status}"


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


# =====================================================================
# Store settings
# =====================================================================
SETTINGS_CACHE_KEY = "store_settings_v1"
SETTINGS_CACHE_SECONDS = 60


class StoreSettings(models.Model):
    """Single-row store settings. Use StoreSettings.load()."""
    store_name        = models.CharField(max_length=120, default="EliteHockey")
    store_email       = models.EmailField(blank=True)
    store_phone       = models.CharField(max_length=20, blank=True)
    currency_label    = models.CharField(max_length=8, default="KSh")

    delivery_fee      = models.DecimalField(max_digits=10, decimal_places=2, default=0,
                                            validators=[MinValueValidator(0)])

    commission_rate   = models.DecimalField(
        max_digits=5, decimal_places=4, default=Decimal("0.10"),
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        help_text="Share the shop keeps from each seller sale, e.g. 0.10 = 10%.")
    min_payout_amount = models.DecimalField(max_digits=10, decimal_places=2, default=1000,
                                            validators=[MinValueValidator(1)])

    # An escape hatch for a future auto-payout flow; keep False by default.
    auto_approve_payouts = models.BooleanField(default=False)

    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        verbose_name = "Store settings"
        verbose_name_plural = "Store settings"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)
        cache.delete(SETTINGS_CACHE_KEY)      # a changed setting applies at once

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def __str__(self):
        return "Store settings"


def get_store_settings():
    data = cache.get(SETTINGS_CACHE_KEY)
    if data is None:
        data = StoreSettings.load()
        cache.set(SETTINGS_CACHE_KEY, data, SETTINGS_CACHE_SECONDS)
    return data