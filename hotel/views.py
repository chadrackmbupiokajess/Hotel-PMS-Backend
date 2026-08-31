import json
import hashlib
import re
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation

from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import F, Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils.text import slugify
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .models import (
    AuditLog,
    ChannelSyncLog,
    CashClosure,
    Establishment,
    FolioCharge,
    Guest,
    HousekeepingLog,
    HousekeepingChecklist,
    KeyCard,
    MaintenanceTicket,
    ManagerApproval,
    Notification,
    PosOrder,
    PosOrderItem,
    PurchaseOrder,
    Reservation,
    Room,
    RoomAssignment,
    RoomCategory,
    StaffMember,
    StockMovement,
    StockProduct,
    Supplier,
)


ROLE_MODULES = {
    StaffMember.Role.MANAGER: [
        'Direction',
        'Reception',
        'Reservations',
        'POS',
        'Housekeeping',
        'Maintenance',
        'Clients',
        'Stocks',
        'Finance',
        'Rapports',
        'Parametres',
        'Administration',
    ],
    StaffMember.Role.RECEPTIONIST: ['Reception', 'Reservations', 'Clients', 'Housekeeping'],
    StaffMember.Role.SERVER: ['POS', 'Clients'],
    StaffMember.Role.HOUSEKEEPING: ['Housekeeping', 'Maintenance'],
    StaffMember.Role.ACCOUNTANT: ['Finance', 'Rapports', 'Stocks'],
}


def _payload(request):
    if not request.body:
        return {}
    return json.loads(request.body.decode('utf-8'))


def _room_stats(establishment):
    stats = {
        'total': establishment.rooms.count(),
        'available': establishment.rooms.filter(status=Room.RoomStatus.AVAILABLE).count(),
        'occupied': establishment.rooms.filter(status=Room.RoomStatus.OCCUPIED).count(),
        'cleaning': establishment.rooms.filter(status=Room.RoomStatus.CLEANING).count(),
        'out_of_service': establishment.rooms.filter(status=Room.RoomStatus.OUT_OF_SERVICE).count(),
    }
    stats['occupancy_rate'] = round((stats['occupied'] / stats['total']) * 100) if stats['total'] else 0
    return stats


def _staff_payload(staff):
    return {
        'id': staff.id,
        'name': staff.user.get_full_name() or staff.user.username,
        'email': staff.user.email,
        'role': staff.role,
        'role_label': staff.get_role_display(),
        'modules': ROLE_MODULES.get(staff.role, []),
        'establishment': {
            'id': staff.establishment.id,
            'name': staff.establishment.name,
            'slug': staff.establishment.slug,
        },
    }


def _money(value):
    try:
        amount = Decimal(str(value or 0))
    except (InvalidOperation, ValueError):
        amount = Decimal('0')
    return amount.quantize(Decimal('0.01'))


def _coordinate(value):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError('Coordonnee invalide.')
    return amount.quantize(Decimal('0.000001'))


def _reservation_nights(reservation):
    return max((reservation.departure_date - reservation.arrival_date).days, 1)


def _reservation_rate(reservation):
    return reservation.negotiated_rate if reservation.negotiated_rate is not None else reservation.nightly_rate


def _room_has_overlap(room, arrival, departure, exclude_id=None):
    reservations = room.reservations.exclude(
        status__in=[Reservation.ReservationStatus.CHECKED_OUT, Reservation.ReservationStatus.CANCELED]
    )
    if exclude_id:
        reservations = reservations.exclude(id=exclude_id)
    return reservations.filter(arrival_date__lt=departure, departure_date__gt=arrival).exists()


def _refresh_expired_cards(reservation):
    now = timezone.now()
    reservation.key_cards.filter(
        status=KeyCard.CardStatus.ACTIVE,
        valid_until__lt=now,
    ).update(status=KeyCard.CardStatus.EXPIRED)


def _folio_summary(reservation):
    nights = _reservation_nights(reservation)
    accommodation = (_reservation_rate(reservation) * nights) - reservation.discount
    charges = reservation.folio_charges.exclude(service=FolioCharge.Service.PAYMENT)
    payments = reservation.folio_charges.filter(service=FolioCharge.Service.PAYMENT)
    service_total = sum((charge.amount for charge in charges), Decimal('0'))
    payment_total = sum((payment.amount for payment in payments), Decimal('0'))
    subtotal = accommodation + service_total
    tax_amount = subtotal * Decimal(str(reservation.establishment.tax_rate)) / Decimal('100')
    gross_total = subtotal + tax_amount
    deposit = _money(reservation.deposit)
    paid_total = deposit + payment_total
    return {
        'nights': nights,
        'accommodation_total': float(accommodation),
        'service_total': float(service_total),
        'tax_amount': float(tax_amount.quantize(Decimal('0.01'))),
        'deposit': float(deposit),
        'payment_total': float(payment_total),
        'gross_total': float(gross_total),
        'balance': float(gross_total - paid_total),
    }


def _reservation_payload(reservation):
    _refresh_expired_cards(reservation)
    return {
        'id': reservation.id,
        'guest': {
            'id': reservation.guest.id,
            'name': reservation.guest.full_name,
            'phone': reservation.guest.phone,
            'email': reservation.guest.email,
        },
        'room': {
            'id': reservation.room.id,
            'number': reservation.room.number,
            'category': reservation.room.category.name,
        },
        'arrival_date': reservation.arrival_date.isoformat(),
        'departure_date': reservation.departure_date.isoformat(),
        'nights': _reservation_nights(reservation),
        'nightly_rate': float(reservation.nightly_rate),
        'negotiated_rate': float(reservation.negotiated_rate) if reservation.negotiated_rate is not None else None,
        'discount': float(reservation.discount),
        'deposit': float(reservation.deposit),
        'currency': reservation.currency,
        'source': reservation.source,
        'source_label': reservation.get_source_display(),
        'status': reservation.status,
        'status_label': reservation.get_status_display(),
        'folio': _folio_summary(reservation),
        'charges': [
            {
                'id': charge.id,
                'service': charge.service,
                'service_label': charge.get_service_display(),
                'description': charge.description,
                'amount': float(charge.amount),
                'currency': charge.currency,
            }
            for charge in reservation.folio_charges.all()
        ],
        'cards': [
            {
                'id': card.id,
                'card_uid': card.card_uid,
                'valid_from': card.valid_from.isoformat(),
                'valid_until': card.valid_until.isoformat(),
                'card_type': card.card_type,
                'master_flag': card.master_flag,
                'status': card.status,
                'status_label': card.get_status_display(),
            }
            for card in reservation.key_cards.all()
        ],
    }


def _stock_product_payload(product):
    return {
        'id': product.id,
        'name': product.name,
        'zone': product.zone,
        'zone_label': product.get_zone_display(),
        'unit': product.unit,
        'quantity': float(product.quantity),
        'min_threshold': float(product.min_threshold),
        'unit_cost': float(product.unit_cost),
        'currency': product.currency,
        'is_critical': product.quantity <= product.min_threshold,
    }


def _stock_movement_payload(movement):
    return {
        'id': movement.id,
        'product_id': movement.product_id,
        'product_name': movement.product.name,
        'movement_type': movement.movement_type,
        'movement_type_label': movement.get_movement_type_display(),
        'quantity': float(movement.quantity),
        'note': movement.note,
        'created_at': movement.created_at.isoformat(),
    }


def _maintenance_ticket_payload(ticket):
    return {
        'id': ticket.id,
        'title': ticket.title,
        'description': ticket.description,
        'priority': ticket.priority,
        'priority_label': ticket.get_priority_display(),
        'status': ticket.status,
        'status_label': ticket.get_status_display(),
        'room': {
            'id': ticket.room.id,
            'number': ticket.room.number,
        } if ticket.room else None,
        'created_at': ticket.created_at.isoformat(),
        'resolved_at': ticket.resolved_at.isoformat() if ticket.resolved_at else None,
    }


def _housekeeping_log_payload(log):
    return {
        'id': log.id,
        'room': {
            'id': log.room.id,
            'number': log.room.number,
        },
        'action': log.action,
        'action_label': log.get_action_display(),
        'room_status': log.room_status,
        'housekeeping_status': log.housekeeping_status,
        'manual_status': log.manual_status,
        'note': log.note,
        'created_by': log.created_by.get_full_name() or log.created_by.email if log.created_by else '',
        'created_at': log.created_at.isoformat(),
    }


def _audit_payload(log):
    return {
        'id': log.id,
        'action': log.action,
        'action_label': log.get_action_display(),
        'object_type': log.object_type,
        'object_id': log.object_id,
        'summary': log.summary,
        'user': log.user.get_full_name() or log.user.email if log.user else '',
        'created_at': log.created_at.isoformat(),
    }


def _notification_payload(notification):
    return {
        'id': notification.id,
        'notification_type': notification.notification_type,
        'notification_type_label': notification.get_notification_type_display(),
        'priority': notification.priority,
        'priority_label': notification.get_priority_display(),
        'title': notification.title,
        'message': notification.message,
        'is_read': notification.is_read,
        'created_at': notification.created_at.isoformat(),
        'read_at': notification.read_at.isoformat() if notification.read_at else None,
    }


def _assignment_payload(assignment):
    return {
        'id': assignment.id,
        'room': {
            'id': assignment.room.id,
            'number': assignment.room.number,
            'category': assignment.room.category.name,
        },
        'assigned_to': {
            'id': assignment.assigned_to.id,
            'name': assignment.assigned_to.user.get_full_name() or assignment.assigned_to.user.email,
            'role_label': assignment.assigned_to.get_role_display(),
        } if assignment.assigned_to else None,
        'priority': assignment.priority,
        'priority_label': assignment.get_priority_display(),
        'status': assignment.status,
        'status_label': assignment.get_status_display(),
        'note': assignment.note,
        'started_at': assignment.started_at.isoformat() if assignment.started_at else None,
        'completed_at': assignment.completed_at.isoformat() if assignment.completed_at else None,
        'created_at': assignment.created_at.isoformat(),
    }


def _checklist_payload(checklist):
    return {
        'id': checklist.id,
        'room': {
            'id': checklist.room.id,
            'number': checklist.room.number,
        },
        'assignment_id': checklist.assignment_id,
        'linen_ok': checklist.linen_ok,
        'bathroom_ok': checklist.bathroom_ok,
        'minibar_ok': checklist.minibar_ok,
        'equipment_ok': checklist.equipment_ok,
        'security_ok': checklist.security_ok,
        'score': checklist.score,
        'note': checklist.note,
        'validated_by': checklist.validated_by.get_full_name() or checklist.validated_by.email if checklist.validated_by else '',
        'created_at': checklist.created_at.isoformat(),
    }


def _approval_payload(approval):
    reservation = approval.reservation
    return {
        'id': approval.id,
        'approval_type': approval.approval_type,
        'approval_type_label': approval.get_approval_type_display(),
        'status': approval.status,
        'status_label': approval.get_status_display(),
        'amount': float(approval.amount),
        'currency': approval.currency,
        'reason': approval.reason,
        'reservation': {
            'id': reservation.id,
            'guest_name': reservation.guest.full_name,
            'room_number': reservation.room.number,
        } if reservation else None,
        'requested_by': approval.requested_by.get_full_name() or approval.requested_by.email if approval.requested_by else '',
        'reviewed_by': approval.reviewed_by.get_full_name() or approval.reviewed_by.email if approval.reviewed_by else '',
        'reviewed_note': approval.reviewed_note,
        'requested_at': approval.requested_at.isoformat(),
        'reviewed_at': approval.reviewed_at.isoformat() if approval.reviewed_at else None,
    }


def _supplier_payload(supplier):
    return {
        'id': supplier.id,
        'name': supplier.name,
        'contact_name': supplier.contact_name,
        'phone': supplier.phone,
        'email': supplier.email,
        'category': supplier.category,
        'is_active': supplier.is_active,
        'created_at': supplier.created_at.isoformat(),
    }


def _purchase_order_payload(order):
    return {
        'id': order.id,
        'supplier': {
            'id': order.supplier.id,
            'name': order.supplier.name,
        },
        'order_number': order.order_number,
        'status': order.status,
        'status_label': order.get_status_display(),
        'expected_date': order.expected_date.isoformat() if order.expected_date else '',
        'total_amount': float(order.total_amount),
        'currency': order.currency,
        'note': order.note,
        'created_by': order.created_by.get_full_name() or order.created_by.email if order.created_by else '',
        'created_at': order.created_at.isoformat(),
        'received_at': order.received_at.isoformat() if order.received_at else None,
    }


def _client_ip(request):
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


def _write_audit(establishment, user, action, object_type, summary, object_id='', old_value=None, new_value=None, request=None):
    return AuditLog.objects.create(
        establishment=establishment,
        user=user if user and user.is_authenticated else None,
        action=action,
        object_type=object_type,
        object_id=str(object_id or ''),
        summary=summary[:240],
        old_value=old_value,
        new_value=new_value,
        ip_address=_client_ip(request) if request else None,
    )


def _notify(establishment, title, message, notification_type=Notification.NotificationType.SYSTEM, priority=Notification.Priority.NORMAL, recipient=None):
    return Notification.objects.create(
        establishment=establishment,
        recipient=recipient,
        notification_type=notification_type,
        priority=priority,
        title=title[:140],
        message=message[:280],
    )


def _pos_order_item_payload(item):
    return {
        'id': item.id,
        'product_id': item.product_id,
        'product_name': item.product_name,
        'service': item.service,
        'service_label': item.get_service_display(),
        'quantity': float(item.quantity),
        'unit_price': float(item.unit_price),
        'line_total': float(item.line_total),
    }


def _pos_order_payload(order):
    return {
        'id': order.id,
        'order_number': order.order_number,
        'service': order.service,
        'service_label': order.get_service_display(),
        'customer_type': order.customer_type,
        'customer_type_label': order.get_customer_type_display(),
        'payment_method': order.payment_method,
        'payment_method_label': order.get_payment_method_display(),
        'status': order.status,
        'status_label': order.get_status_display(),
        'reservation_id': order.reservation_id,
        'room': {
            'id': order.room.id,
            'number': order.room.number,
        } if order.room else None,
        'total_amount': float(order.total_amount),
        'currency': order.currency,
        'note': order.note,
        'created_by': order.created_by.get_full_name() or order.created_by.email if order.created_by else '',
        'created_at': order.created_at.isoformat(),
        'items': [_pos_order_item_payload(item) for item in order.items.all()],
    }


def _pos_order_number(establishment):
    prefix = timezone.localdate().strftime('POS-%Y%m%d')
    count = establishment.pos_orders.filter(order_number__startswith=prefix).count() + 1
    return f'{prefix}-{count:04d}'


def _purchase_order_number(establishment):
    prefix = timezone.localdate().strftime('PO-%Y%m%d')
    count = establishment.purchase_orders.filter(order_number__startswith=prefix).count() + 1
    return f'{prefix}-{count:04d}'


def _cash_closure_payload(closure):
    return {
        'id': closure.id,
        'period_label': closure.period_label,
        'theoretical_amount': float(closure.theoretical_amount),
        'actual_amount': float(closure.actual_amount),
        'difference_amount': float(closure.difference_amount),
        'currency': closure.currency,
        'journal': closure.journal,
        'validated_by': closure.validated_by.get_full_name() or closure.validated_by.email if closure.validated_by else '',
        'created_at': closure.created_at.isoformat(),
    }


def _cash_summary(establishment):
    paid_orders = establishment.pos_orders.filter(status=PosOrder.Status.PAID)
    pos_by_method = {
        method: _money(paid_orders.filter(payment_method=method).aggregate(total=Sum('total_amount'))['total'])
        for method in [
            PosOrder.PaymentMethod.CASH,
            PosOrder.PaymentMethod.CARD,
            PosOrder.PaymentMethod.MPESA,
            PosOrder.PaymentMethod.ORANGE_MONEY,
            PosOrder.PaymentMethod.AIRTEL_MONEY,
        ]
    }
    room_charge_total = _money(establishment.pos_orders.filter(status=PosOrder.Status.ROOM_CHARGED).aggregate(total=Sum('total_amount'))['total'])
    deposits = _money(establishment.reservations.aggregate(total=Sum('deposit'))['total'])
    folio_payments = _money(
        establishment.reservations.filter(folio_charges__service=FolioCharge.Service.PAYMENT).aggregate(total=Sum('folio_charges__amount'))['total']
    )
    pos_paid_total = sum(pos_by_method.values(), Decimal('0'))
    theoretical_total = pos_paid_total + deposits + folio_payments
    return {
        'pos_by_method': {method: float(amount) for method, amount in pos_by_method.items()},
        'pos_paid_total': float(pos_paid_total),
        'room_charge_total': float(room_charge_total),
        'deposits': float(deposits),
        'folio_payments': float(folio_payments),
        'theoretical_total': float(theoretical_total),
    }


def _management_summary(establishment):
    reservations = establishment.reservations.select_related('guest', 'room', 'room__category').prefetch_related('folio_charges')
    accommodation_total = Decimal('0')
    deposit_total = Decimal('0')
    balance_total = Decimal('0')
    active_balance = Decimal('0')
    for reservation in reservations:
        folio = _folio_summary(reservation)
        accommodation_total += Decimal(str(folio['accommodation_total']))
        deposit_total += Decimal(str(folio['deposit']))
        balance_total += Decimal(str(folio['balance']))
        if reservation.status == Reservation.ReservationStatus.CHECKED_IN:
            active_balance += Decimal(str(folio['balance']))

    service_totals = {
        service: _money(establishment.reservations.filter(folio_charges__service=service).aggregate(total=Sum('folio_charges__amount'))['total'])
        for service in [FolioCharge.Service.RESTAURANT, FolioCharge.Service.BAR, FolioCharge.Service.LAUNDRY, FolioCharge.Service.PAYMENT]
    }
    gross_total = accommodation_total + service_totals[FolioCharge.Service.RESTAURANT] + service_totals[FolioCharge.Service.BAR] + service_totals[FolioCharge.Service.LAUNDRY]
    taxable_total = gross_total * Decimal(str(establishment.tax_rate)) / Decimal('100')
    stock_products = establishment.stock_products.all()
    return {
        'finance': {
            'accommodation_revenue': float(accommodation_total),
            'restaurant_revenue': float(service_totals[FolioCharge.Service.RESTAURANT]),
            'bar_revenue': float(service_totals[FolioCharge.Service.BAR]),
            'laundry_revenue': float(service_totals[FolioCharge.Service.LAUNDRY]),
            'payments': float(service_totals[FolioCharge.Service.PAYMENT] + deposit_total),
            'gross_revenue': float(gross_total),
            'tax_amount': float(taxable_total.quantize(Decimal('0.01'))),
            'open_balance': float(active_balance),
            'total_balance': float(balance_total),
            'cash': _cash_summary(establishment),
        },
        'reservations': {
            'total': reservations.count(),
            'active': reservations.exclude(status__in=[Reservation.ReservationStatus.CHECKED_OUT, Reservation.ReservationStatus.CANCELED]).count(),
            'checked_in': reservations.filter(status=Reservation.ReservationStatus.CHECKED_IN).count(),
            'checked_out': reservations.filter(status=Reservation.ReservationStatus.CHECKED_OUT).count(),
            'canceled': reservations.filter(status=Reservation.ReservationStatus.CANCELED).count(),
            'ota': reservations.filter(source=Reservation.ReservationSource.OTA).count(),
            'website': reservations.filter(source=Reservation.ReservationSource.WEBSITE).count(),
        },
        'stock': {
            'products': stock_products.count(),
            'critical': stock_products.filter(quantity__lte=F('min_threshold')).count(),
            'movements': StockMovement.objects.filter(product__establishment=establishment).count(),
        },
        'maintenance': {
            'open': establishment.maintenance_tickets.exclude(status=MaintenanceTicket.Status.RESOLVED).count(),
            'urgent': establishment.maintenance_tickets.exclude(status=MaintenanceTicket.Status.RESOLVED).filter(priority=MaintenanceTicket.Priority.URGENT).count(),
            'resolved': establishment.maintenance_tickets.filter(status=MaintenanceTicket.Status.RESOLVED).count(),
        },
    }


def _current_staff(request):
    if not request.user.is_authenticated:
        return None
    try:
        return request.user.hotel_staff
    except StaffMember.DoesNotExist:
        return None


def health(request):
    return JsonResponse({'status': 'ok', 'product': 'Digit.Hotels by Chrismaz'})


def _compact_slug(name):
    return re.sub(r'[^a-z0-9]', '', slugify(name).lower()) or 'hotel'


def _scoped_username(establishment_slug, email):
    scoped = f'{establishment_slug}:{email}'
    if len(scoped) <= 150:
        return scoped
    digest = hashlib.sha256(scoped.encode('utf-8')).hexdigest()[:32]
    return f'{establishment_slug[:80]}:{digest}'


def _staff_email_exists(establishment, email):
    return establishment.staff_members.filter(user__email=email).exists()


@csrf_exempt
@require_http_methods(['POST'])
def register_establishment(request):
    data = _payload(request)
    name = (data.get('name') or '').strip()
    manager_name = (data.get('manager_name') or '').strip()
    manager_email = (data.get('manager_email') or '').strip().lower()
    password = data.get('password') or ''
    if not name:
        return JsonResponse({'error': "Le nom de l'hôtel est obligatoire."}, status=400)
    if not manager_name:
        return JsonResponse({'error': 'Le nom du manager est obligatoire.'}, status=400)
    if not manager_email:
        return JsonResponse({'error': "L'email du manager est obligatoire."}, status=400)
    if len(password) < 8:
        return JsonResponse({'error': 'Le mot de passe doit contenir au moins 8 caracteres.'}, status=400)

    base_slug = _compact_slug(name)
    slug = base_slug
    index = 2
    while Establishment.objects.filter(slug=slug).exists():
        slug = f'{base_slug}{index}'
        index += 1

    with transaction.atomic():
        establishment = Establishment.objects.create(
            name=name,
            slug=slug,
            city=(data.get('city') or '').strip(),
            phone=(data.get('phone') or '').strip(),
            email=(data.get('email') or '').strip(),
            is_public=bool(data.get('is_public')),
        )
        first_name, _, last_name = manager_name.partition(' ')
        manager = User.objects.create_user(
            username=_scoped_username(establishment.slug, manager_email),
            email=manager_email,
            password=password,
            first_name=first_name,
            last_name=last_name,
        )
        staff = StaffMember.objects.create(
            establishment=establishment,
            user=manager,
            role=StaffMember.Role.MANAGER,
        )
        login(request, manager)

    return JsonResponse(
        {
            'id': establishment.id,
            'name': establishment.name,
            'slug': establishment.slug,
            'subscription_status': establishment.subscription_status,
            'room_stats': _room_stats(establishment),
            'manager_configured': True,
            'is_public': establishment.is_public,
            'staff': _staff_payload(staff),
        },
        status=201,
    )


@csrf_exempt
@require_http_methods(['POST'])
def create_establishment_manager(request, slug):
    data = _payload(request)
    establishment = get_object_or_404(Establishment, slug=slug)
    manager_name = (data.get('name') or '').strip()
    manager_email = (data.get('email') or '').strip().lower()
    password = data.get('password') or ''

    if establishment.staff_members.filter(role=StaffMember.Role.MANAGER).exists():
        return JsonResponse({'error': 'Le Manager de cet hotel existe deja.'}, status=409)
    if not manager_name:
        return JsonResponse({'error': 'Le nom du manager est obligatoire.'}, status=400)
    if not manager_email:
        return JsonResponse({'error': "L'email du manager est obligatoire."}, status=400)
    if len(password) < 8:
        return JsonResponse({'error': 'Le mot de passe doit contenir au moins 8 caracteres.'}, status=400)
    if _staff_email_exists(establishment, manager_email):
        return JsonResponse({'error': 'Cet email est deja utilise.'}, status=409)

    first_name, _, last_name = manager_name.partition(' ')
    manager = User.objects.create_user(
        username=_scoped_username(establishment.slug, manager_email),
        email=manager_email,
        password=password,
        first_name=first_name,
        last_name=last_name,
    )
    staff = StaffMember.objects.create(
        establishment=establishment,
        user=manager,
        role=StaffMember.Role.MANAGER,
    )
    login(request, manager)

    return JsonResponse({'staff': _staff_payload(staff)}, status=201)


@csrf_exempt
@require_http_methods(['POST'])
def login_staff(request):
    data = _payload(request)
    identifier = (data.get('email') or data.get('identifier') or '').strip().lower()
    password = data.get('password') or ''
    hotel_slug = (data.get('hotel_slug') or '').strip()

    user = None
    if hotel_slug and identifier:
        matched_staff = None
        staff_matches = StaffMember.objects.select_related('user', 'establishment').filter(
            establishment__slug=hotel_slug,
        )
        for staff_match in staff_matches:
            full_name = (staff_match.user.get_full_name() or '').strip().lower()
            if identifier in {full_name, staff_match.user.email.lower(), staff_match.user.username.lower()}:
                matched_staff = staff_match
                break
        if matched_staff is None:
            return JsonResponse({'error': "Cet utilisateur n'existe pas dans cet hotel."}, status=401)
        if not matched_staff.user.check_password(password):
            return JsonResponse({'error': 'Mot de passe incorrect pour cet utilisateur.'}, status=401)
        user = matched_staff.user
    else:
        user = authenticate(request, username=identifier, password=password)
        if user is None and identifier:
            staff_matches = list(StaffMember.objects.select_related('user', 'establishment').filter(user__email=identifier))
            valid_matches = [staff_match for staff_match in staff_matches if staff_match.user.check_password(password)]
            if len(valid_matches) == 1:
                user = valid_matches[0].user
            elif len(staff_matches) > 1:
                return JsonResponse({'error': "Precisez l'URL de l'hotel pour cet utilisateur."}, status=401)

    if user is None:
        return JsonResponse({'error': 'Identifiants invalides.'}, status=401)

    try:
        staff = user.hotel_staff
    except StaffMember.DoesNotExist:
        return JsonResponse({'error': 'Aucun profil hotelier associe a ce compte.'}, status=403)

    if not staff.is_active:
        return JsonResponse({'error': 'Ce compte est desactive.'}, status=403)
    if hotel_slug and staff.establishment.slug != hotel_slug:
        return JsonResponse({'error': "Ce compte n'appartient pas a cet hotel."}, status=403)

    login(request, user)
    _write_audit(staff.establishment, user, AuditLog.Action.LOGIN, 'StaffMember', 'Connexion a l espace hotel', staff.id, request=request)
    return JsonResponse({'staff': _staff_payload(staff)})


@csrf_exempt
@require_http_methods(['POST'])
def logout_staff(request):
    current_staff = _current_staff(request)
    if current_staff:
        _write_audit(current_staff.establishment, request.user, AuditLog.Action.LOGOUT, 'StaffMember', 'Deconnexion de l espace hotel', current_staff.id, request=request)
    logout(request)
    return JsonResponse({'status': 'signed_out'})


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def room_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)

    if request.method == 'GET':
        rooms = current_staff.establishment.rooms.select_related('category')
        return JsonResponse(
            {
                'rooms': [
                    {
                        'id': room.id,
                        'number': room.number,
                        'category': room.category.name,
                        'nightly_rate': float(room.category.nightly_rate),
                        'currency': room.category.currency,
                        'status': room.status,
                        'housekeeping_status': room.housekeeping_status,
                    }
                    for room in rooms
                ]
            }
        )

    if current_staff.role != StaffMember.Role.MANAGER:
        return JsonResponse({'error': 'Acces reserve au Manager / Directeur.'}, status=403)

    data = _payload(request)
    number = (data.get('number') or '').strip()
    category_name = (data.get('category') or '').strip()
    nightly_rate = data.get('nightly_rate')
    currency = (data.get('currency') or current_staff.establishment.default_currency).strip().upper()

    if not number:
        return JsonResponse({'error': 'Le numero de chambre est obligatoire.'}, status=400)
    if not category_name:
        return JsonResponse({'error': 'La categorie de chambre est obligatoire.'}, status=400)
    if current_staff.establishment.rooms.filter(number=number).exists():
        return JsonResponse({'error': 'Ce numero de chambre existe deja dans cet hotel.'}, status=409)
    try:
        nightly_rate = float(nightly_rate)
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Le tarif de nuit est obligatoire.'}, status=400)
    if nightly_rate < 0:
        return JsonResponse({'error': 'Le tarif de nuit doit etre positif.'}, status=400)
    if len(currency) != 3:
        return JsonResponse({'error': 'La devise doit contenir 3 lettres.'}, status=400)

    category, _ = RoomCategory.objects.get_or_create(
        establishment=current_staff.establishment,
        name=category_name,
        defaults={'nightly_rate': nightly_rate, 'currency': currency},
    )
    room = Room.objects.create(
        establishment=current_staff.establishment,
        category=category,
        number=number,
    )

    return JsonResponse(
        {
            'room': {
                'id': room.id,
                'number': room.number,
                'category': room.category.name,
                'nightly_rate': float(room.category.nightly_rate),
                'currency': room.category.currency,
                'status': room.status,
                'housekeeping_status': room.housekeeping_status,
            }
        },
        status=201,
    )


@csrf_exempt
@require_http_methods(['PATCH'])
def room_housekeeping_status(request, room_id):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Housekeeping' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Acces reserve au Housekeeping ou a la Direction.'}, status=403)

    room = get_object_or_404(
        current_staff.establishment.rooms.select_related('category'),
        id=room_id,
    )
    data = _payload(request)
    action = (data.get('action') or '').strip()
    manual_status = (data.get('manual_status') or '').strip()
    note = (data.get('note') or '').strip()

    if action == 'start_cleaning':
        if room.status == Room.RoomStatus.OCCUPIED:
            return JsonResponse({'error': 'Impossible de nettoyer une chambre occupee.'}, status=409)
        room.status = Room.RoomStatus.CLEANING
        room.housekeeping_status = Room.HousekeepingStatus.IN_PROGRESS
    elif action == 'mark_clean':
        if room.housekeeping_status != Room.HousekeepingStatus.IN_PROGRESS:
            return JsonResponse({'error': 'La chambre doit etre en cours de nettoyage.'}, status=409)
        room.status = Room.RoomStatus.CLEANING
        room.housekeeping_status = Room.HousekeepingStatus.CLEAN
    elif action == 'inspect':
        if room.housekeeping_status != Room.HousekeepingStatus.CLEAN:
            return JsonResponse({'error': 'La chambre doit etre marquee propre avant inspection.'}, status=409)
        room.status = Room.RoomStatus.AVAILABLE
        room.housekeeping_status = Room.HousekeepingStatus.INSPECTED
    elif action == 'mark_dirty':
        if room.status == Room.RoomStatus.OCCUPIED:
            return JsonResponse({'error': 'Impossible de marquer sale une chambre occupee.'}, status=409)
        room.status = Room.RoomStatus.CLEANING
        room.housekeeping_status = Room.HousekeepingStatus.DIRTY
    else:
        return JsonResponse({'error': 'Action housekeeping invalide.'}, status=400)

    room.save(update_fields=['status', 'housekeeping_status'])
    assignment = room.assignments.exclude(status__in=[RoomAssignment.Status.DONE, RoomAssignment.Status.CANCELED]).first()
    if assignment:
        if action == 'start_cleaning':
            assignment.status = RoomAssignment.Status.IN_PROGRESS
            assignment.started_at = assignment.started_at or timezone.now()
            assignment.save(update_fields=['status', 'started_at'])
        elif action == 'inspect':
            assignment.status = RoomAssignment.Status.DONE
            assignment.completed_at = timezone.now()
            assignment.save(update_fields=['status', 'completed_at'])
    log = HousekeepingLog.objects.create(
        establishment=current_staff.establishment,
        room=room,
        action=action,
        room_status=room.status,
        housekeeping_status=room.housekeeping_status,
        manual_status=manual_status,
        note=note,
        created_by=request.user,
    )
    _write_audit(
        current_staff.establishment,
        request.user,
        AuditLog.Action.HOUSEKEEPING,
        'Room',
        f'Housekeeping chambre {room.number}: {log.get_action_display()}',
        room.id,
        new_value={'status': room.status, 'housekeeping_status': room.housekeeping_status, 'note': note},
        request=request,
    )
    return JsonResponse(
        {
            'room': {
                'id': room.id,
                'number': room.number,
                'category': room.category.name,
                'nightly_rate': float(room.category.nightly_rate),
                'currency': room.category.currency,
                'status': room.status,
                'housekeeping_status': room.housekeeping_status,
            },
            'assignment': _assignment_payload(assignment) if assignment else None,
            'log': _housekeeping_log_payload(log),
            'logs': [_housekeeping_log_payload(entry) for entry in room.housekeeping_logs.select_related('room', 'created_by')[:8]],
            'room_stats': _room_stats(current_staff.establishment),
        }
    )


@csrf_exempt
@require_http_methods(['GET', 'POST', 'PATCH'])
def housekeeping_assignment_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Housekeeping' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Acces reserve au Housekeeping ou a la Direction.'}, status=403)

    establishment = current_staff.establishment
    if request.method == 'GET':
        assignments = establishment.room_assignments.select_related('room', 'room__category', 'assigned_to', 'assigned_to__user')[:80]
        team = establishment.staff_members.select_related('user').filter(role__in=[StaffMember.Role.HOUSEKEEPING, StaffMember.Role.MANAGER], is_active=True)
        return JsonResponse({
            'assignments': [_assignment_payload(assignment) for assignment in assignments],
            'housekeeping_team': [_staff_payload(staff) for staff in team],
        })

    data = _payload(request)
    if request.method == 'PATCH':
        try:
            assignment = establishment.room_assignments.select_related('room', 'room__category', 'assigned_to', 'assigned_to__user').get(id=data.get('assignment_id'))
        except (RoomAssignment.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Affectation introuvable.'}, status=404)
        status = data.get('status') or assignment.status
        if status not in RoomAssignment.Status.values:
            return JsonResponse({'error': 'Statut affectation invalide.'}, status=400)
        assignment.status = status
        if status == RoomAssignment.Status.IN_PROGRESS and assignment.started_at is None:
            assignment.started_at = timezone.now()
        if status == RoomAssignment.Status.DONE:
            assignment.completed_at = timezone.now()
        assignment.save(update_fields=['status', 'started_at', 'completed_at'])
        _write_audit(establishment, request.user, AuditLog.Action.HOUSEKEEPING, 'RoomAssignment', f'Affectation chambre {assignment.room.number}: {assignment.get_status_display()}', assignment.id, request=request)
        return JsonResponse({'assignment': _assignment_payload(assignment)})

    try:
        room = establishment.rooms.select_related('category').get(id=data.get('room_id'))
    except (Room.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'error': 'Chambre invalide pour cet hotel.'}, status=400)
    assigned_to = None
    if data.get('assigned_to_id'):
        try:
            assigned_to = establishment.staff_members.select_related('user').get(id=data.get('assigned_to_id'), is_active=True)
        except (StaffMember.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Employe housekeeping invalide.'}, status=400)
    priority = data.get('priority') or RoomAssignment.Priority.NORMAL
    if priority not in RoomAssignment.Priority.values:
        return JsonResponse({'error': 'Priorite affectation invalide.'}, status=400)
    assignment = RoomAssignment.objects.create(
        establishment=establishment,
        room=room,
        assigned_to=assigned_to,
        priority=priority,
        note=(data.get('note') or '').strip(),
        created_by=request.user,
    )
    _write_audit(establishment, request.user, AuditLog.Action.HOUSEKEEPING, 'RoomAssignment', f'Affectation creee pour chambre {room.number}', assignment.id, request=request)
    if assigned_to:
        _notify(
            establishment,
            f'Chambre {room.number} assignee',
            assignment.note or 'Nouvelle chambre a traiter.',
            Notification.NotificationType.HOUSEKEEPING,
            Notification.Priority.HIGH if priority in [RoomAssignment.Priority.HIGH, RoomAssignment.Priority.URGENT] else Notification.Priority.NORMAL,
            assigned_to.user,
        )
    return JsonResponse({'assignment': _assignment_payload(assignment)}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def housekeeping_checklist_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Housekeeping' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Acces reserve au Housekeeping ou a la Direction.'}, status=403)

    establishment = current_staff.establishment
    if request.method == 'GET':
        checklists = establishment.housekeeping_checklists.select_related('room', 'validated_by')[:50]
        return JsonResponse({'checklists': [_checklist_payload(checklist) for checklist in checklists]})

    data = _payload(request)
    try:
        room = establishment.rooms.get(id=data.get('room_id'))
    except (Room.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'error': 'Chambre invalide pour cet hotel.'}, status=400)
    assignment = None
    if data.get('assignment_id'):
        try:
            assignment = establishment.room_assignments.get(id=data.get('assignment_id'), room=room)
        except (RoomAssignment.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Affectation invalide pour cette chambre.'}, status=400)
    checklist = HousekeepingChecklist.objects.create(
        establishment=establishment,
        room=room,
        assignment=assignment,
        linen_ok=bool(data.get('linen_ok')),
        bathroom_ok=bool(data.get('bathroom_ok')),
        minibar_ok=bool(data.get('minibar_ok')),
        equipment_ok=bool(data.get('equipment_ok')),
        security_ok=bool(data.get('security_ok')),
        note=(data.get('note') or '').strip(),
        validated_by=request.user,
    )
    if assignment and checklist.score == 5:
        assignment.status = RoomAssignment.Status.DONE
        assignment.completed_at = timezone.now()
        assignment.save(update_fields=['status', 'completed_at'])
    _write_audit(establishment, request.user, AuditLog.Action.HOUSEKEEPING, 'HousekeepingChecklist', f'Checklist chambre {room.number}: {checklist.score}/5', checklist.id, request=request)
    return JsonResponse({'checklist': _checklist_payload(checklist), 'assignment': _assignment_payload(assignment) if assignment else None}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def reservation_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reservations' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Acces reserve a la Reception ou a la Direction.'}, status=403)

    if request.method == 'GET':
        reservations = current_staff.establishment.reservations.select_related('guest', 'room', 'room__category')
        return JsonResponse({'reservations': [_reservation_payload(reservation) for reservation in reservations]})

    data = _payload(request)
    guest_name = (data.get('guest_name') or '').strip()
    guest_phone = (data.get('guest_phone') or '').strip()
    guest_email = (data.get('guest_email') or '').strip().lower()
    room_id = data.get('room_id')
    arrival_date = data.get('arrival_date')
    departure_date = data.get('departure_date')
    deposit = data.get('deposit') or 0
    negotiated_rate = data.get('negotiated_rate')
    discount = data.get('discount') or 0
    source = data.get('source') or Reservation.ReservationSource.WALK_IN

    if not guest_name:
        return JsonResponse({'error': 'Le nom du client est obligatoire.'}, status=400)
    if source not in Reservation.ReservationSource.values:
        return JsonResponse({'error': 'Source de reservation invalide.'}, status=400)

    try:
        room = current_staff.establishment.rooms.get(id=room_id)
    except (Room.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'error': 'Chambre invalide pour cet hotel.'}, status=400)
    if room.status not in {Room.RoomStatus.AVAILABLE, Room.RoomStatus.CLEANING}:
        return JsonResponse({'error': 'Cette chambre n est pas disponible.'}, status=409)

    try:
        arrival = date.fromisoformat(arrival_date)
        departure = date.fromisoformat(departure_date)
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Dates de sejour invalides.'}, status=400)
    if departure <= arrival:
        return JsonResponse({'error': 'La date de depart doit etre apres la date d arrivee.'}, status=400)
    if _room_has_overlap(room, arrival, departure):
        return JsonResponse({'error': 'Cette chambre est deja reservee sur cette periode.'}, status=409)

    try:
        deposit = _money(deposit)
    except (InvalidOperation, ValueError):
        return JsonResponse({'error': 'Acompte invalide.'}, status=400)
    if deposit < 0:
        return JsonResponse({'error': 'Acompte invalide.'}, status=400)
    try:
        discount = _money(discount)
        negotiated_rate = _money(negotiated_rate) if negotiated_rate not in {None, ''} else None
    except (InvalidOperation, ValueError):
        return JsonResponse({'error': 'Tarif ou reduction invalide.'}, status=400)

    guest = Guest.objects.create(
        establishment=current_staff.establishment,
        full_name=guest_name,
        phone=guest_phone,
        email=guest_email,
    )
    reservation = Reservation.objects.create(
        establishment=current_staff.establishment,
        guest=guest,
        room=room,
        arrival_date=arrival,
        departure_date=departure,
        nightly_rate=room.category.nightly_rate,
        negotiated_rate=negotiated_rate,
        discount=discount,
        deposit=deposit,
        currency=room.category.currency,
        source=source,
        status=Reservation.ReservationStatus.CONFIRMED,
    )

    return JsonResponse({'reservation': _reservation_payload(reservation)}, status=201)


@csrf_exempt
@require_http_methods(['PATCH', 'DELETE'])
def reservation_detail(request, reservation_id):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reservations' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Acces reserve a la Reception ou a la Direction.'}, status=403)

    reservation = get_object_or_404(
        Reservation.objects.select_related('room', 'guest', 'room__category').prefetch_related('folio_charges', 'key_cards'),
        id=reservation_id,
        establishment=current_staff.establishment,
    )
    previous_room = reservation.room

    if request.method == 'DELETE':
        if reservation.status == Reservation.ReservationStatus.CHECKED_IN:
            return JsonResponse({'error': 'Impossible d annuler un sejour deja en check-in.'}, status=409)
        reservation.status = Reservation.ReservationStatus.CANCELED
        reservation.save(update_fields=['status'])
        return JsonResponse({'reservation': _reservation_payload(reservation)})

    data = _payload(request)
    guest_name = (data.get('guest_name') or reservation.guest.full_name).strip()
    guest_phone = (data.get('guest_phone') if data.get('guest_phone') is not None else reservation.guest.phone).strip()
    guest_email = (data.get('guest_email') if data.get('guest_email') is not None else reservation.guest.email).strip().lower()
    arrival_date = data.get('arrival_date') or reservation.arrival_date.isoformat()
    departure_date = data.get('departure_date') or reservation.departure_date.isoformat()
    room_id = data.get('room_id') or reservation.room.id
    negotiated_rate = data.get('negotiated_rate')
    discount = data.get('discount') if data.get('discount') is not None else reservation.discount
    deposit = data.get('deposit') if data.get('deposit') is not None else reservation.deposit
    source = data.get('source') or reservation.source
    if source not in Reservation.ReservationSource.values:
        return JsonResponse({'error': 'Source de reservation invalide.'}, status=400)

    try:
        arrival = date.fromisoformat(arrival_date)
        departure = date.fromisoformat(departure_date)
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Dates de sejour invalides.'}, status=400)
    if departure <= arrival:
        return JsonResponse({'error': 'La date de depart doit etre apres la date d arrivee.'}, status=400)
    try:
        room = current_staff.establishment.rooms.get(id=room_id)
    except (Room.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'error': 'Chambre invalide pour cet hotel.'}, status=400)
    if room.id != reservation.room_id and room.status not in {Room.RoomStatus.AVAILABLE, Room.RoomStatus.CLEANING}:
        return JsonResponse({'error': 'La nouvelle chambre n est pas disponible.'}, status=409)
    if _room_has_overlap(room, arrival, departure, exclude_id=reservation.id):
        return JsonResponse({'error': 'Cette chambre est deja reservee sur cette periode.'}, status=409)
    try:
        discount = _money(discount)
        deposit = _money(deposit)
        negotiated_rate = _money(negotiated_rate) if negotiated_rate not in {None, ''} else None
    except (InvalidOperation, ValueError):
        return JsonResponse({'error': 'Tarif ou reduction invalide.'}, status=400)
    if deposit < 0:
        return JsonResponse({'error': 'Acompte invalide.'}, status=400)

    reservation.guest.full_name = guest_name
    reservation.guest.phone = guest_phone
    reservation.guest.email = guest_email
    reservation.guest.save(update_fields=['full_name', 'phone', 'email'])
    reservation.arrival_date = arrival
    reservation.departure_date = departure
    reservation.room = room
    reservation.negotiated_rate = negotiated_rate
    reservation.discount = discount
    reservation.deposit = deposit
    reservation.source = source
    reservation.save(update_fields=['arrival_date', 'departure_date', 'room', 'negotiated_rate', 'discount', 'deposit', 'source'])
    if reservation.status == Reservation.ReservationStatus.CHECKED_IN and previous_room.id != room.id:
        previous_room.status = Room.RoomStatus.CLEANING
        previous_room.housekeeping_status = Room.HousekeepingStatus.DIRTY
        previous_room.save(update_fields=['status', 'housekeeping_status'])
        room.status = Room.RoomStatus.OCCUPIED
        room.housekeeping_status = Room.HousekeepingStatus.INSPECTED
        room.save(update_fields=['status', 'housekeeping_status'])
    return JsonResponse({'reservation': _reservation_payload(reservation)})


@csrf_exempt
@require_http_methods(['POST'])
def reservation_status(request, reservation_id):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reception' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Acces reserve a la Reception ou a la Direction.'}, status=403)

    reservation = get_object_or_404(
        Reservation.objects.select_related('room', 'guest', 'room__category'),
        id=reservation_id,
        establishment=current_staff.establishment,
    )
    action = (_payload(request).get('action') or '').strip()

    if action == 'confirm':
        if reservation.status != Reservation.ReservationStatus.PENDING:
            return JsonResponse({'error': 'Seules les reservations en attente peuvent etre confirmees.'}, status=409)
        reservation.status = Reservation.ReservationStatus.CONFIRMED
        reservation.save(update_fields=['status'])
        return JsonResponse({'reservation': _reservation_payload(reservation), 'room_stats': _room_stats(current_staff.establishment)})

    if action == 'check_in':
        if reservation.status not in {Reservation.ReservationStatus.CONFIRMED, Reservation.ReservationStatus.PENDING}:
            return JsonResponse({'error': 'Cette reservation ne peut pas passer en check-in.'}, status=409)
        if reservation.room.status != Room.RoomStatus.AVAILABLE:
            return JsonResponse({'error': 'La chambre n est pas disponible.'}, status=409)
        reservation.status = Reservation.ReservationStatus.CHECKED_IN
        reservation.room.status = Room.RoomStatus.OCCUPIED
        reservation.room.housekeeping_status = Room.HousekeepingStatus.INSPECTED
        reservation.room.save(update_fields=['status', 'housekeeping_status'])
        reservation.save(update_fields=['status'])
        return JsonResponse({'reservation': _reservation_payload(reservation), 'room_stats': _room_stats(current_staff.establishment)})

    if action == 'check_out':
        if reservation.status != Reservation.ReservationStatus.CHECKED_IN:
            return JsonResponse({'error': 'Cette reservation n est pas en sejour.'}, status=409)
        if _folio_summary(reservation)['balance'] > 0 and current_staff.role != StaffMember.Role.MANAGER:
            return JsonResponse({'error': 'Le solde doit etre encaisse avant le check-out.'}, status=409)
        reservation.status = Reservation.ReservationStatus.CHECKED_OUT
        reservation.room.status = Room.RoomStatus.CLEANING
        reservation.room.housekeeping_status = Room.HousekeepingStatus.DIRTY
        reservation.room.save(update_fields=['status', 'housekeeping_status'])
        reservation.save(update_fields=['status'])
        reservation.key_cards.filter(status=KeyCard.CardStatus.ACTIVE).update(status=KeyCard.CardStatus.DISABLED)
        return JsonResponse({'reservation': _reservation_payload(reservation), 'room_stats': _room_stats(current_staff.establishment)})

    return JsonResponse({'error': 'Action reservation invalide.'}, status=400)


@csrf_exempt
@require_http_methods(['POST'])
def folio_charge_collection(request, reservation_id):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reception' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Acces reserve a la Reception ou a la Direction.'}, status=403)

    reservation = get_object_or_404(
        Reservation.objects.select_related('room', 'guest', 'room__category').prefetch_related('folio_charges', 'key_cards'),
        id=reservation_id,
        establishment=current_staff.establishment,
    )
    data = _payload(request)
    service = data.get('service')
    description = (data.get('description') or '').strip()
    amount = data.get('amount')

    if service not in FolioCharge.Service.values:
        return JsonResponse({'error': 'Service folio invalide.'}, status=400)
    if not description:
        return JsonResponse({'error': 'Description obligatoire.'}, status=400)
    try:
        amount = _money(amount)
    except (InvalidOperation, ValueError):
        return JsonResponse({'error': 'Montant invalide.'}, status=400)
    if amount <= 0:
        return JsonResponse({'error': 'Montant invalide.'}, status=400)

    FolioCharge.objects.create(
        reservation=reservation,
        service=service,
        description=description,
        amount=amount,
        currency=reservation.currency,
    )
    reservation.refresh_from_db()
    return JsonResponse({'reservation': _reservation_payload(reservation)}, status=201)


@csrf_exempt
@require_http_methods(['POST'])
def key_card_collection(request, reservation_id):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reception' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Acces reserve a la Reception ou a la Direction.'}, status=403)

    reservation = get_object_or_404(
        Reservation.objects.select_related('room', 'guest', 'room__category').prefetch_related('folio_charges', 'key_cards'),
        id=reservation_id,
        establishment=current_staff.establishment,
    )
    if reservation.status != Reservation.ReservationStatus.CHECKED_IN:
        return JsonResponse({'error': 'La carte RFID se cree apres check-in.'}, status=409)

    data = _payload(request)
    card_uid = (data.get('card_uid') or '').strip()
    master_flag = bool(data.get('master_flag'))
    if not card_uid:
        return JsonResponse({'error': 'Identifiant carte obligatoire.'}, status=400)

    valid_until_date = max(reservation.departure_date, timezone.localdate())
    card = KeyCard.objects.create(
        reservation=reservation,
        card_uid=card_uid,
        valid_from=timezone.now(),
        valid_until=timezone.make_aware(
            datetime.combine(valid_until_date, time.max)
        ),
        master_flag=master_flag,
    )
    reservation.refresh_from_db()
    return JsonResponse({'card_id': card.id, 'reservation': _reservation_payload(reservation)}, status=201)


@csrf_exempt
@require_http_methods(['POST'])
def key_card_disable(request, card_id):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reception' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Acces reserve a la Reception ou a la Direction.'}, status=403)

    card = get_object_or_404(
        KeyCard.objects.select_related('reservation', 'reservation__establishment'),
        id=card_id,
        reservation__establishment=current_staff.establishment,
    )
    card.status = KeyCard.CardStatus.DISABLED
    card.save(update_fields=['status'])
    reservation = Reservation.objects.select_related('room', 'guest', 'room__category').prefetch_related('folio_charges', 'key_cards').get(id=card.reservation_id)
    return JsonResponse({'reservation': _reservation_payload(reservation)})


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def channel_manager_sync(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reception' not in ROLE_MODULES.get(current_staff.role, []) and current_staff.role != StaffMember.Role.MANAGER:
        return JsonResponse({'error': 'Acces reserve a la Reception ou a la Direction.'}, status=403)

    establishment = current_staff.establishment
    if request.method == 'POST':
        categories = establishment.room_categories.count()
        external_reservations = establishment.reservations.filter(source__in=[
            Reservation.ReservationSource.WEBSITE,
            Reservation.ReservationSource.OTA,
        ]).exclude(status__in=[
            Reservation.ReservationStatus.CHECKED_OUT,
            Reservation.ReservationStatus.CANCELED,
        ]).count()
        log = ChannelSyncLog.objects.create(
            establishment=establishment,
            available_rooms=establishment.rooms.filter(status=Room.RoomStatus.AVAILABLE).count(),
            external_reservations=external_reservations,
            published_rates=categories,
            message='Disponibilites et tarifs recalcules localement.',
        )
    else:
        log = establishment.channel_sync_logs.first()

    return JsonResponse(
        {
            'sync': {
                'provider': log.provider if log else 'Local Channel Manager',
                'status': log.status if log else 'ready',
                'available_rooms': log.available_rooms if log else establishment.rooms.filter(status=Room.RoomStatus.AVAILABLE).count(),
                'external_reservations': log.external_reservations if log else 0,
                'published_rates': log.published_rates if log else establishment.room_categories.count(),
                'message': log.message if log else 'Aucune synchronisation lancee.',
                'last_sync': log.created_at.isoformat() if log else None,
            }
        }
    )


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def staff_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)

    if request.method == 'GET':
        staff_members = current_staff.establishment.staff_members.select_related('user')
        return JsonResponse({'staff': [_staff_payload(staff) for staff in staff_members]})

    if current_staff.role != StaffMember.Role.MANAGER:
        return JsonResponse({'error': 'Acces reserve au Manager / Directeur.'}, status=403)

    data = _payload(request)
    full_name = (data.get('name') or '').strip()
    email = (data.get('email') or '').strip().lower()
    password = data.get('password') or ''
    role = data.get('role')

    if role not in StaffMember.Role.values:
        return JsonResponse({'error': 'Role invalide.'}, status=400)
    if not full_name:
        return JsonResponse({'error': 'Le nom du personnel est obligatoire.'}, status=400)
    if not email:
        return JsonResponse({'error': "L'email du personnel est obligatoire."}, status=400)
    if len(password) < 8:
        return JsonResponse({'error': 'Le mot de passe doit contenir au moins 8 caracteres.'}, status=400)
    if _staff_email_exists(current_staff.establishment, email):
        return JsonResponse({'error': 'Cet email est deja utilise.'}, status=409)

    first_name, _, last_name = full_name.partition(' ')
    user = User.objects.create_user(
        username=_scoped_username(current_staff.establishment.slug, email),
        email=email,
        password=password,
        first_name=first_name,
        last_name=last_name,
    )
    staff = StaffMember.objects.create(
        establishment=current_staff.establishment,
        user=user,
        role=role,
    )

    return JsonResponse({'staff': _staff_payload(staff)}, status=201)


@csrf_exempt
@require_http_methods(['GET'])
def management_dashboard(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if current_staff.role not in {StaffMember.Role.MANAGER, StaffMember.Role.ACCOUNTANT}:
        return JsonResponse({'error': 'Acces reserve au Manager / Directeur ou au Comptable.'}, status=403)

    establishment = current_staff.establishment
    products = establishment.stock_products.all()
    tickets = establishment.maintenance_tickets.select_related('room')
    movements = StockMovement.objects.select_related('product').filter(product__establishment=establishment)[:12]
    housekeeping_logs = establishment.housekeeping_logs.select_related('room', 'created_by')[:20]
    assignments = establishment.room_assignments.select_related('room', 'room__category', 'assigned_to', 'assigned_to__user')[:30]
    checklists = establishment.housekeeping_checklists.select_related('room', 'validated_by')[:20]
    audit_logs = establishment.audit_logs.select_related('user')[:20]
    notifications = establishment.notifications.filter(Q(recipient=request.user) | Q(recipient__isnull=True))[:20]
    approvals = establishment.manager_approvals.select_related('reservation', 'reservation__guest', 'reservation__room', 'requested_by', 'reviewed_by')[:30]
    suppliers = establishment.suppliers.all()
    purchase_orders = establishment.purchase_orders.select_related('supplier', 'created_by')[:30]
    pos_orders = establishment.pos_orders.select_related('room', 'reservation', 'created_by').prefetch_related('items', 'items__product')[:20]
    cash_closures = establishment.cash_closures.select_related('validated_by')[:12]
    return JsonResponse(
        {
            'summary': _management_summary(establishment),
            'products': [_stock_product_payload(product) for product in products],
            'critical_products': [_stock_product_payload(product) for product in products.filter(quantity__lte=F('min_threshold'))],
            'movements': [_stock_movement_payload(movement) for movement in movements],
            'maintenance_tickets': [_maintenance_ticket_payload(ticket) for ticket in tickets],
            'housekeeping_logs': [_housekeeping_log_payload(log) for log in housekeeping_logs],
            'room_assignments': [_assignment_payload(assignment) for assignment in assignments],
            'housekeeping_checklists': [_checklist_payload(checklist) for checklist in checklists],
            'audit_logs': [_audit_payload(log) for log in audit_logs],
            'notifications': [_notification_payload(notification) for notification in notifications],
            'unread_notifications': establishment.notifications.filter(Q(recipient=request.user) | Q(recipient__isnull=True), is_read=False).count(),
            'manager_approvals': [_approval_payload(approval) for approval in approvals],
            'suppliers': [_supplier_payload(supplier) for supplier in suppliers],
            'purchase_orders': [_purchase_order_payload(order) for order in purchase_orders],
            'pos_orders': [_pos_order_payload(order) for order in pos_orders],
            'cash_closures': [_cash_closure_payload(closure) for closure in cash_closures],
            'settings': {
                'tax_rate': float(establishment.tax_rate),
                'default_currency': establishment.default_currency,
                'local_currency': establishment.local_currency,
                'exchange_rate': float(establishment.exchange_rate),
                'is_public': establishment.is_public,
                'city': establishment.city,
                'address': establishment.address,
                'latitude': float(establishment.latitude) if establishment.latitude is not None else None,
                'longitude': float(establishment.longitude) if establishment.longitude is not None else None,
            },
        }
    )


@csrf_exempt
@require_http_methods(['PATCH'])
def establishment_settings(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if current_staff.role not in {StaffMember.Role.MANAGER, StaffMember.Role.ACCOUNTANT}:
        return JsonResponse({'error': 'Acces reserve au Manager / Directeur ou au Comptable.'}, status=403)

    data = _payload(request)
    establishment = current_staff.establishment
    if 'tax_rate' in data:
        tax_rate = _money(data.get('tax_rate'))
        if tax_rate < 0:
            return JsonResponse({'error': 'TVA invalide.'}, status=400)
        establishment.tax_rate = tax_rate
    if 'exchange_rate' in data:
        exchange_rate = _money(data.get('exchange_rate'))
        if exchange_rate <= 0:
            return JsonResponse({'error': 'Taux de change invalide.'}, status=400)
        establishment.exchange_rate = exchange_rate
    if 'default_currency' in data:
        currency = (data.get('default_currency') or '').strip().upper()
        if len(currency) != 3:
            return JsonResponse({'error': 'Devise principale invalide.'}, status=400)
        establishment.default_currency = currency
    if 'local_currency' in data:
        currency = (data.get('local_currency') or '').strip().upper()
        if len(currency) != 3:
            return JsonResponse({'error': 'Devise locale invalide.'}, status=400)
        establishment.local_currency = currency
    if 'is_public' in data and current_staff.role == StaffMember.Role.MANAGER:
        establishment.is_public = bool(data.get('is_public'))
    if current_staff.role == StaffMember.Role.MANAGER:
        if 'city' in data:
            establishment.city = (data.get('city') or '').strip()
        if 'address' in data:
            establishment.address = (data.get('address') or '').strip()
        if 'latitude' in data:
            latitude = data.get('latitude')
            try:
                establishment.latitude = _coordinate(latitude) if latitude not in [None, ''] else None
            except ValueError:
                return JsonResponse({'error': 'Latitude invalide.'}, status=400)
            if establishment.latitude is not None and (establishment.latitude < Decimal('-90') or establishment.latitude > Decimal('90')):
                return JsonResponse({'error': 'Latitude invalide.'}, status=400)
        if 'longitude' in data:
            longitude = data.get('longitude')
            try:
                establishment.longitude = _coordinate(longitude) if longitude not in [None, ''] else None
            except ValueError:
                return JsonResponse({'error': 'Longitude invalide.'}, status=400)
            if establishment.longitude is not None and (establishment.longitude < Decimal('-180') or establishment.longitude > Decimal('180')):
                return JsonResponse({'error': 'Longitude invalide.'}, status=400)

    establishment.save(update_fields=['tax_rate', 'exchange_rate', 'default_currency', 'local_currency', 'is_public', 'city', 'address', 'latitude', 'longitude'])
    return JsonResponse({'settings': {
        'tax_rate': float(establishment.tax_rate),
        'exchange_rate': float(establishment.exchange_rate),
        'default_currency': establishment.default_currency,
        'local_currency': establishment.local_currency,
        'is_public': establishment.is_public,
        'city': establishment.city,
        'address': establishment.address,
        'latitude': float(establishment.latitude) if establishment.latitude is not None else None,
        'longitude': float(establishment.longitude) if establishment.longitude is not None else None,
    }})


@csrf_exempt
@require_http_methods(['POST'])
def cash_closure_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if current_staff.role not in {StaffMember.Role.MANAGER, StaffMember.Role.ACCOUNTANT}:
        return JsonResponse({'error': 'Acces reserve au Manager / Directeur ou au Comptable.'}, status=403)

    data = _payload(request)
    period_label = (data.get('period_label') or timezone.localdate().isoformat()).strip()
    theoretical_amount = _money(data.get('theoretical_amount'))
    actual_amount = _money(data.get('actual_amount'))
    currency = (data.get('currency') or current_staff.establishment.default_currency).strip().upper()
    journal = (data.get('journal') or '').strip()
    if actual_amount < 0:
        return JsonResponse({'error': 'Montant reel invalide.'}, status=400)
    if len(currency) != 3:
        return JsonResponse({'error': 'Devise invalide.'}, status=400)

    closure = CashClosure.objects.create(
        establishment=current_staff.establishment,
        period_label=period_label,
        theoretical_amount=theoretical_amount,
        actual_amount=actual_amount,
        difference_amount=actual_amount - theoretical_amount,
        currency=currency,
        journal=journal,
        validated_by=request.user,
    )
    return JsonResponse({'closure': _cash_closure_payload(closure)}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def pos_order_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'POS' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Acces reserve au Serveur / Barman ou a la Direction.'}, status=403)

    establishment = current_staff.establishment
    pos_zones = [StockProduct.Zone.RESTAURANT, StockProduct.Zone.BAR, StockProduct.Zone.LAUNDRY]
    products = establishment.stock_products.filter(zone__in=pos_zones)

    if request.method == 'GET':
        orders = establishment.pos_orders.select_related('room', 'reservation', 'created_by').prefetch_related('items', 'items__product')[:30]
        return JsonResponse({
            'products': [_stock_product_payload(product) for product in products],
            'orders': [_pos_order_payload(order) for order in orders],
        })

    data = _payload(request)
    service = data.get('service') or PosOrder.Service.RESTAURANT
    customer_type = data.get('customer_type') or PosOrder.CustomerType.EXTERNAL
    payment_method = data.get('payment_method') or PosOrder.PaymentMethod.CASH
    note = (data.get('note') or '').strip()
    items_data = data.get('items') or []

    if service not in PosOrder.Service.values:
        return JsonResponse({'error': 'Service POS invalide.'}, status=400)
    if customer_type not in PosOrder.CustomerType.values:
        return JsonResponse({'error': 'Type client invalide.'}, status=400)
    if payment_method not in PosOrder.PaymentMethod.values:
        return JsonResponse({'error': 'Mode de paiement invalide.'}, status=400)
    if not isinstance(items_data, list) or not items_data:
        return JsonResponse({'error': 'Le ticket doit contenir au moins un produit.'}, status=400)

    reservation = None
    room = None
    if payment_method == PosOrder.PaymentMethod.ROOM_CHARGE or customer_type == PosOrder.CustomerType.ROOM:
        customer_type = PosOrder.CustomerType.ROOM
        payment_method = PosOrder.PaymentMethod.ROOM_CHARGE
        try:
            reservation = establishment.reservations.select_related('room').get(
                id=data.get('reservation_id'),
                status=Reservation.ReservationStatus.CHECKED_IN,
            )
        except (Reservation.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Room Charge reserve a un sejour en check-in dans cet hotel.'}, status=400)
        room = reservation.room
    elif payment_method == PosOrder.PaymentMethod.ROOM_CHARGE:
        return JsonResponse({'error': 'Choisissez une chambre pour le Room Charge.'}, status=400)

    parsed_items = []
    total = Decimal('0')
    currency = establishment.default_currency
    for item_data in items_data:
        product = None
        product_name = (item_data.get('product_name') or '').strip()
        try:
            product_id = item_data.get('product_id')
            if product_id:
                product = products.get(id=product_id, zone=service)
                product_name = product.name
                currency = product.currency
        except (StockProduct.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Produit invalide pour ce service POS.'}, status=400)

        quantity = _money(item_data.get('quantity'))
        unit_price = _money(item_data.get('unit_price') if item_data.get('unit_price') not in [None, ''] else (product.unit_cost if product else 0))
        if not product_name:
            return JsonResponse({'error': 'Nom produit obligatoire.'}, status=400)
        if quantity <= 0:
            return JsonResponse({'error': 'Quantite produit obligatoire.'}, status=400)
        if unit_price < 0:
            return JsonResponse({'error': 'Prix produit invalide.'}, status=400)
        if product and product.quantity < quantity:
            return JsonResponse({'error': f'Stock insuffisant pour {product.name}.'}, status=409)

        line_total = _money(quantity * unit_price)
        total += line_total
        parsed_items.append({
            'product': product,
            'product_name': product_name,
            'quantity': quantity,
            'unit_price': unit_price,
            'line_total': line_total,
        })

    if total <= 0:
        return JsonResponse({'error': 'Total ticket invalide.'}, status=400)

    status = PosOrder.Status.ROOM_CHARGED if payment_method == PosOrder.PaymentMethod.ROOM_CHARGE else PosOrder.Status.PAID
    with transaction.atomic():
        order = PosOrder.objects.create(
            establishment=establishment,
            order_number=_pos_order_number(establishment),
            service=service,
            customer_type=customer_type,
            payment_method=payment_method,
            status=status,
            reservation=reservation,
            room=room,
            total_amount=_money(total),
            currency=currency,
            note=note,
            created_by=request.user,
        )
        for parsed_item in parsed_items:
            PosOrderItem.objects.create(order=order, service=service, **parsed_item)
            product = parsed_item['product']
            if product:
                product.quantity -= parsed_item['quantity']
                product.save(update_fields=['quantity'])
                StockMovement.objects.create(
                    product=product,
                    movement_type=StockMovement.MovementType.OUT,
                    quantity=parsed_item['quantity'],
                    note=f'Ticket {order.order_number}',
                    created_by=request.user,
                )

        if reservation:
            description = ', '.join(f"{item['product_name']} x{item['quantity']}" for item in parsed_items)
            FolioCharge.objects.create(
                reservation=reservation,
                service=service,
                description=f'{order.order_number} - {description}'[:180],
                amount=order.total_amount,
                currency=order.currency,
            )

    order = PosOrder.objects.select_related('room', 'reservation', 'created_by').prefetch_related('items', 'items__product').get(id=order.id)
    return JsonResponse({
        'order': _pos_order_payload(order),
        'products': [_stock_product_payload(product) for product in products],
    }, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def stock_product_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Stocks' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Acces reserve au Manager ou au Comptable.'}, status=403)

    if request.method == 'GET':
        products = current_staff.establishment.stock_products.all()
        return JsonResponse({'products': [_stock_product_payload(product) for product in products]})

    data = _payload(request)
    name = (data.get('name') or '').strip()
    zone = data.get('zone') or StockProduct.Zone.RESTAURANT
    unit = (data.get('unit') or 'piece').strip()
    quantity = _money(data.get('quantity'))
    min_threshold = _money(data.get('min_threshold'))
    unit_cost = _money(data.get('unit_cost'))
    currency = (data.get('currency') or current_staff.establishment.default_currency).strip().upper()

    if not name:
        return JsonResponse({'error': 'Nom du produit obligatoire.'}, status=400)
    if zone not in StockProduct.Zone.values:
        return JsonResponse({'error': 'Zone de stock invalide.'}, status=400)
    if quantity < 0 or min_threshold < 0 or unit_cost < 0:
        return JsonResponse({'error': 'Quantites et couts doivent etre positifs.'}, status=400)
    if len(currency) != 3:
        return JsonResponse({'error': 'Devise invalide.'}, status=400)
    if current_staff.establishment.stock_products.filter(name=name, zone=zone).exists():
        return JsonResponse({'error': 'Ce produit existe deja dans cette zone.'}, status=409)

    product = StockProduct.objects.create(
        establishment=current_staff.establishment,
        name=name,
        zone=zone,
        unit=unit,
        quantity=quantity,
        min_threshold=min_threshold,
        unit_cost=unit_cost,
        currency=currency,
    )
    return JsonResponse({'product': _stock_product_payload(product)}, status=201)


@csrf_exempt
@require_http_methods(['POST'])
def stock_movement_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Stocks' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Acces reserve au Manager ou au Comptable.'}, status=403)

    data = _payload(request)
    try:
        product = current_staff.establishment.stock_products.get(id=data.get('product_id'))
    except (StockProduct.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'error': 'Produit invalide pour cet hotel.'}, status=400)
    movement_type = data.get('movement_type') or StockMovement.MovementType.IN
    quantity = _money(data.get('quantity'))
    note = (data.get('note') or '').strip()
    if movement_type not in StockMovement.MovementType.values:
        return JsonResponse({'error': 'Type de mouvement invalide.'}, status=400)
    if quantity <= 0:
        return JsonResponse({'error': 'Quantite obligatoire.'}, status=400)
    if movement_type == StockMovement.MovementType.OUT and product.quantity < quantity:
        return JsonResponse({'error': 'Stock insuffisant.'}, status=409)

    with transaction.atomic():
        movement = StockMovement.objects.create(
            product=product,
            movement_type=movement_type,
            quantity=quantity,
            note=note,
            created_by=request.user,
        )
        if movement_type == StockMovement.MovementType.IN:
            product.quantity += quantity
        elif movement_type == StockMovement.MovementType.OUT:
            product.quantity -= quantity
        else:
            product.quantity = quantity
        product.save(update_fields=['quantity'])

    return JsonResponse({'product': _stock_product_payload(product), 'movement': _stock_movement_payload(movement)}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST', 'PATCH'])
def maintenance_ticket_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Maintenance' not in ROLE_MODULES.get(current_staff.role, []) and current_staff.role != StaffMember.Role.MANAGER:
        return JsonResponse({'error': 'Acces reserve a la Maintenance ou a la Direction.'}, status=403)

    if request.method == 'GET':
        tickets = current_staff.establishment.maintenance_tickets.select_related('room')
        return JsonResponse({'tickets': [_maintenance_ticket_payload(ticket) for ticket in tickets]})

    data = _payload(request)
    if request.method == 'PATCH':
        try:
            ticket = current_staff.establishment.maintenance_tickets.get(id=data.get('ticket_id'))
        except (MaintenanceTicket.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Incident introuvable.'}, status=404)
        status = data.get('status') or ticket.status
        if status not in MaintenanceTicket.Status.values:
            return JsonResponse({'error': 'Statut maintenance invalide.'}, status=400)
        ticket.status = status
        ticket.resolved_at = timezone.now() if status == MaintenanceTicket.Status.RESOLVED else None
        ticket.save(update_fields=['status', 'resolved_at'])
        return JsonResponse({'ticket': _maintenance_ticket_payload(ticket)})

    title = (data.get('title') or '').strip()
    description = (data.get('description') or '').strip()
    priority = data.get('priority') or MaintenanceTicket.Priority.NORMAL
    room = None
    if data.get('room_id'):
        try:
            room = current_staff.establishment.rooms.get(id=data.get('room_id'))
        except (Room.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Chambre invalide pour cet hotel.'}, status=400)
    if not title:
        return JsonResponse({'error': 'Titre incident obligatoire.'}, status=400)
    if priority not in MaintenanceTicket.Priority.values:
        return JsonResponse({'error': 'Priorite invalide.'}, status=400)

    ticket = MaintenanceTicket.objects.create(
        establishment=current_staff.establishment,
        room=room,
        title=title,
        description=description,
        priority=priority,
        reported_by=request.user,
    )
    if room:
        HousekeepingLog.objects.create(
            establishment=current_staff.establishment,
            room=room,
            action=HousekeepingLog.Action.INCIDENT,
            room_status=room.status,
            housekeeping_status=room.housekeeping_status,
            manual_status=(data.get('manual_status') or '').strip(),
            note=f'{title} - {description}'.strip(' -'),
            created_by=request.user,
        )
    if room and priority in {MaintenanceTicket.Priority.HIGH, MaintenanceTicket.Priority.URGENT}:
        room.status = Room.RoomStatus.OUT_OF_SERVICE
        room.save(update_fields=['status'])
    _write_audit(current_staff.establishment, request.user, AuditLog.Action.MAINTENANCE, 'MaintenanceTicket', f'Incident cree: {title}', ticket.id, request=request)
    _notify(
        current_staff.establishment,
        f'Incident {priority}',
        f'{title}{f" - Chambre {room.number}" if room else ""}',
        Notification.NotificationType.MAINTENANCE,
        Notification.Priority.URGENT if priority == MaintenanceTicket.Priority.URGENT else Notification.Priority.HIGH if priority == MaintenanceTicket.Priority.HIGH else Notification.Priority.NORMAL,
    )
    return JsonResponse({'ticket': _maintenance_ticket_payload(ticket)}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'PATCH'])
def notification_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)

    notifications = current_staff.establishment.notifications.filter(Q(recipient=request.user) | Q(recipient__isnull=True))
    if request.method == 'PATCH':
        data = _payload(request)
        notification_id = data.get('notification_id')
        if notification_id == 'all':
            notifications.filter(is_read=False).update(is_read=True, read_at=timezone.now())
        else:
            try:
                notification = notifications.get(id=notification_id)
            except (Notification.DoesNotExist, ValueError, TypeError):
                return JsonResponse({'error': 'Notification introuvable.'}, status=404)
            notification.is_read = True
            notification.read_at = timezone.now()
            notification.save(update_fields=['is_read', 'read_at'])

    notifications = notifications[:40]
    return JsonResponse({
        'unread_count': current_staff.establishment.notifications.filter(Q(recipient=request.user) | Q(recipient__isnull=True), is_read=False).count(),
        'notifications': [_notification_payload(notification) for notification in notifications],
    })


@csrf_exempt
@require_http_methods(['GET', 'POST', 'PATCH'])
def manager_approval_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if current_staff.role not in {StaffMember.Role.MANAGER, StaffMember.Role.RECEPTIONIST, StaffMember.Role.ACCOUNTANT}:
        return JsonResponse({'error': 'Acces reserve aux operations de reception, finance ou direction.'}, status=403)

    establishment = current_staff.establishment
    if request.method == 'GET':
        approvals = establishment.manager_approvals.select_related('reservation', 'reservation__guest', 'reservation__room', 'requested_by', 'reviewed_by')[:80]
        return JsonResponse({'approvals': [_approval_payload(approval) for approval in approvals]})

    data = _payload(request)
    if request.method == 'PATCH':
        if current_staff.role != StaffMember.Role.MANAGER:
            return JsonResponse({'error': 'Validation reservee au Manager / Directeur.'}, status=403)
        try:
            approval = establishment.manager_approvals.select_related('reservation', 'reservation__guest', 'reservation__room').get(id=data.get('approval_id'))
        except (ManagerApproval.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Demande de validation introuvable.'}, status=404)
        status = data.get('status') or approval.status
        if status not in [ManagerApproval.Status.APPROVED, ManagerApproval.Status.REJECTED]:
            return JsonResponse({'error': 'Decision manager invalide.'}, status=400)
        approval.status = status
        approval.reviewed_by = request.user
        approval.reviewed_note = (data.get('reviewed_note') or '').strip()
        approval.reviewed_at = timezone.now()
        approval.save(update_fields=['status', 'reviewed_by', 'reviewed_note', 'reviewed_at'])
        _write_audit(establishment, request.user, AuditLog.Action.UPDATE, 'ManagerApproval', f'Demande {approval.get_approval_type_display()} {approval.get_status_display()}', approval.id, request=request)
        _notify(
            establishment,
            f'Demande {approval.get_status_display().lower()}',
            f'{approval.get_approval_type_display()} - {approval.reason}',
            Notification.NotificationType.FINANCE,
            Notification.Priority.NORMAL,
            approval.requested_by,
        )
        return JsonResponse({'approval': _approval_payload(approval)})

    approval_type = data.get('approval_type') or ManagerApproval.ApprovalType.DISCOUNT
    if approval_type not in ManagerApproval.ApprovalType.values:
        return JsonResponse({'error': 'Type de validation invalide.'}, status=400)
    reason = (data.get('reason') or '').strip()
    if not reason:
        return JsonResponse({'error': 'Motif obligatoire.'}, status=400)
    reservation = None
    if data.get('reservation_id'):
        try:
            reservation = establishment.reservations.select_related('guest', 'room').get(id=data.get('reservation_id'))
        except (Reservation.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Reservation invalide pour cet hotel.'}, status=400)
    amount = _money(data.get('amount'))
    currency = (data.get('currency') or (reservation.currency if reservation else establishment.default_currency)).strip().upper()
    if amount < 0 or len(currency) != 3:
        return JsonResponse({'error': 'Montant ou devise invalide.'}, status=400)
    approval = ManagerApproval.objects.create(
        establishment=establishment,
        reservation=reservation,
        approval_type=approval_type,
        amount=amount,
        currency=currency,
        reason=reason,
        requested_by=request.user,
    )
    _write_audit(establishment, request.user, AuditLog.Action.CREATE, 'ManagerApproval', f'Demande manager creee: {approval.get_approval_type_display()}', approval.id, request=request)
    _notify(
        establishment,
        'Validation manager requise',
        f'{approval.get_approval_type_display()} - {reason}',
        Notification.NotificationType.FINANCE,
        Notification.Priority.HIGH,
    )
    return JsonResponse({'approval': _approval_payload(approval)}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST', 'PATCH'])
def purchase_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if current_staff.role not in {StaffMember.Role.MANAGER, StaffMember.Role.ACCOUNTANT}:
        return JsonResponse({'error': 'Acces reserve au Manager / Directeur ou au Comptable.'}, status=403)

    establishment = current_staff.establishment
    if request.method == 'GET':
        suppliers = establishment.suppliers.all()
        orders = establishment.purchase_orders.select_related('supplier', 'created_by')[:80]
        return JsonResponse({
            'suppliers': [_supplier_payload(supplier) for supplier in suppliers],
            'purchase_orders': [_purchase_order_payload(order) for order in orders],
        })

    data = _payload(request)
    if request.method == 'PATCH':
        try:
            order = establishment.purchase_orders.select_related('supplier').get(id=data.get('order_id'))
        except (PurchaseOrder.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Bon de commande introuvable.'}, status=404)
        status = data.get('status') or order.status
        if status not in PurchaseOrder.Status.values:
            return JsonResponse({'error': 'Statut de commande invalide.'}, status=400)
        order.status = status
        order.received_at = timezone.now() if status == PurchaseOrder.Status.RECEIVED else order.received_at
        order.save(update_fields=['status', 'received_at'])
        _write_audit(establishment, request.user, AuditLog.Action.UPDATE, 'PurchaseOrder', f'Bon {order.order_number}: {order.get_status_display()}', order.id, request=request)
        return JsonResponse({'purchase_order': _purchase_order_payload(order)})

    if data.get('kind') == 'supplier':
        name = (data.get('name') or '').strip()
        if not name:
            return JsonResponse({'error': 'Nom fournisseur obligatoire.'}, status=400)
        if establishment.suppliers.filter(name=name).exists():
            return JsonResponse({'error': 'Ce fournisseur existe deja.'}, status=409)
        supplier = Supplier.objects.create(
            establishment=establishment,
            name=name,
            contact_name=(data.get('contact_name') or '').strip(),
            phone=(data.get('phone') or '').strip(),
            email=(data.get('email') or '').strip().lower(),
            category=(data.get('category') or '').strip(),
        )
        _write_audit(establishment, request.user, AuditLog.Action.CREATE, 'Supplier', f'Fournisseur cree: {supplier.name}', supplier.id, request=request)
        return JsonResponse({'supplier': _supplier_payload(supplier)}, status=201)

    try:
        supplier = establishment.suppliers.get(id=data.get('supplier_id'), is_active=True)
    except (Supplier.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'error': 'Fournisseur invalide pour cet hotel.'}, status=400)
    total_amount = _money(data.get('total_amount'))
    currency = (data.get('currency') or establishment.default_currency).strip().upper()
    if total_amount < 0 or len(currency) != 3:
        return JsonResponse({'error': 'Montant ou devise invalide.'}, status=400)
    expected_date = None
    if data.get('expected_date'):
        try:
            expected_date = date.fromisoformat(data.get('expected_date'))
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Date de reception attendue invalide.'}, status=400)
    order = PurchaseOrder.objects.create(
        establishment=establishment,
        supplier=supplier,
        order_number=_purchase_order_number(establishment),
        expected_date=expected_date,
        total_amount=total_amount,
        currency=currency,
        note=(data.get('note') or '').strip(),
        created_by=request.user,
    )
    _write_audit(establishment, request.user, AuditLog.Action.CREATE, 'PurchaseOrder', f'Bon de commande cree: {order.order_number}', order.id, request=request)
    _notify(establishment, 'Bon de commande cree', f'{supplier.name} - {order.order_number}', Notification.NotificationType.STOCK, Notification.Priority.NORMAL)
    return JsonResponse({'purchase_order': _purchase_order_payload(order)}, status=201)


@require_http_methods(['GET'])
def audit_log_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if current_staff.role not in {StaffMember.Role.MANAGER, StaffMember.Role.ACCOUNTANT}:
        return JsonResponse({'error': 'Acces reserve au Manager / Directeur ou au Comptable.'}, status=403)

    logs = current_staff.establishment.audit_logs.select_related('user')[:80]
    return JsonResponse({'logs': [_audit_payload(log) for log in logs]})


@require_http_methods(['GET'])
def establishment_overview(request, slug):
    establishment = get_object_or_404(Establishment, slug=slug)
    rooms = establishment.rooms.select_related('category')
    return JsonResponse(
        {
            'id': establishment.id,
            'name': establishment.name,
            'slug': establishment.slug,
            'city': establishment.city,
            'address': establishment.address,
            'latitude': float(establishment.latitude) if establishment.latitude is not None else None,
            'longitude': float(establishment.longitude) if establishment.longitude is not None else None,
            'tax_rate': float(establishment.tax_rate),
            'exchange_rate': float(establishment.exchange_rate),
            'currencies': [establishment.default_currency, establishment.local_currency],
            'is_public': establishment.is_public,
            'manager_configured': establishment.staff_members.filter(role=StaffMember.Role.MANAGER).exists(),
            'room_stats': _room_stats(establishment),
            'rooms': [
                {
                    'id': room.id,
                    'number': room.number,
                    'category': room.category.name,
                    'nightly_rate': float(room.category.nightly_rate),
                    'currency': room.category.currency,
                    'status': room.status,
                    'housekeeping_status': room.housekeeping_status,
                }
                for room in rooms
            ],
        }
    )


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def public_establishment_site(request, slug):
    establishment = get_object_or_404(Establishment, slug=slug)
    if not establishment.is_public:
        return JsonResponse({'error': 'Le site public de cet hotel est desactive.'}, status=404)

    if request.method == 'POST':
        data = _payload(request)
        guest_name = (data.get('guest_name') or '').strip()
        guest_phone = (data.get('guest_phone') or '').strip()
        guest_email = (data.get('guest_email') or '').strip().lower()
        category_id = data.get('category_id')
        arrival_date = data.get('arrival_date')
        departure_date = data.get('departure_date')
        public_note = (data.get('public_note') or '').strip()
        payment_option = (data.get('payment_option') or 'later').strip()

        if not guest_name:
            return JsonResponse({'error': 'Le nom du client est obligatoire.'}, status=400)
        try:
            category = establishment.room_categories.get(id=category_id)
        except (RoomCategory.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Categorie de chambre invalide.'}, status=400)
        try:
            arrival = date.fromisoformat(arrival_date)
            departure = date.fromisoformat(departure_date)
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Dates de sejour invalides.'}, status=400)
        if departure <= arrival:
            return JsonResponse({'error': 'La date de depart doit etre apres la date d arrivee.'}, status=400)

        room = None
        for candidate in category.rooms.filter(status=Room.RoomStatus.AVAILABLE):
            if not _room_has_overlap(candidate, arrival, departure):
                room = candidate
                break
        if room is None:
            return JsonResponse({'error': 'Aucune chambre disponible dans cette categorie pour cette periode.'}, status=409)

        guest = Guest.objects.create(
            establishment=establishment,
            full_name=guest_name,
            phone=guest_phone,
            email=guest_email,
        )
        reservation = Reservation.objects.create(
            establishment=establishment,
            guest=guest,
            room=room,
            arrival_date=arrival,
            departure_date=departure,
            nightly_rate=category.nightly_rate,
            deposit=0,
            currency=category.currency,
            source=Reservation.ReservationSource.WEBSITE,
            status=Reservation.ReservationStatus.PENDING,
        )
        if public_note:
            FolioCharge.objects.create(
                reservation=reservation,
                service=FolioCharge.Service.ACCOMMODATION,
                description=f'Demande site web - {public_note}'[:180],
                amount=0,
                currency=category.currency,
            )
        return JsonResponse({
            'reservation': {
                'id': reservation.id,
                'status': reservation.status,
                'status_label': reservation.get_status_display(),
                'guest_name': guest.full_name,
                'category': category.name,
                'arrival_date': reservation.arrival_date.isoformat(),
                'departure_date': reservation.departure_date.isoformat(),
                'nights': _reservation_nights(reservation),
                'payment_option': payment_option,
            }
        }, status=201)

    stats = _room_stats(establishment)
    categories = establishment.room_categories.all()
    return JsonResponse(
        {
            'name': establishment.name,
            'slug': establishment.slug,
            'city': establishment.city,
            'address': establishment.address,
            'latitude': float(establishment.latitude) if establishment.latitude is not None else None,
            'longitude': float(establishment.longitude) if establishment.longitude is not None else None,
            'phone': establishment.phone,
            'email': establishment.email,
            'room_stats': stats,
            'categories': [
                {
                    'id': category.id,
                    'name': category.name,
                    'nightly_rate': float(category.nightly_rate),
                    'currency': category.currency,
                    'rooms': category.rooms.count(),
                    'available_rooms': category.rooms.filter(status=Room.RoomStatus.AVAILABLE).count(),
                }
                for category in categories
            ],
        }
    )
