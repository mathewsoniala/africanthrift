from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.utils import timezone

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