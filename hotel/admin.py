from django.contrib import admin

from .models import Establishment, Guest, PlatformSettings, Reservation, Room, RoomCategory, StaffMember, SubscriptionPayment, SubscriptionPlan


@admin.register(Establishment)
class EstablishmentAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'subscription_status', 'plan', 'trial_ends_at', 'paid_until', 'default_currency')
    search_fields = ('name', 'slug', 'city')
    prepopulated_fields = {'slug': ('name',)}


@admin.register(RoomCategory)
class RoomCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'establishment', 'nightly_rate', 'currency')
    list_filter = ('establishment',)


@admin.register(Room)
class RoomAdmin(admin.ModelAdmin):
    list_display = ('number', 'establishment', 'category', 'status', 'housekeeping_status')
    list_filter = ('establishment', 'status', 'housekeeping_status')
    search_fields = ('number',)


admin.site.register(Guest)
admin.site.register(Reservation)


@admin.register(StaffMember)
class StaffMemberAdmin(admin.ModelAdmin):
    list_display = ('user', 'establishment', 'role', 'is_active')
    list_filter = ('establishment', 'role', 'is_active')
    search_fields = ('user__email', 'user__first_name', 'user__last_name', 'establishment__name')


@admin.register(SubscriptionPlan)
class SubscriptionPlanAdmin(admin.ModelAdmin):
    list_display = ('name', 'billing_type', 'monthly_price', 'duration_months', 'currency', 'is_active')


@admin.register(SubscriptionPayment)
class SubscriptionPaymentAdmin(admin.ModelAdmin):
    list_display = ('receipt_number', 'establishment', 'amount', 'currency', 'method', 'paid_at', 'period_start', 'period_end')
    list_filter = ('method', 'currency')
    search_fields = ('receipt_number', 'establishment__name', 'reference')


@admin.register(PlatformSettings)
class PlatformSettingsAdmin(admin.ModelAdmin):
    list_display = ('company_name', 'phone', 'email', 'updated_at')
