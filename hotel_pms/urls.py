"""
URL configuration for hotel_pms project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/4.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path

from hotel import views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/health/', views.health, name='health'),
    path('api/auth/login/', views.login_staff, name='login_staff'),
    path('api/auth/logout/', views.logout_staff, name='logout_staff'),
    path('api/auth/me/', views.current_staff_session, name='current_staff_session'),
    path('api/auth/change-password/', views.change_staff_password, name='change_staff_password'),
    path('api/staff/', views.staff_collection, name='staff_collection'),
    path('api/rooms/', views.room_collection, name='room_collection'),
    path('api/rooms/categories/', views.room_category_collection, name='room_category_collection'),
    path('api/rooms/categories/<int:category_id>/', views.room_category_detail, name='room_category_detail'),
    path('api/rooms/<int:room_id>/', views.room_detail, name='room_detail'),
    path('api/rooms/<int:room_id>/housekeeping/', views.room_housekeeping_status, name='room_housekeeping_status'),
    path('api/housekeeping/assignments/', views.housekeeping_assignment_collection, name='housekeeping_assignment_collection'),
    path('api/housekeeping/checklists/', views.housekeeping_checklist_collection, name='housekeeping_checklist_collection'),
    path('api/housekeeping/templates/', views.housekeeping_template_collection, name='housekeeping_template_collection'),
    path('api/housekeeping/photos/', views.housekeeping_photo_collection, name='housekeeping_photo_collection'),
    path('api/housekeeping/reports/', views.housekeeping_report_collection, name='housekeeping_report_collection'),
    path('api/housekeeping/offline-sync/', views.housekeeping_offline_sync_collection, name='housekeeping_offline_sync_collection'),
    path('api/housekeeping/closures/', views.housekeeping_closure_collection, name='housekeeping_closure_collection'),
    path('api/reservations/', views.reservation_collection, name='reservation_collection'),
    path('api/reservations/groups/', views.group_reservation_collection, name='group_reservation_collection'),
    path('api/reservations/waiting-list/', views.waiting_list_collection, name='waiting_list_collection'),
    path('api/reservations/<int:reservation_id>/', views.reservation_detail, name='reservation_detail'),
    path('api/reservations/<int:reservation_id>/status/', views.reservation_status, name='reservation_status'),
    path('api/reservations/<int:reservation_id>/folio/', views.folio_charge_collection, name='folio_charge_collection'),
    path('api/reservations/<int:reservation_id>/documents/', views.reservation_document_collection, name='reservation_document_collection'),
    path('api/reservations/<int:reservation_id>/occupants/', views.reservation_occupant_collection, name='reservation_occupant_collection'),
    path('api/reservations/<int:reservation_id>/messages/', views.reservation_message_collection, name='reservation_message_collection'),
    path('api/reservations/<int:reservation_id>/cards/', views.key_card_collection, name='key_card_collection'),
    path('api/cards/<int:card_id>/disable/', views.key_card_disable, name='key_card_disable'),
    path('api/reception/today/', views.reception_today, name='reception_today'),
    path('api/reception/handovers/', views.reception_handover_collection, name='reception_handover_collection'),
    path('api/reception/cash-stations/', views.reception_cash_station_collection, name='reception_cash_station_collection'),
    path('api/channel-manager/sync/', views.channel_manager_sync, name='channel_manager_sync'),
    path('api/management/dashboard/', views.management_dashboard, name='management_dashboard'),
    path('api/management/period-finance/', views.manager_period_finance, name='manager_period_finance'),
    path('api/management/settings/', views.establishment_settings, name='establishment_settings'),
    path('api/management/site/', views.management_public_site, name='management_public_site'),
    path('api/management/site/images/', views.management_site_images, name='management_site_images'),
    path('api/management/site/images/<int:image_id>/', views.management_site_image_detail, name='management_site_image_detail'),
    path('api/management/approvals/', views.manager_approval_collection, name='manager_approval_collection'),
    path('api/management/purchase-requests/', views.purchase_request_collection, name='purchase_request_collection'),
    path('api/purchases/', views.purchase_collection, name='purchase_collection'),
    path('api/finance/closures/', views.cash_closure_collection, name='cash_closure_collection'),
    path('api/finance/expenses/', views.expense_collection, name='expense_collection'),
    path('api/pos/orders/', views.pos_order_collection, name='pos_order_collection'),
    path('api/pos/orders/<int:order_id>/', views.pos_order_detail, name='pos_order_detail'),
    path('api/kitchen/tickets/', views.kitchen_ticket_collection, name='kitchen_ticket_collection'),
    path('api/kitchen/dishes/', views.kitchen_dish_collection, name='kitchen_dish_collection'),
    path('api/kitchen/stock/', views.kitchen_stock_collection, name='kitchen_stock_collection'),
    path('api/reports/daily-orders/', views.daily_orders_report, name='daily_orders_report'),
    path('api/housekeeping/deliveries/', views.housekeeping_delivery_collection, name='housekeeping_delivery_collection'),
    path('api/pos/tables/', views.pos_table_collection, name='pos_table_collection'),
    path('api/pos/cash-sessions/', views.pos_cash_session_collection, name='pos_cash_session_collection'),
    path('api/stocks/products/', views.stock_product_collection, name='stock_product_collection'),
    path('api/stocks/movements/', views.stock_movement_collection, name='stock_movement_collection'),
    path('api/maintenance/tickets/', views.maintenance_ticket_collection, name='maintenance_ticket_collection'),
    path('api/guest-requests/', views.guest_request_collection, name='guest_request_collection'),
    path('api/notifications/', views.notification_collection, name='notification_collection'),
    path('api/audit/logs/', views.audit_log_collection, name='audit_log_collection'),
    path('api/platform/login/', views.platform_login, name='platform_login'),
    path('api/platform/overview/', views.platform_overview, name='platform_overview'),
    path('api/platform/establishments/', views.platform_establishment_collection, name='platform_establishment_collection'),
    path('api/platform/establishments/<slug:slug>/', views.platform_establishment_detail, name='platform_establishment_detail'),
    path('api/platform/establishments/<slug:slug>/payments/', views.platform_establishment_payments, name='platform_establishment_payments'),
    path('api/platform/establishments/<slug:slug>/logins/', views.platform_establishment_logins, name='platform_establishment_logins'),
    path(
        'api/platform/establishments/<slug:slug>/managers/<int:staff_id>/reset-password/',
        views.platform_reset_manager_password,
        name='platform_reset_manager_password',
    ),
    path('api/platform/plans/', views.platform_plan_collection, name='platform_plan_collection'),
    path('api/platform/plans/<int:plan_id>/', views.platform_plan_detail, name='platform_plan_detail'),
    path('api/platform/payments/', views.platform_payment_collection, name='platform_payment_collection'),
    path('api/platform/settings/', views.platform_settings, name='platform_settings'),
    path('api/establishments/register/', views.register_establishment, name='register_establishment'),
    path('api/establishments/<slug:slug>/manager/', views.create_establishment_manager, name='create_establishment_manager'),
    path('api/establishments/<slug:slug>/overview/', views.establishment_overview, name='establishment_overview'),
    path('api/public/hotels/<slug:slug>/', views.public_establishment_site, name='public_establishment_site'),
    path('api/public/hotels/<slug:slug>/images/<int:image_id>/', views.public_site_image, name='public_site_image'),
    path('api/public/hotels/<slug:slug>/room-service/<str:room_number>/<str:code>/', views.public_room_service, name='public_room_service'),
    path('api/public/hotels/<slug:slug>/room-service/<str:room_number>/<str:code>/requests/', views.public_guest_request, name='public_guest_request'),
    path('api/public/hotels/<slug:slug>/room-service/<str:room_number>/<str:code>/orders/<int:order_id>/ack/', views.public_room_service_order_ack, name='public_room_service_order_ack'),
]
