import json
import hashlib
import random
import re
import secrets
import string
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.models import User
from django.core import signing
from django.db import transaction
from django.db.models import Count, DecimalField, ExpressionWrapper, F, Max, Prefetch, Q, Sum
from django.http import HttpResponse, HttpResponseNotModified, JsonResponse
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
    HotelExpense,
    GroupBooking,
    GuestRequest,
    HousekeepingLog,
    HousekeepingChecklist,
    HousekeepingChecklistTemplate,
    HousekeepingClosure,
    HousekeepingFieldReport,
    HousekeepingOfflineSync,
    HousekeepingPhoto,
    KeyCard,
    MaintenanceTicket,
    ManagerApproval,
    Notification,
    NotificationRead,
    PosCashSession,
    PosOrder,
    PosOrderItem,
    PosTable,
    PurchaseOrder,
    PurchaseOrderLine,
    PurchaseRequest,
    ReceptionCashStation,
    ReceptionHandover,
    Reservation,
    ReservationDocument,
    ReservationOccupant,
    Room,
    RoomAssignment,
    RoomCategory,
    StaffMember,
    StaffSessionToken,
    StockMovement,
    SubscriptionPayment,
    PlatformSettings,
    SubscriptionPlan,
    StockProduct,
    Supplier,
    WaitingListEntry,
    GuestMessage,
    SiteImage,
)
from . import public_site
from .realtime import broadcast_guest_event, broadcast_hotel_event


ROLE_MODULES = {
    StaffMember.Role.MANAGER: [
        'Direction',
        # Detail du tableau de bord (encaissements, previsions, controle, validations, achats, audit).
        'Pilotage',
        'Reception',
        'CheckInOut',
        'Reservations',
        'Caisse',
        'POS',
        'Cuisine',
        'Housekeeping',
        'Demande',
        'Checklist',
        'Maintenance',
        'Clients',
        'Stocks',
        'Finance',
        'Rapports',
        'Parametres',
        'Administration',
        'ClotureHousekeeping',
    ],
    # Housekeeping : consultation seule de l'etat des chambres (voir _housekeeping_read_only).
    # POS : prise de commande et Room Charge depuis la reception (restaurant, bar, blanchisserie).
    # Validations : demandes de remise / remboursement / annulation soumises a la Direction.
    StaffMember.Role.RECEPTIONIST: ['Reception', 'CheckInOut', 'Reservations', 'Caisse', 'POS', 'Clients', 'Housekeeping', 'Validations'],
    # Pas de module Clients : les dossiers clients (coordonnees, folios) restent a la Reception ; le
    # POS fournit deja la liste des sejours en check-in pour le Room Charge.
    StaffMember.Role.SERVER: ['POS'],
    StaffMember.Role.HOUSEKEEPING: ['Housekeeping', 'Demande', 'Checklist', 'Maintenance', 'ClotureHousekeeping'],
    # Achats : fournisseurs et bons de commande (le Manager les gere depuis Direction).
    StaffMember.Role.ACCOUNTANT: ['Finance', 'Rapports', 'Stocks', 'Achats', 'Validations'],
    StaffMember.Role.KITCHEN: ['Cuisine'],
    StaffMember.Role.MAINTENANCE: ['Maintenance'],
}

# Roles qui voient le module Housekeeping sans pouvoir y agir : le Receptionniste consulte
# l'etat des chambres (sale, en cours, propre, inspectee) pour attribuer une chambre au
# check-in, mais le nettoyage, les affectations, checklists, photos et signalements restent
# a la Gouvernante et a la Direction.
HOUSEKEEPING_READ_ONLY_ROLES = {StaffMember.Role.RECEPTIONIST}


def _housekeeping_read_only(staff, request):
    """Renvoie une reponse 403 si `staff` tente une ecriture Housekeeping alors que son role n'a
    qu'un acces en lecture ; None sinon."""
    if request.method != 'GET' and staff.role in HOUSEKEEPING_READ_ONLY_ROLES:
        return JsonResponse({'error': 'La Réception consulte le Housekeeping en lecture seule.'}, status=403)
    return None


# Cle = type de GuestRequest (demande client hors commande facturable), valeur =
# role(s) RBAC habilite(s) a la traiter. Sert au routage automatique cote staff :
# une Gouvernante ne voit que serviettes/nettoyage, la Maintenance ne voit que
# les interventions techniques, la Reception recoit les appels et demandes
# diverses. Le Manager/Directeur voit tout, quel que soit son role.
#
# Volontairement base sur le role du membre du personnel plutot que sur
# ROLE_MODULES (acces aux modules) : un Receptionniste a acces en lecture au
# module Housekeeping pour voir l'etat des chambres, mais ne doit pas pour
# autant recevoir les demandes clients (serviettes/nettoyage) qui appartiennent
# a la Gouvernante - chacun ne voit que ce qui lui appartient.
GUEST_REQUEST_ROLES = {
    GuestRequest.RequestType.TOWELS: {StaffMember.Role.HOUSEKEEPING},
    GuestRequest.RequestType.CLEANING: {StaffMember.Role.HOUSEKEEPING},
    GuestRequest.RequestType.MAINTENANCE: {StaffMember.Role.MAINTENANCE},
    GuestRequest.RequestType.RECEPTION: {StaffMember.Role.RECEPTIONIST},
    GuestRequest.RequestType.OTHER: {StaffMember.Role.RECEPTIONIST},
}

# Cle = type de Notification "diffusion etablissement" (recipient=None, cf. _notify),
# valeur = role(s) RBAC concerne(s) par ce type d'alerte. Une notification adressee a
# une personne precise (recipient=<user>, ex: une commande room-service pour la Cuisine
# ou le Serveur/Barman, une chambre affectee a une Gouvernante) reste toujours visible
# uniquement pour cette personne, quel que soit son role - cette table ne sert qu'a
# filtrer les diffusions generales. Sans ce filtre, n'importe quel role (ex: Cuisine)
# voyait TOUTES les diffusions (stock, incidents, reservations...) et pouvait les
# marquer comme lues via "Tout marquer comme lu" : comme is_read est un champ unique
# sur la notification (pas un statut par destinataire), ce clic la marquait lue pour
# tout le monde, y compris pour le role qui devait reellement la traiter (ex: Manager),
# qui la voyait alors disparaitre des "non lues" sans jamais l'avoir vue.
NOTIFICATION_BROADCAST_ROLES = {
    Notification.NotificationType.RESERVATION: {StaffMember.Role.MANAGER, StaffMember.Role.RECEPTIONIST},
    Notification.NotificationType.HOUSEKEEPING: {StaffMember.Role.MANAGER, StaffMember.Role.HOUSEKEEPING},
    Notification.NotificationType.MAINTENANCE: {StaffMember.Role.MANAGER, StaffMember.Role.MAINTENANCE},
    Notification.NotificationType.STOCK: {StaffMember.Role.MANAGER, StaffMember.Role.ACCOUNTANT},
    Notification.NotificationType.FINANCE: {StaffMember.Role.MANAGER, StaffMember.Role.ACCOUNTANT},
    Notification.NotificationType.SYSTEM: {StaffMember.Role.MANAGER},
}


def _notifications_visible_to(establishment, staff):
    """Notifications qu'un membre du personnel a le droit de voir (et donc de marquer
    comme lues) : les siennes en propre (recipient=lui, toujours visibles quel que soit
    le type) plus les diffusions generales (recipient=None) dont le type concerne son
    role (voir NOTIFICATION_BROADCAST_ROLES) - jamais une diffusion destinee a un autre
    role. Utilise par notification_collection (cloche) et management_dashboard.
    """
    allowed_types = [
        notification_type
        for notification_type, roles in NOTIFICATION_BROADCAST_ROLES.items()
        if staff.role in roles
    ]
    return establishment.notifications.filter(
        Q(recipient=staff.user) | Q(recipient__isnull=True, notification_type__in=allowed_types)
    )


def _broadcast_read_map(notifications, user):
    """Pour un lot de notifications deja filtrees par _notifications_visible_to, indique
    lesquelles des diffusions generales (recipient=None) cette personne precise a deja
    lues elle-meme (voir NotificationRead). Chacun a son propre etat de lecture sur une
    diffusion partagee : Chadrack peut l'avoir marquee lue pendant que Mbu ne l'a pas
    encore lue, meme s'ils la voient tous les deux. Renvoie {notification_id: read_at}
    uniquement pour celles que `user` a lues - une notification absente du dict est donc
    non lue pour lui.
    """
    broadcast_ids = [notification.id for notification in notifications if notification.recipient_id is None]
    if not broadcast_ids:
        return {}
    return dict(
        NotificationRead.objects.filter(notification_id__in=broadcast_ids, user=user).values_list('notification_id', 'read_at')
    )


def _mark_notifications_read_for(notifications, user):
    """Marque `notifications` comme lues du point de vue de `user` uniquement :
    - une notification adressee a lui personnellement (recipient=user) met a jour son
      propre is_read/read_at (elle n'a qu'un seul lecteur possible, pas d'ambiguite) ;
    - une diffusion generale (recipient=None) obtient une ligne NotificationRead pour
      cet utilisateur precis, sans toucher a la notification elle-meme ni a la vue des
      autres personnes qui la voient aussi (voir NOTIFICATION_BROADCAST_ROLES). C'est ce
      qui garantit que "Tout marquer comme lu" chez l'un n'efface jamais les non-lues de
      quelqu'un d'autre.
    Renvoie la liste des notifications personnelles (recipient=user) effectivement
    marquees lues ici, pour _ack_sent_orders_from_notifications (les diffusions
    generales ne portent jamais de related_order_ids).
    """
    personal = [notification for notification in notifications if notification.recipient_id == user.id]
    broadcast = [notification for notification in notifications if notification.recipient_id is None]
    if personal:
        Notification.objects.filter(id__in=[notification.id for notification in personal]).update(is_read=True, read_at=timezone.now())
    if broadcast:
        NotificationRead.objects.bulk_create(
            [NotificationRead(notification=notification, user=user) for notification in broadcast],
            ignore_conflicts=True,
        )
    # .update()/bulk_create() ne declenchent pas de signal : les autres onglets de la personne
    # mettent leur cloche a jour grace a cet evenement.
    for establishment_id in {notification.establishment_id for notification in notifications}:
        broadcast_hotel_event(establishment_id, 'notifications')
    return personal


def _unread_notification_count(establishment, staff):
    visible = _notifications_visible_to(establishment, staff)
    personal_unread = visible.filter(recipient=staff.user, is_read=False).count()
    broadcast_unread = visible.filter(recipient__isnull=True).exclude(reads__user=staff.user).count()
    return personal_unread + broadcast_unread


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
        'is_active': staff.is_active,
        'must_change_password': staff.must_change_password,
    }


def _money(value):
    try:
        amount = Decimal(str(value or 0))
    except (InvalidOperation, ValueError):
        amount = Decimal('0')
    return amount.quantize(Decimal('0.01'))


class CurrencyConversionError(ValueError):
    pass


def _convert_money(amount, from_currency, to_currency, establishment):
    """Convertit un montant entre la devise principale et la devise locale de l'hotel.

    establishment.exchange_rate = nombre d'unites de devise locale pour 1 unite de devise principale
    (ex : 2800 -> 2800 CDF = 1 USD). Resultat non arrondi : arrondir le montant final avec _money.
    Leve CurrencyConversionError pour une devise que l'hotel ne connait pas (aucun taux)."""
    value = Decimal(str(amount or 0))
    source = (from_currency or '').strip().upper()
    target = (to_currency or '').strip().upper()
    if not source or not target or source == target:
        return value
    rate = Decimal(str(establishment.exchange_rate or 0))
    default_currency = (establishment.default_currency or '').strip().upper()
    local_currency = (establishment.local_currency or '').strip().upper()
    if rate > 0 and source == local_currency and target == default_currency:
        return value / rate
    if rate > 0 and source == default_currency and target == local_currency:
        return value * rate
    raise CurrencyConversionError(f'Conversion {source} vers {target} impossible : aucun taux de change défini.')


def _coordinate(value):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError('Coordonnee invalide.')
    return amount.quantize(Decimal('0.000001'))


def _reservation_nights(reservation):
    return max((reservation.departure_date - reservation.arrival_date).days, 1)


def _reservation_rate(reservation):
    rate = reservation.negotiated_rate if reservation.negotiated_rate is not None else reservation.nightly_rate
    return max(Decimal(str(rate or 0)), Decimal('0'))


def _room_has_overlap(room, arrival, departure, exclude_id=None):
    reservations = room.reservations.exclude(
        status__in=[Reservation.ReservationStatus.CHECKED_OUT, Reservation.ReservationStatus.NO_SHOW, Reservation.ReservationStatus.CANCELED]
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
    # Une remise ne peut pas créer un crédit en dépassant le prix de l'hébergement.
    accommodation = max(_money((_reservation_rate(reservation) * nights) - reservation.discount), Decimal('0'))
    charges = reservation.folio_charges.exclude(service=FolioCharge.Service.PAYMENT)
    charges = charges.exclude(service=FolioCharge.Service.REFUND)
    charges = charges.exclude(service=FolioCharge.Service.DEPOSIT)
    payments = reservation.folio_charges.filter(service=FolioCharge.Service.PAYMENT)
    # Les lignes REFUND "Correction de l acompte" (creees par reservation_detail quand l'acompte est
    # diminue) ne sont qu'une trace d'audit : le champ `deposit` est deja diminue du meme montant.
    # Les soustraire une seconde fois gonflait artificiellement le solde du client.
    refunds = reservation.folio_charges.filter(service=FolioCharge.Service.REFUND).exclude(description='Correction de l acompte')
    # Chaque ligne est convertie dans la devise du sejour avant d'etre additionnee : une consommation
    # en CDF (ex : 3500 CDF) ne doit jamais compter comme 3500 USD dans le solde du client.
    establishment = reservation.establishment

    def in_stay_currency(line):
        try:
            return _convert_money(line.amount, line.currency, reservation.currency, establishment)
        except CurrencyConversionError:
            return Decimal(str(line.amount))

    service_total = _money(sum((in_stay_currency(charge) for charge in charges), Decimal('0')))
    payment_total = _money(sum((in_stay_currency(payment) for payment in payments), Decimal('0')))
    refund_total = _money(sum((in_stay_currency(refund) for refund in refunds), Decimal('0')))
    subtotal = _money(accommodation + service_total)
    tax_rate = max(Decimal(str(reservation.establishment.tax_rate or 0)), Decimal('0')) if reservation.vat_enabled else Decimal('0')
    other_tax_rate = max(Decimal(str(reservation.establishment.other_tax_rate or 0)), Decimal('0'))
    tax_amount = _money(subtotal * tax_rate / Decimal('100'))
    other_tax_amount = _money(subtotal * other_tax_rate / Decimal('100'))
    gross_total = _money(subtotal + tax_amount + other_tax_amount)
    deposit = _money(reservation.deposit)
    paid_total = deposit + payment_total - refund_total
    return {
        'nights': nights,
        'accommodation_total': float(accommodation),
        'service_total': float(service_total),
        'tax_amount': float(tax_amount.quantize(Decimal('0.01'))),
        'other_tax_amount': float(other_tax_amount),
        'deposit': float(deposit),
        'payment_total': float(payment_total),
        'refund_total': float(refund_total),
        'gross_total': float(gross_total),
        'paid_total': float(paid_total),
        'balance': float(_money(gross_total - paid_total)),
    }


def _reservation_payload(reservation):
    _refresh_expired_cards(reservation)
    return {
        'id': reservation.id,
        'created_at': reservation.created_at.isoformat(),
        'guest': {
            'id': reservation.guest.id,
            'name': reservation.guest.full_name,
            'phone': reservation.guest.phone,
            'email': reservation.guest.email,
            'company': reservation.guest.company,
            'sex': reservation.guest.sex,
            'birth_date': reservation.guest.birth_date.isoformat() if reservation.guest.birth_date else None,
            'birth_place': reservation.guest.birth_place,
            'nationality': reservation.guest.nationality,
            'profession': reservation.guest.profession,
            'origin_address': reservation.guest.origin_address,
            'origin_country': reservation.guest.origin_country,
            'origin_city': reservation.guest.origin_city,
            'residence_address': reservation.guest.residence_address,
            'planned_destination': reservation.guest.planned_destination,
            'identity_type': reservation.guest.identity_type,
            'identity_number': reservation.guest.identity_number,
            'passport_number': reservation.guest.passport_number,
            'identity_issuing_country': reservation.guest.identity_issuing_country,
            'identity_expiry_date': reservation.guest.identity_expiry_date.isoformat() if reservation.guest.identity_expiry_date else None,
            'emergency_contact_name': reservation.guest.emergency_contact_name,
            'emergency_contact_phone': reservation.guest.emergency_contact_phone,
            'emergency_contact_relationship': reservation.guest.emergency_contact_relationship,
            'fiscal_identifier': reservation.guest.fiscal_identifier,
        },
        'room': {
            'id': reservation.room.id,
            'number': reservation.room.number,
            'category': reservation.room.category.name,
        },
        'arrival_date': reservation.arrival_date.isoformat(),
        'expected_arrival_time': reservation.expected_arrival_time.strftime('%H:%M') if reservation.expected_arrival_time else '',
        'departure_date': reservation.departure_date.isoformat(),
        'guest_count': reservation.guest_count,
        'adult_count': reservation.adult_count,
        'child_count': reservation.child_count,
        'stay_purpose': reservation.stay_purpose,
        'notes': reservation.notes,
        'vat_enabled': reservation.vat_enabled,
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
        'guest_access_code': reservation.guest_access_code,
        'invoice_number': reservation.invoice_number,
        'actual_departure_date': reservation.actual_departure_date.isoformat() if reservation.actual_departure_date else None,
        'police_registered_at': reservation.police_registered_at.isoformat() if reservation.police_registered_at else None,
        'police_registered_by': reservation.police_registered_by,
        'no_show_at': reservation.no_show_at.isoformat() if reservation.no_show_at else None,
        'group_booking': {
            'id': reservation.group_booking_id,
            'name': reservation.group_booking.group_name,
        } if reservation.group_booking else None,
        'folio': _folio_summary(reservation),
        'charges': [
            {
                'id': charge.id,
                'service': charge.service,
                'service_label': charge.get_service_display(),
                'description': charge.description,
                'amount': float(charge.amount),
                'currency': charge.currency,
                'created_by': charge.created_by.get_full_name() or charge.created_by.username if charge.created_by else '',
                'created_at': charge.created_at.isoformat(),
            }
            for charge in reservation.folio_charges.all()
        ],
        'documents': [
            {
                'id': document.id,
                'document_type': document.document_type,
                'file_name': document.file_name,
                'storage_reference': document.storage_reference,
                'notes': document.notes,
                'uploaded_by': document.uploaded_by.get_full_name() or document.uploaded_by.username if document.uploaded_by else '',
                'created_at': document.created_at.isoformat(),
            }
            for document in reservation.documents.all()
        ],
        'occupants': [
            {
                'id': occupant.id,
                'full_name': occupant.full_name,
                'relationship': occupant.relationship,
                'phone': occupant.phone,
                'id_reference': occupant.id_reference,
                'is_primary': occupant.is_primary,
                'created_at': occupant.created_at.isoformat(),
            }
            for occupant in reservation.occupants.all()
        ],
        'messages': [
            {
                'id': message.id,
                'message_type': message.message_type,
                'message_type_label': message.get_message_type_display(),
                'channel': message.channel,
                'recipient': message.recipient,
                'subject': message.subject,
                'body': message.body,
                'status': message.status,
                'status_label': message.get_status_display(),
                'sent_at': message.sent_at.isoformat(),
            }
            for message in reservation.guest_messages.all()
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


def _waiting_list_payload(entry):
    return {
        'id': entry.id,
        'guest_name': entry.guest_name,
        'guest_phone': entry.guest_phone,
        'guest_email': entry.guest_email,
        'company': entry.company,
        'room_category': entry.room_category,
        'arrival_date': entry.arrival_date.isoformat(),
        'departure_date': entry.departure_date.isoformat(),
        'rooms_count': entry.rooms_count,
        'notes': entry.notes,
        'status': entry.status,
        'status_label': entry.get_status_display(),
        'created_at': entry.created_at.isoformat(),
        'updated_at': entry.updated_at.isoformat(),
    }


def _handover_payload(handover):
    return {
        'id': handover.id,
        'shift_label': handover.shift_label,
        'notes': handover.notes,
        'open_alerts': handover.open_alerts,
        'created_by': handover.created_by.get_full_name() or handover.created_by.email if handover.created_by else '',
        'created_at': handover.created_at.isoformat(),
    }


def _closure_payload(closure):
    return {
        'id': closure.id,
        'staff': {
            'id': closure.staff.id,
            'name': closure.staff.user.get_full_name() or closure.staff.user.email,
        } if closure.staff_id else None,
        'rooms_done': closure.rooms_done,
        'requests_done': closure.requests_done,
        'notes': closure.notes,
        'period_start': closure.period_start.isoformat() if closure.period_start else None,
        'created_at': closure.created_at.isoformat(),
    }


def _cash_station_payload(station):
    return {
        'id': station.id,
        'name': station.name,
        'opening_float': float(station.opening_float),
        'currency': station.currency,
        'status': station.status,
        'status_label': station.get_status_display(),
        'opened_by': station.opened_by.get_full_name() or station.opened_by.email if station.opened_by else '',
        'opened_at': station.opened_at.isoformat(),
        'closed_by': station.closed_by.get_full_name() or station.closed_by.email if station.closed_by else '',
        'closed_at': station.closed_at.isoformat() if station.closed_at else None,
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
        'is_critical': not product.is_prepared_dish and product.quantity <= product.min_threshold,
        'is_available': product.is_available,
        'variants': product.variants,
        'supplements': product.supplements,
        'is_prepared_dish': product.is_prepared_dish,
        'price_pending': product.price_pending,
        'description': product.description,
        # Ce que voit le client dans son menu en chambre (meme regle que public_room_service).
        'visible_to_guests': _visible_to_guests(product),
    }


def _tracks_stock(product):
    """Un plat cuisine n'a pas de stock compte : ni verification de quantite, ni sortie de stock."""
    return product is not None and not product.is_prepared_dish


def _visible_to_guests(product):
    if product.price_pending or not product.is_available:
        return False
    if product.zone not in {StockProduct.Zone.RESTAURANT, StockProduct.Zone.BAR, StockProduct.Zone.LAUNDRY}:
        return False
    return product.is_prepared_dish or product.quantity > 0


def _stock_movement_payload(movement):
    return {
        'id': movement.id,
        'product_id': movement.product_id,
        'product_name': movement.product.name,
        # Zone du produit concerne (bar/restaurant/...), pour que le frontend puisse separer
        # l'affichage des mouvements par zone sans avoir a recroiser avec la liste des produits.
        'zone': movement.product.zone,
        'zone_label': movement.product.get_zone_display(),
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


def _guest_request_payload(guest_request):
    return {
        'id': guest_request.id,
        'request_type': guest_request.request_type,
        'request_type_label': guest_request.get_request_type_display(),
        'message': guest_request.message,
        'status': guest_request.status,
        'status_label': guest_request.get_status_display(),
        'room': {
            'id': guest_request.room.id,
            'number': guest_request.room.number,
        } if guest_request.room else None,
        'guest_name': guest_request.reservation.guest.full_name if guest_request.reservation_id else '',
        'handled_by': (guest_request.handled_by.get_full_name() or guest_request.handled_by.username) if guest_request.handled_by_id else '',
        'assigned_to': (guest_request.assigned_to.user.get_full_name() or guest_request.assigned_to.user.username) if guest_request.assigned_to_id else '',
        'created_at': guest_request.created_at.isoformat(),
        'resolved_at': guest_request.resolved_at.isoformat() if guest_request.resolved_at else None,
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


def _notification_payload(notification, broadcast_read_at=None):
    """broadcast_read_at : pour une diffusion generale (recipient=None) uniquement, la
    date a laquelle LA PERSONNE QUI REGARDE l'a lue elle-meme (voir _broadcast_read_map),
    ou None si elle ne l'a pas encore lue - Notification.is_read/read_at ne refletent le
    "lu" que pour une notification adressee a une personne precise, cf. leur docstring
    dans models.py.
    """
    if notification.recipient_id is None:
        is_read = broadcast_read_at is not None
        read_at = broadcast_read_at
    else:
        is_read = notification.is_read
        read_at = notification.read_at
    return {
        'id': notification.id,
        'notification_type': notification.notification_type,
        'notification_type_label': notification.get_notification_type_display(),
        'priority': notification.priority,
        'priority_label': notification.get_priority_display(),
        'title': notification.title,
        'message': notification.message,
        'is_read': is_read,
        'related_order_ids': notification.related_order_ids or [],
        'action_link': notification.action_link,
        'created_at': notification.created_at.isoformat(),
        'read_at': read_at.isoformat() if read_at else None,
    }


def _room_has_arrival_today(room):
    return room.reservations.filter(
        arrival_date=timezone.localdate(),
        status__in=[
            Reservation.ReservationStatus.PENDING,
            Reservation.ReservationStatus.CONFIRMED,
            Reservation.ReservationStatus.CHECKED_IN,
        ],
    ).exists()


def _assignment_payload(assignment):
    duration_minutes = None
    if assignment.started_at and assignment.completed_at:
        duration_minutes = round((assignment.completed_at - assignment.started_at).total_seconds() / 60)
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
        'team_name': assignment.team_name,
        'priority': assignment.priority,
        'priority_label': assignment.get_priority_display(),
        'arrival_priority': _room_has_arrival_today(assignment.room),
        'status': assignment.status,
        'status_label': assignment.get_status_display(),
        'note': assignment.note,
        'started_at': assignment.started_at.isoformat() if assignment.started_at else None,
        'completed_at': assignment.completed_at.isoformat() if assignment.completed_at else None,
        'duration_minutes': duration_minutes,
        'final_validated_by': assignment.final_validated_by.get_full_name() or assignment.final_validated_by.email if assignment.final_validated_by else '',
        'final_validated_at': assignment.final_validated_at.isoformat() if assignment.final_validated_at else None,
        'final_validation_note': assignment.final_validation_note,
        'created_at': assignment.created_at.isoformat(),
    }


# Ordre de priorite reel des affectations (l'ordre alphabetique des cles ne convient pas :
# 'high' < 'low' < 'normal' < 'urgent' alphabetiquement, alors que l'ordre metier est
# urgent > high > normal > low). Utilise pour choisir quelle affectation en attente honorer
# en premier des qu'une gouvernante se libere.
_ASSIGNMENT_PRIORITY_RANK = {
    RoomAssignment.Priority.URGENT: 0,
    RoomAssignment.Priority.HIGH: 1,
    RoomAssignment.Priority.NORMAL: 2,
    RoomAssignment.Priority.LOW: 3,
}


def _busy_housekeeping_assignments(establishment):
    """Affectations actuellement en cours de nettoyage (statut in_progress, avec une
    gouvernante assignee). Sert a la fois a determiner qui est libre et a informer la
    Direction de qui nettoie quoi quand tout le monde est occupe.
    """
    return (
        establishment.room_assignments
        .filter(status=RoomAssignment.Status.IN_PROGRESS, assigned_to__isnull=False)
        .select_related('room', 'assigned_to', 'assigned_to__user')
    )


def _notify_managers_all_housekeepers_busy(establishment, assignment):
    """Toutes les gouvernantes sont occupees : impossible d'affecter automatiquement la
    chambre. On avertit la Direction (et non tout le monde) en listant qui nettoie quelle
    chambre en ce moment, pour qu'elle puisse arbitrer si besoin. L'affectation elle-meme
    reste en attente (assigned_to=None) et sera reprise automatiquement des qu'une
    gouvernante termine et fait valider l'inspection (voir room_housekeeping_status).
    """
    busy_assignments = _busy_housekeeping_assignments(establishment)
    busy_summary = ', '.join(
        f"{busy.assigned_to.user.get_full_name() or busy.assigned_to.user.username} (ch. {busy.room.number})"
        for busy in busy_assignments
    ) or 'aucune gouvernante active pour le moment'
    managers = establishment.staff_members.select_related('user').filter(role=StaffMember.Role.MANAGER, is_active=True)
    for manager in managers:
        _notify(
            establishment,
            'Toutes les gouvernantes sont occupees',
            f'Chambre {assignment.room.number} en attente de nettoyage : {busy_summary}.',
            Notification.NotificationType.HOUSEKEEPING,
            Notification.Priority.HIGH,
            manager.user,
        )


def _notify_managers_room_assigned(establishment, assignment, housekeeper):
    """Une chambre vient d'etre affectee (automatiquement ou par reprise directe) a une
    gouvernante precise : la Direction en est aussi informee, avec le nom de la gouvernante
    et la chambre concernee, en plus de la notification envoyee a la gouvernante elle-meme.
    """
    housekeeper_name = housekeeper.user.get_full_name() or housekeeper.user.username
    managers = establishment.staff_members.select_related('user').filter(role=StaffMember.Role.MANAGER, is_active=True)
    for manager in managers:
        _notify(
            establishment,
            f'Chambre {assignment.room.number} assignee',
            f'{housekeeper_name} va nettoyer la chambre {assignment.room.number}.',
            Notification.NotificationType.HOUSEKEEPING,
            Notification.Priority.NORMAL,
            manager.user,
        )


def _pick_least_busy_housekeeper(establishment, candidates=None):
    """Choisit la gouvernante active la moins chargee en ce moment (chambres non
    terminees + demandes clients non terminees qui lui sont deja assignees), en
    departageant au hasard entre celles a egalite.

    Avant, ce choix se faisait par un tirage purement aleatoire (`random.choice`)
    parmi toutes les gouvernantes actives : avec une petite equipe (2-3 personnes,
    frequent pour un hotel), quelques tirages de suite peuvent tomber plusieurs
    fois sur la meme personne par pur hasard - statistiquement normal, mais percu
    (a juste titre) comme injuste par l'utilisateur. Departager par charge reelle
    rend la repartition visiblement equitable au lieu de dependre de la chance.

    `candidates` permet de restreindre le choix a un sous-ensemble deja filtre
    (ex: uniquement les gouvernantes libres pour un check-out) ; par defaut,
    toutes les gouvernantes actives de l'etablissement.
    """
    if candidates is None:
        candidates = list(
            StaffMember.objects.filter(
                establishment=establishment,
                role=StaffMember.Role.HOUSEKEEPING,
                is_active=True,
            )
        )
    if not candidates:
        return None
    workloads = {}
    for staff in candidates:
        active_rooms = RoomAssignment.objects.filter(assigned_to=staff).exclude(
            status__in=[RoomAssignment.Status.DONE, RoomAssignment.Status.CANCELED],
        ).count()
        active_requests = GuestRequest.objects.filter(assigned_to=staff).exclude(
            status__in=[GuestRequest.Status.DONE, GuestRequest.Status.CANCELLED],
        ).count()
        workloads[staff.id] = active_rooms + active_requests
    lowest = min(workloads.values())
    least_busy = [staff for staff in candidates if workloads[staff.id] == lowest]
    return random.choice(least_busy)


def _try_assign_free_housekeeper(establishment, assignment):
    """Tente d'affecter une affectation encore libre (assigned_to=None) a une gouvernante
    disponible. Une gouvernante est consideree occupee si elle a deja une affectation avec
    le statut in_progress (= sa chambre est en cours de nettoyage). Si personne n'est libre,
    l'affectation reste en attente et la Direction est avertie. Retourne la gouvernante
    choisie (StaffMember) ou None.
    """
    if assignment.assigned_to_id is not None:
        return None
    busy_staff_ids = set(
        establishment.room_assignments
        .filter(status=RoomAssignment.Status.IN_PROGRESS, assigned_to__isnull=False)
        .values_list('assigned_to_id', flat=True)
    )
    free_team = list(
        establishment.staff_members
        .select_related('user')
        .filter(role=StaffMember.Role.HOUSEKEEPING, is_active=True)
        .exclude(id__in=busy_staff_ids)
    )
    if not free_team:
        _notify_managers_all_housekeepers_busy(establishment, assignment)
        return None
    chosen = _pick_least_busy_housekeeper(establishment, candidates=free_team)
    assignment.assigned_to = chosen
    assignment.save(update_fields=['assigned_to'])
    _notify(
        establishment,
        f'Chambre {assignment.room.number} a nettoyer',
        assignment.note or 'Nouvelle chambre a nettoyer.',
        Notification.NotificationType.HOUSEKEEPING,
        Notification.Priority.HIGH if assignment.priority in [RoomAssignment.Priority.HIGH, RoomAssignment.Priority.URGENT] else Notification.Priority.NORMAL,
        chosen.user,
    )
    _notify_managers_room_assigned(establishment, assignment, chosen)
    return chosen


def _auto_assign_checkout_cleaning(establishment, room, actor_user):
    """Cree (ou reutilise) l'affectation de nettoyage d'une chambre qui vient de se liberer
    au check-out, et tente aussitot de l'affecter automatiquement a une gouvernante libre.
    """
    existing = room.assignments.exclude(status__in=[RoomAssignment.Status.DONE, RoomAssignment.Status.CANCELED]).first()
    if existing:
        assignment = existing
    else:
        priority = RoomAssignment.Priority.HIGH if _room_has_arrival_today(room) else RoomAssignment.Priority.NORMAL
        assignment = RoomAssignment.objects.create(
            establishment=establishment,
            room=room,
            priority=priority,
            note='Chambre liberee suite au check-out.',
            created_by=actor_user,
        )
    _try_assign_free_housekeeper(establishment, assignment)
    return assignment


ORDER_PREP_PLACE = {
    PosOrder.Service.RESTAURANT: 'en cuisine',
    PosOrder.Service.BAR: 'au bar',
    PosOrder.Service.LAUNDRY: 'à la blanchisserie',
}


def _order_items_text(order, limit=4):
    """Articles d'une commande pour une notification : « Coca ×2, Poulet mayo ×1 (+2) »."""
    items = list(order.items.all())
    parts = []
    for item in items[:limit]:
        quantity = item.quantity
        quantity_text = str(int(quantity)) if quantity == int(quantity) else str(quantity).rstrip('0').rstrip('.')
        parts.append(f'{item.product_name} ×{quantity_text}')
    if len(items) > limit:
        parts.append(f'+{len(items) - limit}')
    return ', '.join(parts) or 'commande vide'


def _orders_summary(orders):
    """« POS-12 Bar : Coca ×2 · POS-13 Restaurant : Poulet ×1 » (+ note du client)."""
    lines = [f'{order.order_number} {order.get_service_display()} : {_order_items_text(order)}' for order in orders]
    notes = [order.note for order in orders if order.note]
    text = ' · '.join(lines)
    if notes:
        text += f' · Note : {notes[0]}'
    return text


def _notify_new_guest_order(establishment, reservation, orders, housekeeper):
    """Une commande passee depuis la chambre (Restaurant/Bar/Blanchisserie) doit
    prevenir les postes concernes en parallele, chacun individuellement plutot qu'en
    diffusion generale, et seulement ceux qui ont reellement quelque chose a faire :
    - Bar/Blanchisserie : le Serveur/Barman, qui la prepare et la sert lui-meme de bout
      en bout (voir pos_order_detail) ;
    - Restaurant : la Cuisine, qui la prepare (voir kitchen_ticket_collection) - le
      Serveur/Barman n'a ici aucune action et n'a donc pas besoin d'en etre notifie
      (il ne verrait qu'une carte passive sans rien pouvoir y faire).
    Dans les 2 cas, la Gouvernante choisie (qui devra l'apporter en chambre une fois
    prete - voir _pick_least_busy_housekeeper et _notify_order_ready_for_delivery) et
    la Direction restent informees de l'ensemble de la commande, comme pour les autres
    flux d'affectation de cette session.

    La commande arrive au statut SENT ("Envoyee", pas encore "Recue" - voir
    public_room_service). related_order_ids sur la notification du poste responsable
    (Serveur/Barman pour Bar/Blanchisserie, Cuisine pour Restaurant) fait passer la/les
    commande(s) concernee(s) a RECEIVED des que l'un d'eux clique "Marquer comme lu"
    dessus (voir notification_collection) : c'est cet accuse de lecture, et lui seul,
    qui vaut confirmation de prise en charge - pas celles de la Gouvernante ou de la
    Direction, qui ne font qu'informer.
    """
    room_number = reservation.room.number
    description = ', '.join(f'{order.get_service_display()} ({order.order_number})' for order in orders)
    restaurant_orders = [order for order in orders if order.service == PosOrder.Service.RESTAURANT]
    other_orders = [order for order in orders if order.service != PosOrder.Service.RESTAURANT]

    if other_orders:
        other_description = ', '.join(f'{order.get_service_display()} ({order.order_number})' for order in other_orders)
        other_ids = [order.id for order in other_orders]
        servers = establishment.staff_members.select_related('user').filter(role=StaffMember.Role.SERVER, is_active=True)
        for server in servers:
            _notify(
                establishment,
                title=f'Nouvelle commande · Chambre {room_number}',
                message=f'À préparer : {_orders_summary(other_orders)}'[:280],
                notification_type=Notification.NotificationType.RESERVATION,
                priority=Notification.Priority.HIGH,
                recipient=server.user,
                related_order_ids=other_ids,
            )

    if restaurant_orders:
        restaurant_description = ', '.join(f'{order.get_service_display()} ({order.order_number})' for order in restaurant_orders)
        restaurant_ids = [order.id for order in restaurant_orders]
        kitchen_staff = establishment.staff_members.select_related('user').filter(role=StaffMember.Role.KITCHEN, is_active=True)
        for staff in kitchen_staff:
            _notify(
                establishment,
                title=f'Nouvelle commande · Chambre {room_number}',
                message=f'À préparer en cuisine : {_orders_summary(restaurant_orders)}'[:280],
                notification_type=Notification.NotificationType.RESERVATION,
                priority=Notification.Priority.HIGH,
                recipient=staff.user,
                related_order_ids=restaurant_ids,
            )

    if housekeeper:
        # Nomme le/les poste(s) qui prepare(nt) reellement CES commandes precises (voir
        # le decoupage other_orders/restaurant_orders plus haut) : une commande Restaurant
        # est preparee par la Cuisine, jamais par le Serveur/Barman qui n'y touche pas -
        # le mentionner par erreur induisait la Gouvernante en erreur sur qui attendre.
        if other_orders and restaurant_orders:
            who = 'le Serveur/Barman et la Cuisine les auront marquees pretes'
        elif restaurant_orders:
            who = "la Cuisine l'aura marquee prete" if len(restaurant_orders) == 1 else 'la Cuisine les aura marquees pretes'
        else:
            who = "le Serveur/Barman l'aura marquee prete" if len(other_orders) == 1 else 'le Serveur/Barman les aura marquees pretes'
        apportez = 'apportez-les' if len(orders) > 1 else 'apportez-la'
        _notify(
            establishment,
            title=f'Commande à livrer · Chambre {room_number}',
            message=f'Dès que {who}, {apportez} en chambre {room_number}. {_orders_summary(orders)}'[:280],
            notification_type=Notification.NotificationType.HOUSEKEEPING,
            priority=Notification.Priority.NORMAL,
            recipient=housekeeper.user,
            # Permet a la Gouvernante de voir le detail (articles, note...) en cliquant
            # sur sa notification - voir housekeeping_delivery_collection. Sans effet sur
            # le statut SENT->RECEIVED de la commande : _ack_sent_orders_from_notifications
            # ignore volontairement les notifications HOUSEKEEPING (elle n'est pas celle
            # qui prepare).
            related_order_ids=[order.id for order in orders],
        )

    managers = establishment.staff_members.select_related('user').filter(role=StaffMember.Role.MANAGER, is_active=True)
    for manager in managers:
        _notify(
            establishment,
            title=f'Commande en ligne · Chambre {room_number}',
            message=_orders_summary(orders)[:280],
            notification_type=Notification.NotificationType.RESERVATION,
            priority=Notification.Priority.NORMAL,
            recipient=manager.user,
        )


def _notify_order_ready_for_delivery(order, ready_by=None):
    """Commande marquee « Prete » (par le Serveur/Barman ou la Cuisine) :
    - commande chambre : la Gouvernante deja chargee de la livrer (voir _notify_new_guest_order)
      est avertie pour aller la chercher et l'apporter ;
    - commande de salle (table) : le Serveur de la table (a defaut, les Serveurs actifs) est
      averti qu'elle est prete a servir - sauf celui qui vient lui-meme de la marquer prete.
    Le client, lui, le voit en temps reel sur sa page.
    """
    where = ORDER_PREP_PLACE.get(order.service, '')
    items = _order_items_text(order)
    if order.room_id and order.assigned_housekeeper_id:
        _notify(
            order.establishment,
            title=f'Commande prête · Chambre {order.room.number}',
            message=f'{order.order_number} {order.get_service_display()} : {items}. Prête {where}, à apporter en chambre {order.room.number}.'[:280],
            notification_type=Notification.NotificationType.HOUSEKEEPING,
            priority=Notification.Priority.HIGH,
            recipient=order.assigned_housekeeper.user,
            related_order_ids=[order.id],
        )
        return
    if order.table_id and order.service != PosOrder.Service.RESTAURANT:
        if order.assigned_server_id:
            recipients = [order.assigned_server.user]
        else:
            recipients = [
                staff.user
                for staff in order.establishment.staff_members.select_related('user').filter(role=StaffMember.Role.SERVER, is_active=True)
            ]
        for user in recipients:
            if ready_by is not None and user.id == getattr(ready_by, 'id', None):
                continue
            _notify(
                order.establishment,
                title=f'Prête à servir · Table {order.table.name}',
                message=f'{order.order_number} {order.get_service_display()} : {items}. Prête {where}.'[:280],
                notification_type=Notification.NotificationType.SYSTEM,
                priority=Notification.Priority.HIGH,
                recipient=user,
                related_order_ids=[order.id],
            )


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


def _checklist_template_payload(template):
    return {
        'id': template.id,
        'room_category': {'id': template.room_category.id, 'name': template.room_category.name},
        'linen_required': template.linen_required,
        'bathroom_required': template.bathroom_required,
        'minibar_required': template.minibar_required,
        'equipment_required': template.equipment_required,
        'security_required': template.security_required,
        'extra_items': template.extra_items,
        'is_active': template.is_active,
        'created_by': template.created_by.get_full_name() or template.created_by.email if template.created_by else '',
        'created_at': template.created_at.isoformat(),
    }


def _housekeeping_photo_payload(photo):
    return {
        'id': photo.id,
        'room': {'id': photo.room.id, 'number': photo.room.number},
        'assignment_id': photo.assignment_id,
        'photo_type': photo.photo_type,
        'photo_type_label': photo.get_photo_type_display(),
        'file_name': photo.file_name,
        'storage_reference': photo.storage_reference,
        'note': photo.note,
        'uploaded_by': photo.uploaded_by.get_full_name() or photo.uploaded_by.email if photo.uploaded_by else '',
        'created_at': photo.created_at.isoformat(),
    }


def _housekeeping_report_payload(report):
    return {
        'id': report.id,
        'room': {'id': report.room.id, 'number': report.room.number} if report.room else None,
        'assignment_id': report.assignment_id,
        'report_type': report.report_type,
        'report_type_label': report.get_report_type_display(),
        'title': report.title,
        'quantity': float(report.quantity),
        'note': report.note,
        'status': report.status,
        'status_label': report.get_status_display(),
        'created_by': report.created_by.get_full_name() or report.created_by.email if report.created_by else '',
        'created_at': report.created_at.isoformat(),
        'resolved_at': report.resolved_at.isoformat() if report.resolved_at else None,
    }


def _housekeeping_sync_payload(sync):
    return {
        'id': sync.id,
        'device_label': sync.device_label,
        'payload': sync.payload,
        'status': sync.status,
        'status_label': sync.get_status_display(),
        'error_message': sync.error_message,
        'synced_by': sync.synced_by.get_full_name() or sync.synced_by.email if sync.synced_by else '',
        'synced_at': sync.synced_at.isoformat() if sync.synced_at else None,
        'created_at': sync.created_at.isoformat(),
    }


def _housekeeping_productivity(establishment):
    assignments = establishment.room_assignments.select_related('assigned_to', 'assigned_to__user').filter(completed_at__date=timezone.localdate())
    rows = {}
    for assignment in assignments:
        label = assignment.team_name or (
            assignment.assigned_to.user.get_full_name() or assignment.assigned_to.user.email if assignment.assigned_to else 'Non affectee'
        )
        current = rows.setdefault(label, {'team': label, 'cleaned_rooms': 0, 'total_minutes': 0})
        current['cleaned_rooms'] += 1
        if assignment.started_at and assignment.completed_at:
            current['total_minutes'] += max(round((assignment.completed_at - assignment.started_at).total_seconds() / 60), 0)
    return [
        {
            **row,
            'average_minutes': round(row['total_minutes'] / row['cleaned_rooms']) if row['cleaned_rooms'] else 0,
        }
        for row in rows.values()
    ]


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
        'applied_at': approval.applied_at.isoformat() if approval.applied_at else None,
        'applied_summary': approval.applied_summary,
    }


def _apply_manager_approval(approval, user, request=None):
    """Effet d'une demande validee par le Manager, applique tout de suite. Renvoie le resume affiche."""
    reservation = approval.reservation
    if reservation is None:
        return "Aucune réservation liée : rien n'a été modifié automatiquement."
    establishment = reservation.establishment
    try:
        amount = _money(_convert_money(approval.amount, approval.currency, reservation.currency, establishment))
    except CurrencyConversionError:
        amount = _money(approval.amount)
    guest = reservation.guest.full_name
    kind = approval.approval_type
    if kind == ManagerApproval.ApprovalType.DISCOUNT:
        if amount <= 0:
            return 'Montant nul : aucune remise appliquée.'
        reservation.discount = _money(reservation.discount + amount)
        reservation.save(update_fields=['discount'])
        _write_audit(establishment, user, AuditLog.Action.UPDATE, 'Reservation', f'Remise validee: {amount} {reservation.currency}', reservation.id, new_value={'discount': str(reservation.discount)}, request=request)
        return f'Remise de {amount} {reservation.currency} déduite de la note de {guest}.'
    if kind == ManagerApproval.ApprovalType.REFUND:
        if amount <= 0:
            return 'Montant nul : aucun remboursement inscrit.'
        FolioCharge.objects.create(
            reservation=reservation,
            service=FolioCharge.Service.REFUND,
            description=f'Remboursement validé (demande n° {approval.id})',
            amount=amount,
            currency=reservation.currency,
            created_by=user,
        )
        _write_audit(establishment, user, AuditLog.Action.PAYMENT, 'FolioCharge', f'Remboursement valide: {amount} {reservation.currency}', reservation.id, request=request)
        return f'Remboursement de {amount} {reservation.currency} inscrit au folio de {guest}.'
    if kind == ManagerApproval.ApprovalType.CANCELLATION:
        if reservation.status == Reservation.ReservationStatus.CANCELED:
            return 'Réservation déjà annulée.'
        if reservation.status in {Reservation.ReservationStatus.PENDING, Reservation.ReservationStatus.CONFIRMED}:
            reservation.status = Reservation.ReservationStatus.CANCELED
            reservation.save(update_fields=['status'])
            _write_audit(establishment, user, AuditLog.Action.UPDATE, 'Reservation', 'Reservation annulee apres validation', reservation.id, request=request)
            return f'Réservation n° {reservation.id} de {guest} annulée.'
        return f'Séjour « {reservation.get_status_display()} » : annulation à traiter par la Réception.'
    return f'Check-out forcé autorisé pour {guest} : à effectuer depuis la Réception.'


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
        'lines': [
            {
                'id': line.id,
                'product_id': line.product_id,
                'product_name': line.product.name,
                'unit': line.product.unit,
                'ordered_quantity': float(line.ordered_quantity),
                'received_quantity': float(line.received_quantity),
                'unit_cost': float(line.unit_cost),
            }
            for line in order.lines.select_related('product').all()
        ],
    }


def _purchase_request_payload(request_item):
    return {
        'id': request_item.id,
        'service': request_item.service,
        'service_label': request_item.get_service_display(),
        'item_name': request_item.item_name,
        'quantity': float(request_item.quantity),
        'estimated_amount': float(request_item.estimated_amount),
        'currency': request_item.currency,
        'reason': request_item.reason,
        'status': request_item.status,
        'status_label': request_item.get_status_display(),
        'requested_by': request_item.requested_by.get_full_name() or request_item.requested_by.email if request_item.requested_by else '',
        'reviewed_by': request_item.reviewed_by.get_full_name() or request_item.reviewed_by.email if request_item.reviewed_by else '',
        'reviewed_note': request_item.reviewed_note,
        'requested_at': request_item.requested_at.isoformat(),
        'reviewed_at': request_item.reviewed_at.isoformat() if request_item.reviewed_at else None,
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


def _notify(establishment, title, message, notification_type=Notification.NotificationType.SYSTEM, priority=Notification.Priority.NORMAL, recipient=None, related_order_ids=None, action_link=''):
    return Notification.objects.create(
        establishment=establishment,
        recipient=recipient,
        notification_type=notification_type,
        priority=priority,
        title=title[:140],
        message=message[:280],
        related_order_ids=related_order_ids or [],
        action_link=action_link[:60],
    )


def _ack_sent_orders_from_notifications(notifications):
    """Des qu'une notification "Nouvelle commande" (notification_type=RESERVATION,
    voir _notify_new_guest_order) adressee au poste responsable de la preparation
    (Serveur/Barman ou Cuisine) et liee a une/des commande(s) chambre
    (related_order_ids) est marquee lue, ces commandes passent de SENT ("Envoyee") a
    RECEIVED ("Recue") : c'est cet accuse de lecture du poste qui prepare qui vaut
    confirmation de prise en charge (voir PosOrder.Status.SENT), pas la simple creation
    de la commande. N'a aucun effet sur une commande deja au-dela de SENT.

    Les notifications HOUSEKEEPING adressees a la Gouvernante ("Commande a livrer",
    "Commande prete") portent elles aussi related_order_ids - uniquement pour lui
    permettre de voir le detail de la commande en cliquant (voir
    housekeeping_delivery_collection) - et sont volontairement exclues ici : la
    Gouvernante n'est pas celle qui prepare, la lecture de sa propre notification ne
    doit donc jamais faire progresser le statut de la commande a sa place.
    """
    order_ids = set()
    for notification in notifications:
        if notification.related_order_ids and notification.notification_type == Notification.NotificationType.RESERVATION:
            order_ids.update(notification.related_order_ids)
    if order_ids:
        acknowledged = PosOrder.objects.filter(id__in=order_ids, status=PosOrder.Status.SENT)
        # .update() ne declenche aucun signal : on previent nous-memes le temps reel, sinon le
        # client ne voyait « Recue » qu'au rafraichissement de secours (et les autres postes aussi).
        targets = list(acknowledged.values_list('establishment_id', 'reservation_id'))
        acknowledged.update(status=PosOrder.Status.RECEIVED)
        for establishment_id in {establishment_id for establishment_id, _ in targets}:
            broadcast_hotel_event(establishment_id, 'pos')
        for reservation_id in {reservation_id for _, reservation_id in targets if reservation_id}:
            broadcast_guest_event(reservation_id, 'orders')


def _pos_order_item_payload(item):
    return {
        'id': item.id,
        'product_id': item.product_id,
        'product_name': item.product_name,
        'service': item.service,
        'service_label': item.get_service_display(),
        'quantity': float(item.quantity),
        'unit_price': float(item.unit_price),
        'preparation_note': item.preparation_note,
        'options': item.options,
        'supplement_amount': float(item.supplement_amount),
        'line_total': float(item.line_total),
    }


def _pos_table_payload(table):
    return {
        'id': table.id,
        'name': table.name,
        'area': table.area,
        'seats': table.seats,
        'status': table.status,
        'status_label': table.get_status_display(),
        'position_x': table.position_x,
        'position_y': table.position_y,
        'assigned_server': {
            'id': table.assigned_server_id,
            'name': table.assigned_server.user.get_full_name() or table.assigned_server.user.email,
        } if table.assigned_server else None,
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
        'table': {
            'id': order.table_id,
            'name': order.table.name,
            'area': order.table.area,
        } if order.table else None,
        'assigned_server': {
            'id': order.assigned_server_id,
            'name': order.assigned_server.user.get_full_name() or order.assigned_server.user.email,
        } if order.assigned_server else None,
        'assigned_housekeeper': {
            'id': order.assigned_housekeeper_id,
            'name': order.assigned_housekeeper.user.get_full_name() or order.assigned_housekeeper.user.email,
        } if order.assigned_housekeeper else None,
        'split_payments': order.split_payments,
        'discount_amount': float(order.discount_amount),
        'tip_amount': float(order.tip_amount),
        'refunded_amount': float(order.refunded_amount),
        'duplicate_prints': order.duplicate_prints,
        'kitchen_printed_at': order.kitchen_printed_at.isoformat() if order.kitchen_printed_at else None,
        'kitchen_ready_at': order.kitchen_ready_at.isoformat() if order.kitchen_ready_at else None,
        'manager_approval_id': order.manager_approval_id,
        'reservation_id': order.reservation_id,
        'room': {
            'id': order.room.id,
            'number': order.room.number,
        } if order.room else None,
        'total_amount': float(order.total_amount),
        'currency': order.currency,
        'note': order.note,
        'placed_by_guest': order.placed_by_guest,
        'created_by': order.created_by.get_full_name() or order.created_by.email if order.created_by else '',
        'created_at': order.created_at.isoformat(),
        'items': [_pos_order_item_payload(item) for item in order.items.all()],
    }


def _pos_cash_session_payload(session):
    return {
        'id': session.id,
        'service': session.service,
        'service_label': session.get_service_display(),
        'station_name': session.station_name,
        'server': {
            'id': session.server_id,
            'name': session.server.user.get_full_name() or session.server.user.email,
        } if session.server else None,
        'opening_float': float(session.opening_float),
        'closing_amount': float(session.closing_amount),
        'currency': session.currency,
        'status': session.status,
        'status_label': session.get_status_display(),
        'opened_by': session.opened_by.get_full_name() or session.opened_by.email if session.opened_by else '',
        'opened_at': session.opened_at.isoformat(),
        'closed_by': session.closed_by.get_full_name() or session.closed_by.email if session.closed_by else '',
        'closed_at': session.closed_at.isoformat() if session.closed_at else None,
    }


def _pos_order_number(establishment):
    prefix = timezone.localdate().strftime('POS-%Y%m%d')
    count = establishment.pos_orders.filter(order_number__startswith=prefix).count() + 1
    return f'{prefix}-{count:04d}'


def _generate_guest_access_code(establishment):
    alphabet = string.ascii_uppercase + string.digits
    for _ in range(20):
        candidate = ''.join(secrets.choice(alphabet) for _ in range(6))
        if not establishment.reservations.filter(guest_access_code=candidate).exists():
            return candidate
    return secrets.token_hex(4).upper()


def _pos_consumption_report(establishment):
    rows = []
    items = PosOrderItem.objects.filter(order__establishment=establishment).exclude(order__status__in=[PosOrder.Status.VOID, PosOrder.Status.REFUNDED]).select_related('product', 'order')
    grouped = {}
    for item in items:
        key = item.product_id or item.product_name
        current = grouped.setdefault(key, {
            'product_id': item.product_id,
            'product_name': item.product_name,
            'service': item.service,
            'quantity': Decimal('0'),
            'revenue': Decimal('0'),
        })
        current['quantity'] += item.quantity
        current['revenue'] += item.line_total
    for row in grouped.values():
        rows.append({
            'product_id': row['product_id'],
            'product_name': row['product_name'],
            'service': row['service'],
            'quantity': float(row['quantity']),
            'revenue': float(row['revenue']),
        })
    return sorted(rows, key=lambda row: row['revenue'], reverse=True)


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


# Montant reellement conserve d'un ticket POS : total moins les remboursements partiels deja faits.
# Un ticket rembourse a 100 % passe au statut REFUNDED (deja exclu des calculs) ; un remboursement
# partiel laissait le ticket en PAID et son montant etait compte en entier dans la caisse et le CA.
POS_NET_AMOUNT = ExpressionWrapper(F('total_amount') - F('refunded_amount'), output_field=DecimalField(max_digits=12, decimal_places=2))


def _pos_realized_q():
    """Vente Restaurant/Bar/Blanchisserie realisee : payee, transferee sur chambre, recue par le client,
    OU commande room-service passee par le client depuis sa chambre. Cette derniere est inscrite sur sa
    note (FolioCharge) des sa creation (voir public_room_service) : elle est due meme si le client n'a
    pas encore clique « Recue » - sans ca, une commande Servie/Prete mais jamais confirmee par le client
    n'apparaissait dans aucune vente (Restaurant et Bar restaient a 0). Annulees/remboursees exclues."""
    return Q(status__in=[PosOrder.Status.PAID, PosOrder.Status.ROOM_CHARGED, PosOrder.Status.GUEST_RECEIVED]) | (
        Q(placed_by_guest=True, payment_method=PosOrder.PaymentMethod.ROOM_CHARGE)
        & ~Q(status__in=[PosOrder.Status.VOID, PosOrder.Status.REFUNDED])
    )


# En-tete des documents imprimes par l'hotel (Parametres du Manager). Une valeur vide reprend
# l'identite de l'hotel (nom, adresse, telephone, e-mail).
RECEIPT_HEADER_FIELDS = {
    'title': 120,
    'tagline': 160,
    'address': 240,
    'phone': 60,
    'email': 120,
    'website': 160,
    'legal_ids': 200,
    'footer': 240,
}


def _hotel_receipt_header_raw(establishment):
    raw = establishment.receipt_header if isinstance(establishment.receipt_header, dict) else {}
    return {field: str(raw.get(field) or '') for field in RECEIPT_HEADER_FIELDS}


def _hotel_receipt_header(establishment):
    """En-tete effectif imprime sur les documents (valeurs saisies, sinon identite de l'hotel)."""
    raw = _hotel_receipt_header_raw(establishment)
    return {
        'title': raw['title'] or establishment.name,
        'tagline': raw['tagline'],
        'address': raw['address'] or ', '.join(part for part in [establishment.address, establishment.city] if part),
        'phone': raw['phone'] or establishment.phone,
        'email': raw['email'] or establishment.email,
        'website': raw['website'],
        'legal_ids': raw['legal_ids'],
        'footer': raw['footer'],
    }


def _cash_summary(establishment):
    # "Montant theorique" (et donc l'ecart calcule a chaque Cloture de caisse) : ne doit compter que
    # l'argent encaisse DEPUIS LA DERNIERE CLOTURE VALIDEE - comme un vrai tiroir-caisse remis a zero a
    # chaque comptage - jamais depuis la toute premiere utilisation du logiciel. Sans cette bornage,
    # l'ecart affiche a partir de la 2e cloture n'aurait plus aucun sens : il engloberait encore tout ce
    # qui avait deja ete compte et valide lors de la cloture precedente, et grossirait mecaniquement a
    # chaque nouvelle cloture au lieu de refleter un vrai controle du jour. S'il n'y a jamais eu de
    # cloture pour cet etablissement, on part du debut (comportement historique, inchange).
    last_closure = establishment.cash_closures.order_by('-created_at').first()
    since = last_closure.created_at if last_closure else None

    paid_orders = establishment.pos_orders.filter(status=PosOrder.Status.PAID)
    # Encaissements Reception (acompte/paiement/remboursement) lus directement dans les lignes
    # FolioCharge, a leur date reelle d'encaissement (`created_at`) - et non plus a partir du champ
    # mutable `reservation.deposit` (qui n'a pas d'horodatage propre : impossible de le borner "depuis
    # la derniere cloture" - et qui provoquait au passage un double comptage quand un acompte etait
    # diminue, puisque la baisse etait deja reperee dans ce champ ET comptee une seconde fois via la
    # ligne FolioCharge REFUND correspondante). Meme principe que `_folio_cash_collected` dans
    # `manager_period_finance`.
    reception_charges = FolioCharge.objects.filter(
        reservation__establishment=establishment,
        service__in=[FolioCharge.Service.DEPOSIT, FolioCharge.Service.PAYMENT, FolioCharge.Service.REFUND],
    )
    if since:
        paid_orders = paid_orders.filter(created_at__gt=since)
        reception_charges = reception_charges.filter(created_at__gt=since)

    pos_by_method = {
        method: _money(paid_orders.filter(payment_method=method).aggregate(total=Sum(POS_NET_AMOUNT))['total'])
        for method in [
            PosOrder.PaymentMethod.CASH,
            PosOrder.PaymentMethod.CARD,
            PosOrder.PaymentMethod.MPESA,
            PosOrder.PaymentMethod.ORANGE_MONEY,
            PosOrder.PaymentMethod.AIRTEL_MONEY,
        ]
    }
    # Room charge : solde actuellement en cours (charge sur note client, pas encore reglee) - un solde,
    # pas un flux d'encaissement, donc volontairement JAMAIS borne par `since` : une note room-charge non
    # reglee reste due meme apres une cloture de caisse, elle ne doit pas disparaitre de cet indicateur.
    # GUEST_RECEIVED inclus au meme titre que ROOM_CHARGED : c'est le statut ou reste une commande de
    # room-service une fois confirmee recue par le client (voir le commentaire equivalent dans
    # `_management_summary` ci-dessous) - meme situation exactement (une dette room-charge en attente de
    # reglement au depart), simplement sous un autre nom de statut.
    room_charge_total = _money(establishment.pos_orders.filter(_pos_realized_q()).exclude(status=PosOrder.Status.PAID).aggregate(total=Sum('total_amount'))['total'])
    deposits = _money(reception_charges.filter(service=FolioCharge.Service.DEPOSIT).aggregate(total=Sum('amount'))['total'])
    folio_payments = _money(reception_charges.filter(service=FolioCharge.Service.PAYMENT).aggregate(total=Sum('amount'))['total'])
    folio_refunds = _money(reception_charges.filter(service=FolioCharge.Service.REFUND).aggregate(total=Sum('amount'))['total'])
    pos_paid_total = sum(pos_by_method.values(), Decimal('0'))
    theoretical_total = pos_paid_total + deposits + folio_payments - folio_refunds
    return {
        'pos_by_method': {method: float(amount) for method, amount in pos_by_method.items()},
        'pos_paid_total': float(pos_paid_total),
        'room_charge_total': float(room_charge_total),
        'deposits': float(deposits),
        'folio_payments': float(folio_payments),
        'folio_refunds': float(folio_refunds),
        'theoretical_total': float(theoretical_total),
        'since_last_closure': since.isoformat() if since else None,
    }


def _management_summary(establishment):
    reservations = establishment.reservations.select_related('guest', 'room', 'room__category').prefetch_related(Prefetch('folio_charges', queryset=FolioCharge.objects.select_related('created_by')))
    accommodation_total = Decimal('0')
    deposit_total = Decimal('0')
    balance_total = Decimal('0')
    active_balance = Decimal('0')
    # Statuts qui ne represent jamais un sejour reellement realise - une reservation Annulee ou No-show
    # ne doit jamais compter comme du chiffre d'affaires hebergement (voir plus bas, `accommodation_total`).
    # Seuls les sejours reellement commences (check-in) ou termines (check-out) comptent dans le CA
    # hebergement : une reservation encore En attente ou Confirmee pour une date future n'est pas un
    # chiffre d'affaires realise (elle gonflait auparavant le CA et la TVA estimee).
    never_realized_statuses = {Reservation.ReservationStatus.CANCELED, Reservation.ReservationStatus.NO_SHOW, Reservation.ReservationStatus.PENDING, Reservation.ReservationStatus.CONFIRMED}
    for reservation in reservations:
        folio = _folio_summary(reservation)
        if reservation.status not in never_realized_statuses:
            accommodation_total += Decimal(str(folio['accommodation_total']))
        deposit_total += Decimal(str(folio['deposit']))
        balance_total += Decimal(str(folio['balance']))
        if reservation.status == Reservation.ReservationStatus.CHECKED_IN:
            active_balance += Decimal(str(folio['balance']))

    # Restaurant/Bar/Blanchisserie : interroge directement les commandes POS (comme `_cash_summary` et
    # `manager_period_finance`), PAS les lignes FolioCharge liees a une reservation - une commande passee
    # par un client de passage (customer_type "external", sans reservation) n'a JAMAIS de ligne FolioCharge
    # (voir `pos_order_collection` : la ligne FolioCharge n'est creee que `if reservation and status not in
    # open_statuses`), donc l'ancien calcul via FolioCharge ignorait silencieusement tout le chiffre
    # d'affaires Restaurant/Bar/Blanchisserie realise avec des clients de passage - potentiellement une part
    # importante du CA reel pour un hotel dont le restaurant/bar sert aussi des clients exterieurs. PAID et
    # ROOM_CHARGED comptent tous les deux ici (base accrual - la vente a eu lieu - coherente avec
    # `accommodation_total` ci-dessus, qui ne se soucie pas non plus de la date d'encaissement).
    # GUEST_RECEIVED ajoute (bug signale par l'utilisateur - "bar, restaurant 0") : une commande de
    # room-service passee par le client depuis sa chambre (`placed_by_guest`) reste a ce statut precis une
    # fois que le client a confirme l'avoir recue (voir `public_room_service_order_ack`) - elle ne devient
    # JAMAIS ROOM_CHARGED, ce statut n'etant utilise que pour les commandes creees directement par le
    # personnel au POS (voir `pos_order_collection`). Sans cet ajout, TOUT le chiffre d'affaires du
    # room-service (potentiellement l'essentiel de l'activite Restaurant/Bar d'un hotel) restait invisible
    # ici - exactement comme il restait invisible de la note du client avant le correctif jumeau dans
    # `public_room_service_order_ack` (voir plus bas, qui cree desormais la ligne FolioCharge correspondante
    # au meme moment).
    pos_realized_statuses = [PosOrder.Status.PAID, PosOrder.Status.ROOM_CHARGED, PosOrder.Status.GUEST_RECEIVED]
    pos_service_totals = {
        service: _money(establishment.pos_orders.filter(_pos_realized_q(), service=service).aggregate(total=Sum(POS_NET_AMOUNT))['total'])
        for service in [PosOrder.Service.RESTAURANT, PosOrder.Service.BAR, PosOrder.Service.LAUNDRY]
    }
    payment_total = _money(establishment.reservations.filter(folio_charges__service=FolioCharge.Service.PAYMENT).aggregate(total=Sum('folio_charges__amount'))['total'])
    gross_total = accommodation_total + pos_service_totals[PosOrder.Service.RESTAURANT] + pos_service_totals[PosOrder.Service.BAR] + pos_service_totals[PosOrder.Service.LAUNDRY]
    taxable_total = gross_total * Decimal(str(establishment.tax_rate)) / Decimal('100')
    other_taxable_total = gross_total * Decimal(str(establishment.other_tax_rate or 0)) / Decimal('100')
    stock_products = establishment.stock_products.all()
    housekeeping_assignments = establishment.room_assignments.select_related('room', 'assigned_to', 'assigned_to__user')
    housekeeping_summary = {
        'open_assignments': housekeeping_assignments.exclude(status__in=[RoomAssignment.Status.DONE, RoomAssignment.Status.CANCELED]).count(),
        'done_today': housekeeping_assignments.filter(completed_at__date=timezone.localdate(), status=RoomAssignment.Status.DONE).count(),
        'productivity': _housekeeping_productivity(establishment),
    }
    return {
        'finance': {
            'accommodation_revenue': float(accommodation_total),
            'restaurant_revenue': float(pos_service_totals[PosOrder.Service.RESTAURANT]),
            'bar_revenue': float(pos_service_totals[PosOrder.Service.BAR]),
            'laundry_revenue': float(pos_service_totals[PosOrder.Service.LAUNDRY]),
            'payments': float(payment_total + deposit_total),
            'gross_revenue': float(gross_total),
            'tax_amount': float(taxable_total.quantize(Decimal('0.01'))),
            'other_tax_amount': float(other_taxable_total.quantize(Decimal('0.01'))),
            'open_balance': float(active_balance),
            'total_balance': float(balance_total),
            'cash': _cash_summary(establishment),
        },
        'reservations': {
            'total': reservations.count(),
            'active': reservations.exclude(status__in=[Reservation.ReservationStatus.CHECKED_OUT, Reservation.ReservationStatus.NO_SHOW, Reservation.ReservationStatus.CANCELED]).count(),
            'checked_in': reservations.filter(status=Reservation.ReservationStatus.CHECKED_IN).count(),
            'checked_out': reservations.filter(status=Reservation.ReservationStatus.CHECKED_OUT).count(),
            'canceled': reservations.filter(status=Reservation.ReservationStatus.CANCELED).count(),
            # Memes regles que reception_today : utilises par le module Rapports, y compris pour le
            # Comptable qui n'a pas acces aux listes detaillees de la Reception.
            'arrivals_today': reservations.filter(arrival_date=timezone.localdate()).exclude(status__in=[Reservation.ReservationStatus.CHECKED_OUT, Reservation.ReservationStatus.NO_SHOW, Reservation.ReservationStatus.CANCELED]).count(),
            'departures_today': reservations.filter(departure_date=timezone.localdate()).exclude(status__in=[Reservation.ReservationStatus.CHECKED_OUT, Reservation.ReservationStatus.NO_SHOW, Reservation.ReservationStatus.CANCELED]).count(),
            'ota': reservations.filter(source=Reservation.ReservationSource.OTA).count(),
            'website': reservations.filter(source=Reservation.ReservationSource.WEBSITE).count(),
        },
        'stock': {
            'products': stock_products.count(),
            'critical': stock_products.filter(quantity__lte=F('min_threshold'), is_prepared_dish=False).count(),
            'movements': StockMovement.objects.filter(product__establishment=establishment).count(),
        },
        'maintenance': {
            'open': establishment.maintenance_tickets.exclude(status=MaintenanceTicket.Status.RESOLVED).count(),
            'urgent': establishment.maintenance_tickets.exclude(status=MaintenanceTicket.Status.RESOLVED).filter(priority=MaintenanceTicket.Priority.URGENT).count(),
            'resolved': establishment.maintenance_tickets.filter(status=MaintenanceTicket.Status.RESOLVED).count(),
        },
        'housekeeping': housekeeping_summary,
    }


def _current_staff(request, allow_password_change=False):
    # request.user est deja correctement resolu ici, que la requete vienne d'un cookie de session
    # Django classique OU d'un jeton d'onglet X-Staff-Token (voir StaffTokenAuthMiddleware dans
    # hotel/middleware.py, qui substitue request.user AVANT que la vue ne s'execute) - aucune
    # difference de traitement necessaire a cet endroit entre les deux cas.
    if not request.user.is_authenticated:
        return None
    try:
        staff = request.user.hotel_staff
    except StaffMember.DoesNotExist:
        return None
    # Un compte desactive par la Direction perd immediatement l'acces, meme si une session etait
    # deja ouverte (la connexion refusait deja les comptes inactifs, pas les sessions en cours).
    if not staff.is_active:
        return None
    # Un hotel suspendu par l'administrateur de la plateforme (ou automatiquement faute de paiement,
    # voir _enforce_billing) perd l'acces a son espace de gestion.
    _enforce_billing(staff.establishment)
    if staff.establishment.subscription_status == Establishment.SubscriptionStatus.SUSPENDED:
        return None
    if staff.must_change_password and not allow_password_change:
        return None
    return staff


def _issue_staff_session_token(staff):
    """Cree un nouveau jeton d'identite propre a UN SEUL onglet de navigateur pour ce membre du
    personnel (voir StaffSessionToken dans models.py et StaffTokenAuthMiddleware dans
    hotel/middleware.py) et le renvoie - a inclure dans la reponse JSON de connexion, jamais dans
    `_staff_payload()` (reutilise ailleurs, ex. liste d'equipe, ou un jeton ne doit jamais fuiter).
    Corrige le bug signale par l'utilisateur : le cookie de session Django etant partage par tous
    les onglets d'un meme navigateur, se connecter sur un onglet Finance (Comptable) ecrasait
    silencieusement l'identite utilisee par un onglet Reception (Receptionniste) deja ouvert a
    cote, des son prochain appel API - provoquant des "Acces reserve" cote Reception et un arret
    silencieux du rafraichissement AJAX cote Finance. Le jeton, lui, est stocke cote frontend dans
    `sessionStorage` (jamais partage entre onglets, contrairement a un cookie ou a `localStorage`)."""
    token = secrets.token_urlsafe(32)
    StaffSessionToken.objects.create(token=token, staff=staff)
    return token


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


def _create_establishment_with_manager(data, created_by=None, extra_fields=None):
    """Cree un hotel et son premier compte Manager / Directeur dans une seule transaction.

    Partage par l'inscription libre (page d'accueil) et par la console de la plateforme
    (super-utilisateur). Renvoie (establishment, staff, None) en cas de succes, ou
    (None, None, JsonResponse d'erreur) si les donnees sont invalides."""
    name = (data.get('name') or '').strip()
    manager_name = (data.get('manager_name') or '').strip()
    manager_email = (data.get('manager_email') or '').strip().lower()
    password = data.get('password') or ''
    if not name:
        return None, None, JsonResponse({'error': "Le nom de l'hôtel est obligatoire."}, status=400)
    if not manager_name:
        return None, None, JsonResponse({'error': 'Le nom du manager est obligatoire.'}, status=400)
    if not manager_email:
        return None, None, JsonResponse({'error': "L'email du manager est obligatoire."}, status=400)
    if '@' not in manager_email or manager_email.startswith('@') or manager_email.endswith('@'):
        return None, None, JsonResponse({'error': "L'email du manager est invalide."}, status=400)
    if len(password) < 8:
        return None, None, JsonResponse({'error': 'Le mot de passe doit contenir au moins 8 caractères.'}, status=400)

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
            city=(data.get('city') or '').strip()[:120],
            phone=(data.get('phone') or '').strip()[:40],
            email=(data.get('email') or '').strip()[:254],
            is_public=bool(data.get('is_public')),
            created_by=created_by,
            **(extra_fields or {}),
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
    return establishment, staff, None


@csrf_exempt
@require_http_methods(['POST'])
def register_establishment(request):
    data = _payload(request)
    establishment, staff, error = _create_establishment_with_manager(data)
    if error:
        return error
    login(request, staff.user)
    token = _issue_staff_session_token(staff)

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
            'token': token,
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
        return JsonResponse({'error': 'Le Manager de cet hôtel existe déjà.'}, status=409)
    if not manager_name:
        return JsonResponse({'error': 'Le nom du manager est obligatoire.'}, status=400)
    if not manager_email:
        return JsonResponse({'error': "L'email du manager est obligatoire."}, status=400)
    if len(password) < 8:
        return JsonResponse({'error': 'Le mot de passe doit contenir au moins 8 caractères.'}, status=400)
    if _staff_email_exists(establishment, manager_email):
        return JsonResponse({'error': 'Cet email est déjà utilisé.'}, status=409)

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
    token = _issue_staff_session_token(staff)

    return JsonResponse({'staff': _staff_payload(staff), 'token': token}, status=201)


LOGIN_ERROR_MESSAGE = "Nom d'utilisateur ou mot de passe incorrect."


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
        # Meme message que l'utilisateur soit inconnu ou que le mot de passe soit faux : ne jamais
        # indiquer a un tiers lequel des deux est errone.
        if matched_staff is None or not matched_staff.user.check_password(password):
            return JsonResponse({'error': LOGIN_ERROR_MESSAGE}, status=401)
        user = matched_staff.user
    else:
        user = authenticate(request, username=identifier, password=password)
        if user is None and identifier:
            staff_matches = list(StaffMember.objects.select_related('user', 'establishment').filter(user__email=identifier))
            valid_matches = [staff_match for staff_match in staff_matches if staff_match.user.check_password(password)]
            if len(valid_matches) == 1:
                user = valid_matches[0].user
            elif len(valid_matches) > 1:
                # Meme e-mail et meme mot de passe dans plusieurs hotels (page de connexion commune "/") :
                # le frontend affiche la liste et renvoie la demande avec le hotel_slug choisi.
                return JsonResponse({
                    'error': 'Ce compte existe dans plusieurs hôtels : choisissez celui auquel vous connecter.',
                    'hotels': [
                        {'slug': match.establishment.slug, 'name': match.establishment.name, 'city': match.establishment.city}
                        for match in valid_matches
                    ],
                }, status=409)

    if user is None:
        return JsonResponse({'error': LOGIN_ERROR_MESSAGE}, status=401)

    try:
        staff = user.hotel_staff
    except StaffMember.DoesNotExist:
        return JsonResponse({'error': LOGIN_ERROR_MESSAGE}, status=401)

    if not staff.is_active:
        return JsonResponse({'error': 'Ce compte est désactivé.'}, status=403)
    _enforce_billing(staff.establishment)
    if staff.establishment.subscription_status == Establishment.SubscriptionStatus.SUSPENDED:
        return JsonResponse({'error': "L'abonnement de cet hôtel est suspendu. Contactez l'équipe Digit.Hotels."}, status=403)
    if hotel_slug and staff.establishment.slug != hotel_slug:
        return JsonResponse({'error': "Ce compte n'appartient pas à cet hôtel."}, status=403)

    login(request, user)
    token = _issue_staff_session_token(staff)
    _write_audit(staff.establishment, user, AuditLog.Action.LOGIN, 'StaffMember', 'Connexion a l espace hotel', staff.id, request=request)
    return JsonResponse({'staff': _staff_payload(staff), 'token': token, 'billing_notice': _billing_notice(staff)})


@require_http_methods(['GET'])
def current_staff_session(request):
    """Identite associee au jeton d'onglet (X-Staff-Token) : permet a l'espace de gestion de
    reprendre la session ouverte depuis la page de connexion commune "/" (ou apres un rechargement)
    sans redemander le mot de passe."""
    # _current_staff renvoie deja None pour un compte desactive ou un hotel suspendu.
    staff = _current_staff(request, allow_password_change=True)
    if staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    return JsonResponse({'staff': _staff_payload(staff), 'billing_notice': _billing_notice(staff)})


@csrf_exempt
@require_http_methods(['POST'])
def change_staff_password(request):
    staff = _current_staff(request, allow_password_change=True)
    if staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    data = _payload(request)
    current_password = data.get('current_password') or ''
    new_password = data.get('new_password') or ''
    if not staff.user.check_password(current_password):
        return JsonResponse({'error': 'Le mot de passe provisoire est incorrect.'}, status=400)
    if len(new_password) < 8:
        return JsonResponse({'error': 'Le nouveau mot de passe doit contenir au moins 8 caractères.'}, status=400)
    if staff.user.check_password(new_password):
        return JsonResponse({'error': 'Choisissez un mot de passe différent du mot de passe provisoire.'}, status=400)

    staff.user.set_password(new_password)
    staff.user.save(update_fields=['password'])
    staff.must_change_password = False
    staff.save(update_fields=['must_change_password'])
    current_token = request.headers.get('X-Staff-Token')
    if current_token:
        StaffSessionToken.objects.filter(staff=staff).exclude(token=current_token).delete()
    else:
        StaffSessionToken.objects.filter(staff=staff).delete()
    _write_audit(staff.establishment, staff.user, AuditLog.Action.UPDATE, 'StaffMember', 'Mot de passe provisoire remplacé par le Manager', staff.id, request=request)
    return JsonResponse({'staff': _staff_payload(staff)})


@csrf_exempt
@require_http_methods(['POST'])
def logout_staff(request):
    current_staff = _current_staff(request)
    if current_staff:
        _write_audit(current_staff.establishment, request.user, AuditLog.Action.LOGOUT, 'StaffMember', 'Deconnexion de l espace hotel', current_staff.id, request=request)
    # Invalide uniquement le jeton de CET onglet (voir StaffSessionToken/StaffTokenAuthMiddleware) -
    # jamais tous les jetons de ce membre du personnel, pour ne pas deconnecter un autre onglet ou il
    # serait toujours connecte avec le meme compte.
    incoming_token = request.headers.get('X-Staff-Token')
    if incoming_token:
        StaffSessionToken.objects.filter(token=incoming_token).delete()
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
                        'category': {
                            'id': room.category.id,
                            'name': room.category.name,
                            'nightly_rate': float(room.category.nightly_rate),
                            'currency': room.category.currency,
                        },
                        'category_name': room.category.name,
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
        return JsonResponse({'error': 'Accès réservé au Manager / Directeur.'}, status=403)

    data = _payload(request)
    number = (data.get('number') or '').strip()
    category_name = (data.get('category') or '').strip()
    nightly_rate = data.get('nightly_rate')
    currency = (data.get('currency') or current_staff.establishment.default_currency).strip().upper()

    if not number:
        return JsonResponse({'error': 'Le numéro de chambre est obligatoire.'}, status=400)
    if not category_name:
        return JsonResponse({'error': 'La catégorie de chambre est obligatoire.'}, status=400)
    if current_staff.establishment.rooms.filter(number=number).exists():
        return JsonResponse({'error': 'Ce numéro de chambre existe déjà dans cet hôtel.'}, status=409)
    try:
        nightly_rate = float(nightly_rate)
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Le tarif de nuit est obligatoire.'}, status=400)
    if nightly_rate < 0:
        return JsonResponse({'error': 'Le tarif de nuit doit être positif.'}, status=400)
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
                'category': {
                    'id': room.category.id,
                    'name': room.category.name,
                    'nightly_rate': float(room.category.nightly_rate),
                    'currency': room.category.currency,
                },
                'category_name': room.category.name,
                'nightly_rate': float(room.category.nightly_rate),
                'currency': room.category.currency,
                'status': room.status,
                'housekeeping_status': room.housekeeping_status,
            }
        },
        status=201,
    )


def _room_category_payload(category):
    return {
        'id': category.id,
        'name': category.name,
        'nightly_rate': float(category.nightly_rate),
        'currency': category.currency,
        'rooms': category.rooms.count(),
        'available_rooms': category.rooms.filter(status=Room.RoomStatus.AVAILABLE).count(),
    }


def _apply_category_pricing(category, data, request=None):
    """Modifie le nom, le tarif de nuit et/ou la devise d'une categorie de chambre.

    Retourne (None, erreur, code HTTP) en cas de refus, sinon (champs modifies, None, None).
    Les reservations deja enregistrees gardent leur propre tarif (Reservation.nightly_rate) :
    le nouveau prix ne s'applique qu'aux nouvelles reservations et au site public.
    """
    if not isinstance(data, dict):
        return None, 'Données de catégorie invalides.', 400
    changes = {}
    if 'name' in data:
        name = (str(data.get('name') or '')).strip()[:80]
        if not name:
            return None, 'Le nom de la catégorie est obligatoire.', 400
        if name != category.name:
            if category.establishment.room_categories.filter(name__iexact=name).exclude(id=category.id).exists():
                return None, f'Une catégorie « {name} » existe déjà.', 409
            changes['name'] = (category.name, name)
            category.name = name
    if 'nightly_rate' in data:
        try:
            rate = Decimal(str(data.get('nightly_rate')).replace(',', '.')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError, TypeError):
            return None, 'Tarif de nuit invalide.', 400
        if rate < 0 or rate > Decimal('99999999.99'):
            return None, 'Le tarif de nuit doit être positif.', 400
        if rate != category.nightly_rate:
            changes['nightly_rate'] = (str(category.nightly_rate), str(rate))
            category.nightly_rate = rate
    if 'currency' in data:
        currency = (str(data.get('currency') or '')).strip().upper()
        if not re.match(r'^[A-Z]{3}$', currency):
            return None, 'La devise doit contenir 3 lettres.', 400
        if currency != category.currency:
            changes['currency'] = (category.currency, currency)
            category.currency = currency
    if changes:
        category.save(update_fields=[field for field in ('name', 'nightly_rate', 'currency') if field in changes])
        summary = ', '.join(f'{field} {old} -> {new}' for field, (old, new) in changes.items())
        _write_audit(
            category.establishment,
            request.user if request is not None else None,
            AuditLog.Action.UPDATE,
            'RoomCategory',
            f'Catégorie {category.name} modifiée : {summary}',
            category.id,
            old_value={field: old for field, (old, _) in changes.items()},
            new_value={field: new for field, (_, new) in changes.items()},
            request=request,
        )
    return changes, None, None


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def room_category_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    establishment = current_staff.establishment
    if request.method == 'POST':
        if current_staff.role != StaffMember.Role.MANAGER:
            return JsonResponse({'error': 'Seul le Manager / Directeur peut créer une catégorie.'}, status=403)
        try:
            data = _payload(request)
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'error': 'Données invalides.'}, status=400)
        name = (str(data.get('name') or '')).strip()[:80]
        if not name:
            return JsonResponse({'error': 'Le nom de la catégorie est obligatoire.'}, status=400)
        if establishment.room_categories.filter(name__iexact=name).exists():
            return JsonResponse({'error': f'Une catégorie « {name} » existe déjà.'}, status=409)
        try:
            rate = Decimal(str(data.get('nightly_rate')).replace(',', '.')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError, TypeError):
            return JsonResponse({'error': 'Tarif de nuit invalide.'}, status=400)
        if rate < 0 or rate > Decimal('99999999.99'):
            return JsonResponse({'error': 'Le tarif de nuit doit être positif.'}, status=400)
        currency = (str(data.get('currency') or establishment.default_currency)).strip().upper()
        if not re.match(r'^[A-Z]{3}$', currency):
            return JsonResponse({'error': 'La devise doit contenir 3 lettres.'}, status=400)
        category = RoomCategory.objects.create(establishment=establishment, name=name, nightly_rate=rate, currency=currency)
        _write_audit(establishment, request.user, AuditLog.Action.CREATE, 'RoomCategory', f'Catégorie {category.name} créée ({category.nightly_rate} {category.currency} / nuit)', category.id, request=request)
        return JsonResponse({'category': _room_category_payload(category)}, status=201)
    categories = establishment.room_categories.all()
    return JsonResponse({'categories': [_room_category_payload(category) for category in categories]})


def _room_payload(room):
    return {
        'id': room.id,
        'number': room.number,
        'category': {
            'id': room.category.id,
            'name': room.category.name,
            'nightly_rate': float(room.category.nightly_rate),
            'currency': room.category.currency,
        },
        'category_name': room.category.name,
        'nightly_rate': float(room.category.nightly_rate),
        'currency': room.category.currency,
        'status': room.status,
        'housekeeping_status': room.housekeeping_status,
        'reservations': room.reservations.count(),
    }


@csrf_exempt
@require_http_methods(['PATCH', 'DELETE'])
def room_detail(request, room_id):
    """Manager : modifier le numero ou la categorie d'une chambre, ou supprimer une chambre jamais reservee."""
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if current_staff.role != StaffMember.Role.MANAGER:
        return JsonResponse({'error': 'Seul le Manager / Directeur peut modifier les chambres.'}, status=403)
    establishment = current_staff.establishment
    room = get_object_or_404(establishment.rooms.select_related('category'), id=room_id)

    if request.method == 'DELETE':
        if room.reservations.exists():
            return JsonResponse({'error': f'La chambre {room.number} a déjà des réservations : elle ne peut pas être supprimée. Mettez-la plutôt hors service.'}, status=409)
        number = room.number
        room.delete()
        _write_audit(establishment, request.user, AuditLog.Action.UPDATE, 'Room', f'Chambre {number} supprimée', room_id, request=request)
        return JsonResponse({'deleted': room_id})

    try:
        data = _payload(request)
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'error': 'Données invalides.'}, status=400)
    changes = []
    if 'number' in data:
        number = (str(data.get('number') or '')).strip()[:12]
        if not number:
            return JsonResponse({'error': 'Le numéro de chambre est obligatoire.'}, status=400)
        if number != room.number:
            if establishment.rooms.filter(number=number).exclude(id=room.id).exists():
                return JsonResponse({'error': f'La chambre {number} existe déjà.'}, status=409)
            changes.append(f'numéro {room.number} -> {number}')
            room.number = number
    if 'category_id' in data:
        try:
            category = establishment.room_categories.get(id=int(data.get('category_id')))
        except (RoomCategory.DoesNotExist, TypeError, ValueError):
            return JsonResponse({'error': 'Catégorie invalide.'}, status=400)
        if category.id != room.category_id:
            changes.append(f'catégorie {room.category.name} -> {category.name}')
            room.category = category
    if changes:
        room.save(update_fields=['number', 'category'])
        _write_audit(establishment, request.user, AuditLog.Action.UPDATE, 'Room', f'Chambre {room.number} modifiée : {", ".join(changes)}', room.id, request=request)
    return JsonResponse({'room': _room_payload(room)})


@csrf_exempt
@require_http_methods(['PATCH'])
def room_category_detail(request, category_id):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if current_staff.role != StaffMember.Role.MANAGER:
        return JsonResponse({'error': 'Seul le Manager / Directeur peut modifier les tarifs.'}, status=403)
    category = get_object_or_404(current_staff.establishment.room_categories, id=category_id)
    try:
        data = _payload(request)
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'error': 'Données invalides.'}, status=400)
    _, error, status = _apply_category_pricing(category, data, request)
    if error:
        return JsonResponse({'error': error}, status=status)
    return JsonResponse({'category': _room_category_payload(category)})


@csrf_exempt
@require_http_methods(['PATCH'])
def room_housekeeping_status(request, room_id):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Housekeeping' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé au Housekeeping ou à la Direction.'}, status=403)
    read_only_error = _housekeeping_read_only(current_staff, request)
    if read_only_error:
        return read_only_error

    room = get_object_or_404(
        current_staff.establishment.rooms.select_related('category'),
        id=room_id,
    )
    data = _payload(request)
    action = (data.get('action') or '').strip()
    manual_status = (data.get('manual_status') or '').strip()
    note = (data.get('note') or '').strip()

    # Affectation ouverte de cette chambre (creee automatiquement au check-out, ou
    # manuellement par la Direction). Recuperee avant l'action pour pouvoir verifier qui a
    # le droit de demarrer le nettoyage : une gouvernante ne doit pouvoir prendre que ses
    # propres chambres (ou une chambre encore en attente d'affectation), sinon le calcul de
    # qui est "libre"/"occupee" (voir _try_assign_free_housekeeper) ne refleterait plus la
    # realite. Le Manager/Direction garde la main sur toutes les chambres.
    assignment = room.assignments.select_related('assigned_to', 'assigned_to__user').exclude(
        status__in=[RoomAssignment.Status.DONE, RoomAssignment.Status.CANCELED]
    ).first()

    if action == 'start_cleaning':
        if room.status == Room.RoomStatus.OCCUPIED:
            return JsonResponse({'error': 'Impossible de nettoyer une chambre occupée.'}, status=409)
        if (
            assignment
            and assignment.assigned_to_id
            and assignment.assigned_to_id != current_staff.id
            and current_staff.role != StaffMember.Role.MANAGER
        ):
            assignee_name = assignment.assigned_to.user.get_full_name() or assignment.assigned_to.user.username
            return JsonResponse({'error': f'Cette chambre est déjà assignée a {assignee_name}.'}, status=403)
        room.status = Room.RoomStatus.CLEANING
        room.housekeeping_status = Room.HousekeepingStatus.IN_PROGRESS
    elif action == 'mark_clean':
        if room.housekeeping_status != Room.HousekeepingStatus.IN_PROGRESS:
            return JsonResponse({'error': 'La chambre doit être en cours de nettoyage.'}, status=409)
        room.status = Room.RoomStatus.CLEANING
        room.housekeeping_status = Room.HousekeepingStatus.CLEAN
    elif action == 'inspect':
        if room.housekeeping_status != Room.HousekeepingStatus.CLEAN:
            return JsonResponse({'error': 'La chambre doit être marquée propre avant inspection.'}, status=409)
        room.status = Room.RoomStatus.AVAILABLE
        room.housekeeping_status = Room.HousekeepingStatus.INSPECTED
    elif action == 'mark_dirty':
        if room.status == Room.RoomStatus.OCCUPIED:
            return JsonResponse({'error': 'Impossible de marquer sale une chambre occupée.'}, status=409)
        room.status = Room.RoomStatus.CLEANING
        room.housekeeping_status = Room.HousekeepingStatus.DIRTY
    else:
        return JsonResponse({'error': 'Action housekeeping invalide.'}, status=400)

    room.save(update_fields=['status', 'housekeeping_status'])
    next_assignment = None
    if action == 'start_cleaning':
        if assignment is None:
            # Nettoyage demarre en dehors du flux de check-out (ex: chambre marquee sale
            # manuellement) : on cree une affectation a la volee, deja assignee a la personne
            # qui demarre, pour que le suivi "gouvernante occupee/libre" reste coherent.
            assignment = RoomAssignment.objects.create(
                establishment=current_staff.establishment,
                room=room,
                assigned_to=current_staff,
                note=note or 'Nettoyage demarre.',
                created_by=request.user,
            )
        elif assignment.assigned_to_id is None:
            # Affectation restee en attente (toutes les gouvernantes etaient occupees) :
            # la personne qui demarre le nettoyage la reclame.
            assignment.assigned_to = current_staff
        assignment.status = RoomAssignment.Status.IN_PROGRESS
        assignment.started_at = assignment.started_at or timezone.now()
        assignment.save(update_fields=['status', 'started_at', 'assigned_to'])
    elif action == 'inspect' and assignment:
        assignment.status = RoomAssignment.Status.DONE
        assignment.completed_at = timezone.now()
        assignment.save(update_fields=['status', 'completed_at'])
        # La gouvernante qui vient de terminer et de faire valider l'inspection est
        # maintenant libre : si une chambre attendait une affectation (toutes etaient
        # occupees au moment du check-out), on la lui donne directement plutot que
        # d'attendre un nouveau tirage aleatoire.
        pending = list(
            current_staff.establishment.room_assignments
            .filter(status=RoomAssignment.Status.TODO, assigned_to__isnull=True)
            .exclude(id=assignment.id)
            .select_related('room')
        )
        if pending:
            pending.sort(key=lambda item: (_ASSIGNMENT_PRIORITY_RANK.get(item.priority, 9), item.created_at))
            next_assignment = pending[0]
            next_assignment.assigned_to = current_staff
            next_assignment.save(update_fields=['assigned_to'])
            _notify(
                current_staff.establishment,
                f'Chambre {next_assignment.room.number} a nettoyer',
                next_assignment.note or 'Chambre a nettoyer (affectation restee en attente).',
                Notification.NotificationType.HOUSEKEEPING,
                Notification.Priority.HIGH if next_assignment.priority in [RoomAssignment.Priority.HIGH, RoomAssignment.Priority.URGENT] else Notification.Priority.NORMAL,
                current_staff.user,
            )
            _notify_managers_room_assigned(current_staff.establishment, next_assignment, current_staff)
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
            'next_assignment': _assignment_payload(next_assignment) if next_assignment else None,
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
        return JsonResponse({'error': 'Accès réservé au Housekeeping ou à la Direction.'}, status=403)
    read_only_error = _housekeeping_read_only(current_staff, request)
    if read_only_error:
        return read_only_error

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
            assignment = establishment.room_assignments.select_related('room', 'room__category', 'assigned_to', 'assigned_to__user', 'final_validated_by').get(id=data.get('assignment_id'))
        except (RoomAssignment.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Affectation introuvable.'}, status=404)
        if data.get('action') == 'final_validate':
            if current_staff.role not in {StaffMember.Role.MANAGER, StaffMember.Role.HOUSEKEEPING}:
                return JsonResponse({'error': 'Validation finale réservée à la Gouvernante ou au Manager.'}, status=403)
            if assignment.status != RoomAssignment.Status.DONE:
                return JsonResponse({'error': 'La chambre doit être terminée avant validation finale.'}, status=409)
            assignment.final_validated_by = request.user
            assignment.final_validated_at = timezone.now()
            assignment.final_validation_note = (data.get('final_validation_note') or '').strip()
            assignment.save(update_fields=['final_validated_by', 'final_validated_at', 'final_validation_note'])
            _write_audit(establishment, request.user, AuditLog.Action.HOUSEKEEPING, 'RoomAssignment', f'Validation finale chambre {assignment.room.number}', assignment.id, request=request)
            return JsonResponse({'assignment': _assignment_payload(assignment)})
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
        return JsonResponse({'error': 'Chambre invalide pour cet hôtel.'}, status=400)
    assigned_to = None
    if data.get('assigned_to_id'):
        try:
            assigned_to = establishment.staff_members.select_related('user').get(id=data.get('assigned_to_id'), is_active=True)
        except (StaffMember.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Employe housekeeping invalide.'}, status=400)
    priority = data.get('priority') or RoomAssignment.Priority.NORMAL
    if _room_has_arrival_today(room) and priority == RoomAssignment.Priority.NORMAL:
        priority = RoomAssignment.Priority.HIGH
    if priority not in RoomAssignment.Priority.values:
        return JsonResponse({'error': 'Priorité affectation invalide.'}, status=400)
    assignment = RoomAssignment.objects.create(
        establishment=establishment,
        room=room,
        assigned_to=assigned_to,
        team_name=(data.get('team_name') or '').strip(),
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
        return JsonResponse({'error': 'Accès réservé au Housekeeping ou à la Direction.'}, status=403)
    read_only_error = _housekeeping_read_only(current_staff, request)
    if read_only_error:
        return read_only_error

    establishment = current_staff.establishment
    if request.method == 'GET':
        checklists = establishment.housekeeping_checklists.select_related('room', 'validated_by')[:50]
        return JsonResponse({'checklists': [_checklist_payload(checklist) for checklist in checklists]})

    data = _payload(request)
    try:
        room = establishment.rooms.get(id=data.get('room_id'))
    except (Room.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'error': 'Chambre invalide pour cet hôtel.'}, status=400)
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
def housekeeping_template_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Housekeeping' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé au Housekeeping ou à la Direction.'}, status=403)
    read_only_error = _housekeeping_read_only(current_staff, request)
    if read_only_error:
        return read_only_error

    establishment = current_staff.establishment
    if request.method == 'GET':
        templates = establishment.housekeeping_checklist_templates.select_related('room_category', 'created_by')[:60]
        return JsonResponse({'templates': [_checklist_template_payload(template) for template in templates]})

    data = _payload(request)
    try:
        room_category = establishment.room_categories.get(id=data.get('room_category_id'))
    except (RoomCategory.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'error': 'Type de chambre invalide.'}, status=400)
    template = HousekeepingChecklistTemplate.objects.create(
        establishment=establishment,
        room_category=room_category,
        linen_required=bool(data.get('linen_required', True)),
        bathroom_required=bool(data.get('bathroom_required', True)),
        minibar_required=bool(data.get('minibar_required', True)),
        equipment_required=bool(data.get('equipment_required', True)),
        security_required=bool(data.get('security_required', True)),
        extra_items=(data.get('extra_items') or '').strip(),
        created_by=request.user,
    )
    _write_audit(establishment, request.user, AuditLog.Action.HOUSEKEEPING, 'HousekeepingChecklistTemplate', f'Modele checklist {room_category.name}', template.id, request=request)
    return JsonResponse({'template': _checklist_template_payload(template)}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def housekeeping_photo_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Housekeeping' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé au Housekeeping ou à la Direction.'}, status=403)
    read_only_error = _housekeeping_read_only(current_staff, request)
    if read_only_error:
        return read_only_error

    establishment = current_staff.establishment
    if request.method == 'GET':
        photos = establishment.housekeeping_photos.select_related('room', 'uploaded_by')[:60]
        return JsonResponse({'photos': [_housekeeping_photo_payload(photo) for photo in photos]})

    data = _payload(request)
    try:
        room = establishment.rooms.get(id=data.get('room_id'))
    except (Room.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'error': 'Chambre invalide pour cet hôtel.'}, status=400)
    photo_type = data.get('photo_type') or HousekeepingPhoto.PhotoType.INCIDENT
    if photo_type not in HousekeepingPhoto.PhotoType.values:
        return JsonResponse({'error': 'Type de photo invalide.'}, status=400)
    file_name = (data.get('file_name') or '').strip()
    if not file_name:
        return JsonResponse({'error': 'Nom du fichier photo obligatoire.'}, status=400)
    assignment = None
    if data.get('assignment_id'):
        assignment = establishment.room_assignments.filter(id=data.get('assignment_id'), room=room).first()
    photo = HousekeepingPhoto.objects.create(
        establishment=establishment,
        room=room,
        assignment=assignment,
        photo_type=photo_type,
        file_name=file_name,
        storage_reference=(data.get('storage_reference') or '').strip(),
        note=(data.get('note') or '').strip(),
        uploaded_by=request.user,
    )
    _write_audit(establishment, request.user, AuditLog.Action.HOUSEKEEPING, 'HousekeepingPhoto', f'Photo {photo.get_photo_type_display()} chambre {room.number}', photo.id, request=request)
    return JsonResponse({'photo': _housekeeping_photo_payload(photo)}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST', 'PATCH'])
def housekeeping_report_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Housekeeping' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé au Housekeeping ou à la Direction.'}, status=403)
    read_only_error = _housekeeping_read_only(current_staff, request)
    if read_only_error:
        return read_only_error

    establishment = current_staff.establishment
    if request.method == 'GET':
        reports = establishment.housekeeping_field_reports.select_related('room', 'created_by')[:80]
        return JsonResponse({'reports': [_housekeeping_report_payload(report) for report in reports]})

    data = _payload(request)
    if request.method == 'PATCH':
        try:
            report = establishment.housekeeping_field_reports.select_related('room', 'created_by').get(id=data.get('report_id'))
        except (HousekeepingFieldReport.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Signalement introuvable.'}, status=404)
        status = data.get('status') or report.status
        if status not in HousekeepingFieldReport.Status.values:
            return JsonResponse({'error': 'Statut signalement invalide.'}, status=400)
        report.status = status
        report.resolved_at = timezone.now() if status == HousekeepingFieldReport.Status.RESOLVED else None
        report.save(update_fields=['status', 'resolved_at'])
        return JsonResponse({'report': _housekeeping_report_payload(report)})

    room = None
    if data.get('room_id'):
        try:
            room = establishment.rooms.get(id=data.get('room_id'))
        except (Room.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Chambre invalide pour cet hôtel.'}, status=400)
    report_type = data.get('report_type') or HousekeepingFieldReport.ReportType.INCIDENT
    if report_type not in HousekeepingFieldReport.ReportType.values:
        return JsonResponse({'error': 'Type de signalement invalide.'}, status=400)
    title = (data.get('title') or '').strip()
    if not title:
        return JsonResponse({'error': 'Titre du signalement obligatoire.'}, status=400)
    try:
        quantity = _money(data.get('quantity') or 0)
    except (InvalidOperation, ValueError):
        return JsonResponse({'error': 'Quantité invalide.'}, status=400)
    assignment = None
    if data.get('assignment_id') and room:
        assignment = establishment.room_assignments.filter(id=data.get('assignment_id'), room=room).first()
    report = HousekeepingFieldReport.objects.create(
        establishment=establishment,
        room=room,
        assignment=assignment,
        report_type=report_type,
        title=title,
        quantity=quantity,
        note=(data.get('note') or '').strip(),
        created_by=request.user,
    )
    _notify(establishment, f'Signalement housekeeping: {title}', report.note or report.get_report_type_display(), Notification.NotificationType.HOUSEKEEPING, Notification.Priority.HIGH)
    _write_audit(establishment, request.user, AuditLog.Action.HOUSEKEEPING, 'HousekeepingFieldReport', f'Signalement {report.get_report_type_display()}: {title}', report.id, request=request)
    return JsonResponse({'report': _housekeeping_report_payload(report)}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def housekeeping_offline_sync_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Housekeeping' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé au Housekeeping ou à la Direction.'}, status=403)
    read_only_error = _housekeeping_read_only(current_staff, request)
    if read_only_error:
        return read_only_error

    establishment = current_staff.establishment
    if request.method == 'GET':
        syncs = establishment.housekeeping_offline_syncs.select_related('synced_by')[:50]
        return JsonResponse({'syncs': [_housekeeping_sync_payload(sync) for sync in syncs]})

    data = _payload(request)
    device_label = (data.get('device_label') or '').strip()
    if not device_label:
        return JsonResponse({'error': 'Nom appareil obligatoire.'}, status=400)
    sync = HousekeepingOfflineSync.objects.create(
        establishment=establishment,
        device_label=device_label,
        payload=data.get('payload') if isinstance(data.get('payload'), dict) else {},
        status=HousekeepingOfflineSync.Status.SYNCED,
        synced_by=request.user,
        synced_at=timezone.now(),
    )
    _write_audit(establishment, request.user, AuditLog.Action.HOUSEKEEPING, 'HousekeepingOfflineSync', f'Synchronisation mobile {device_label}', sync.id, request=request)
    return JsonResponse({'sync': _housekeeping_sync_payload(sync)}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def reservation_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    modules = ROLE_MODULES.get(current_staff.role, [])
    # Lecture seule des dossiers pour les modules qui les affichent sans les gerer : Rapports et
    # Validations (Comptable : statistiques et choix du sejour concerne par un remboursement).
    can_read_clients = request.method == 'GET' and bool({'Rapports', 'Validations'} & set(modules))
    if 'Reservations' not in modules and not can_read_clients:
        return JsonResponse({'error': 'Accès réservé à la Réception ou à la Direction.'}, status=403)

    if request.method == 'GET':
        reservations = current_staff.establishment.reservations.select_related('guest', 'room', 'room__category').prefetch_related(
            Prefetch('folio_charges', queryset=FolioCharge.objects.select_related('created_by')),
        )
        return JsonResponse({'reservations': [_reservation_payload(reservation) for reservation in reservations]})

    data = _payload(request)
    guest_name = (data.get('guest_name') or '').strip()
    guest_phone = (data.get('guest_phone') or '').strip()
    guest_email = (data.get('guest_email') or '').strip().lower()
    guest_company = (data.get('guest_company') or data.get('company') or '').strip()
    guest_sex = (data.get('guest_sex') or '').strip()
    guest_birth_date = (data.get('guest_birth_date') or '').strip()
    guest_birth_place = (data.get('guest_birth_place') or '').strip()
    guest_nationality = (data.get('guest_nationality') or '').strip()
    guest_profession = (data.get('guest_profession') or '').strip()
    guest_origin_address = (data.get('guest_origin_address') or '').strip()
    guest_origin_country = (data.get('guest_origin_country') or '').strip()
    guest_origin_city = (data.get('guest_origin_city') or '').strip()
    guest_residence_address = (data.get('guest_residence_address') or '').strip()
    guest_planned_destination = (data.get('guest_planned_destination') or '').strip()
    guest_identity_type = (data.get('guest_identity_type') or '').strip()
    guest_identity_number = (data.get('guest_identity_number') or '').strip()
    guest_passport_number = (data.get('guest_passport_number') or '').strip()
    guest_identity_issuing_country = (data.get('guest_identity_issuing_country') or '').strip()
    guest_identity_expiry_date = (data.get('guest_identity_expiry_date') or '').strip()
    guest_emergency_contact_name = (data.get('guest_emergency_contact_name') or '').strip()
    guest_emergency_contact_phone = (data.get('guest_emergency_contact_phone') or '').strip()
    guest_emergency_contact_relationship = (data.get('guest_emergency_contact_relationship') or '').strip()
    guest_fiscal_identifier = (data.get('guest_fiscal_identifier') or '').strip()
    room_id = data.get('room_id')
    arrival_date = data.get('arrival_date')
    expected_arrival_time = (data.get('expected_arrival_time') or '').strip()
    departure_date = data.get('departure_date')
    try:
        guest_count = int(data.get('guest_count') or 1)
        adult_count = int(data.get('adult_count') if data.get('adult_count') is not None else guest_count)
        child_count = int(data.get('child_count') or 0)
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Le nombre d adultes ou d enfants est invalide.'}, status=400)
    stay_purpose = (data.get('stay_purpose') or '').strip()[:160]
    notes = (data.get('notes') or '').strip()[:240]
    vat_enabled = data.get('vat_enabled', True) is not False
    if adult_count < 1 or child_count < 0 or adult_count + child_count > 20:
        return JsonResponse({'error': 'Il faut au moins un adulte et 20 personnes au maximum.'}, status=400)
    guest_count = adult_count + child_count
    deposit = data.get('deposit') or 0
    negotiated_rate = data.get('negotiated_rate')
    discount = data.get('discount') or 0
    source = data.get('source') or Reservation.ReservationSource.WALK_IN

    if guest_sex and guest_sex not in Guest.Sex.values:
        return JsonResponse({'error': 'Sexe invalide.'}, status=400)
    try:
        parsed_birth_date = date.fromisoformat(guest_birth_date) if guest_birth_date else None
    except ValueError:
        return JsonResponse({'error': 'Date de naissance invalide.'}, status=400)
    try:
        parsed_identity_expiry_date = date.fromisoformat(guest_identity_expiry_date) if guest_identity_expiry_date else None
    except ValueError:
        return JsonResponse({'error': 'Date d expiration du document invalide.'}, status=400)

    if not guest_name:
        return JsonResponse({'error': 'Le nom du client est obligatoire.'}, status=400)
    if source not in Reservation.ReservationSource.values:
        return JsonResponse({'error': 'Source de réservation invalide.'}, status=400)

    try:
        room = current_staff.establishment.rooms.get(id=room_id)
    except (Room.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'error': 'Chambre invalide pour cet hôtel.'}, status=400)
    if room.status not in {Room.RoomStatus.AVAILABLE, Room.RoomStatus.CLEANING}:
        return JsonResponse({'error': 'Cette chambre n est pas disponible.'}, status=409)

    try:
        arrival = date.fromisoformat(arrival_date)
        departure = date.fromisoformat(departure_date)
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Dates de séjour invalides.'}, status=400)
    try:
        parsed_expected_arrival_time = time.fromisoformat(expected_arrival_time) if expected_arrival_time else None
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Heure d arrivée invalide.'}, status=400)
    if departure <= arrival:
        return JsonResponse({'error': 'La date de départ doit être après la date d arrivée.'}, status=400)
    if _room_has_overlap(room, arrival, departure):
        return JsonResponse({'error': 'Cette chambre est déjà réservée sur cette période.'}, status=409)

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
        return JsonResponse({'error': 'Tarif ou réduction invalide.'}, status=400)

    nights = (departure - arrival).days
    effective_rate = negotiated_rate if negotiated_rate is not None else room.category.nightly_rate
    if discount < 0 or (negotiated_rate is not None and negotiated_rate < 0):
        return JsonResponse({'error': 'Tarif et reduction doivent etre positifs ou nuls.'}, status=400)
    if discount > effective_rate * nights:
        return JsonResponse({'error': 'La reduction depasse le prix total de l hebergement.'}, status=400)

    guest = Guest.objects.create(
        establishment=current_staff.establishment,
        full_name=guest_name,
        phone=guest_phone,
        email=guest_email,
        company=guest_company,
        sex=guest_sex,
        birth_date=parsed_birth_date,
        birth_place=guest_birth_place,
        nationality=guest_nationality,
        profession=guest_profession,
        origin_address=guest_origin_address,
        origin_country=guest_origin_country,
        origin_city=guest_origin_city,
        residence_address=guest_residence_address,
        planned_destination=guest_planned_destination,
        identity_type=guest_identity_type,
        identity_number=guest_identity_number,
        passport_number=guest_passport_number,
        identity_issuing_country=guest_identity_issuing_country,
        identity_expiry_date=parsed_identity_expiry_date,
        emergency_contact_name=guest_emergency_contact_name,
        emergency_contact_phone=guest_emergency_contact_phone,
        emergency_contact_relationship=guest_emergency_contact_relationship,
        fiscal_identifier=guest_fiscal_identifier,
    )
    reservation = Reservation.objects.create(
        establishment=current_staff.establishment,
        guest=guest,
        room=room,
        arrival_date=arrival,
        expected_arrival_time=parsed_expected_arrival_time,
        departure_date=departure,
        guest_count=guest_count,
        adult_count=adult_count,
        child_count=child_count,
        stay_purpose=stay_purpose,
        notes=notes,
        vat_enabled=vat_enabled,
        nightly_rate=room.category.nightly_rate,
        negotiated_rate=negotiated_rate,
        discount=discount,
        deposit=deposit,
        currency=room.category.currency,
        source=source,
        status=Reservation.ReservationStatus.CONFIRMED,
    )
    if deposit > 0:
        FolioCharge.objects.create(
            reservation=reservation,
            service=FolioCharge.Service.DEPOSIT,
            description='Acompte a la reservation',
            amount=deposit,
            currency=reservation.currency,
            created_by=request.user,
        )
        _write_audit(current_staff.establishment, request.user, AuditLog.Action.PAYMENT, 'FolioCharge', f'Acompte a la reservation: {deposit} {reservation.currency}', reservation.id, request=request)

    return JsonResponse({'reservation': _reservation_payload(reservation)}, status=201)


@csrf_exempt
@require_http_methods(['POST'])
def group_reservation_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reservations' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé à la Réception ou à la Direction.'}, status=403)

    data = _payload(request)
    establishment = current_staff.establishment
    group_name = (data.get('group_name') or '').strip()
    contact_name = (data.get('contact_name') or '').strip()
    contact_phone = (data.get('contact_phone') or '').strip()
    contact_email = (data.get('contact_email') or '').strip().lower()
    arrival_date = data.get('arrival_date')
    departure_date = data.get('departure_date')
    room_ids = data.get('room_ids') or []
    source = data.get('source') or Reservation.ReservationSource.PHONE
    if not group_name or not contact_name or not room_ids:
        return JsonResponse({'error': 'Nom du groupe, contact et chambres sont obligatoires.'}, status=400)
    if source not in Reservation.ReservationSource.values:
        return JsonResponse({'error': 'Source de réservation invalide.'}, status=400)
    try:
        arrival = date.fromisoformat(arrival_date)
        departure = date.fromisoformat(departure_date)
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Dates de séjour invalides.'}, status=400)
    if departure <= arrival:
        return JsonResponse({'error': 'La date de départ doit être après la date d arrivée.'}, status=400)
    try:
        room_ids = [int(room_id) for room_id in room_ids]
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Chambres invalides.'}, status=400)
    if len(room_ids) != len(set(room_ids)):
        return JsonResponse({'error': 'Une chambre ne peut apparaitre qu une fois.'}, status=400)

    with transaction.atomic():
        rooms = list(establishment.rooms.select_for_update().select_related('category').filter(id__in=room_ids))
        if len(rooms) != len(room_ids):
            return JsonResponse({'error': 'Une ou plusieurs chambres n appartiennent pas à cet hôtel.'}, status=400)
        unavailable = [room.number for room in rooms if room.status not in {Room.RoomStatus.AVAILABLE, Room.RoomStatus.CLEANING}]
        conflicts = [room.number for room in rooms if _room_has_overlap(room, arrival, departure)]
        if unavailable or conflicts:
            details = ', '.join(unavailable + conflicts)
            return JsonResponse({'error': f'Chambres indisponibles ou déjà reservees : {details}.'}, status=409)
        group = GroupBooking.objects.create(
            establishment=establishment,
            group_name=group_name,
            contact_name=contact_name,
            contact_phone=contact_phone,
            contact_email=contact_email,
            created_by=request.user,
        )
        reservations = []
        for room in rooms:
            guest = Guest.objects.create(establishment=establishment, full_name=contact_name, phone=contact_phone, email=contact_email)
            reservations.append(Reservation.objects.create(
                establishment=establishment,
                guest=guest,
                room=room,
                arrival_date=arrival,
                departure_date=departure,
                nightly_rate=room.category.nightly_rate,
                currency=room.category.currency,
                source=source,
                status=Reservation.ReservationStatus.CONFIRMED,
                group_booking=group,
            ))
    _write_audit(establishment, request.user, AuditLog.Action.CREATE, 'GroupBooking', f'Dossier groupe cree: {group.group_name}', group.id, request=request)
    _notify(establishment, 'Dossier groupe cree', f'{group.group_name} - {len(reservations)} chambre(s)', Notification.NotificationType.RESERVATION, Notification.Priority.NORMAL)
    return JsonResponse({'group_booking': {'id': group.id, 'name': group.group_name, 'reservation_ids': [reservation.id for reservation in reservations]}}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST', 'PATCH'])
def waiting_list_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reservations' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé à la Réception ou à la Direction.'}, status=403)

    establishment = current_staff.establishment
    if request.method == 'GET':
        entries = establishment.waiting_list_entries.all()
        return JsonResponse({'waiting_list': [_waiting_list_payload(entry) for entry in entries]})

    data = _payload(request)
    if request.method == 'PATCH':
        try:
            entry = establishment.waiting_list_entries.get(id=data.get('id'))
        except (WaitingListEntry.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Entrée de liste d attente introuvable.'}, status=404)
        status = data.get('status')
        if status not in WaitingListEntry.Status.values:
            return JsonResponse({'error': 'Statut de liste d attente invalide.'}, status=400)
        entry.status = status
        if data.get('notes') is not None:
            entry.notes = (data.get('notes') or '').strip()
        entry.save(update_fields=['status', 'notes', 'updated_at'])
        _write_audit(establishment, request.user, AuditLog.Action.UPDATE, 'WaitingListEntry', f'Liste attente: {entry.guest_name} - {entry.get_status_display()}', entry.id, request=request)
        return JsonResponse({'waiting_list_entry': _waiting_list_payload(entry)})

    guest_name = (data.get('guest_name') or '').strip()
    guest_phone = (data.get('guest_phone') or '').strip()
    guest_email = (data.get('guest_email') or '').strip().lower()
    company = (data.get('company') or '').strip()
    room_category = (data.get('room_category') or '').strip()
    rooms_count = data.get('rooms_count') or 1
    notes = (data.get('notes') or '').strip()
    try:
        arrival = date.fromisoformat(data.get('arrival_date'))
        departure = date.fromisoformat(data.get('departure_date'))
        rooms_count = int(rooms_count)
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Dates ou nombre de chambres invalides.'}, status=400)
    if not guest_name:
        return JsonResponse({'error': 'Le nom du client est obligatoire.'}, status=400)
    if departure <= arrival:
        return JsonResponse({'error': 'La date de départ doit être après la date d arrivée.'}, status=400)
    if rooms_count < 1:
        return JsonResponse({'error': 'Le nombre de chambres doit être positif.'}, status=400)

    entry = WaitingListEntry.objects.create(
        establishment=establishment,
        guest_name=guest_name,
        guest_phone=guest_phone,
        guest_email=guest_email,
        company=company,
        room_category=room_category,
        arrival_date=arrival,
        departure_date=departure,
        rooms_count=rooms_count,
        notes=notes,
        created_by=request.user,
    )
    _write_audit(establishment, request.user, AuditLog.Action.CREATE, 'WaitingListEntry', f'Ajout liste attente: {entry.guest_name}', entry.id, request=request)
    _notify(establishment, 'Liste d attente', f'{entry.guest_name} - {entry.rooms_count} chambre(s)', Notification.NotificationType.RESERVATION, Notification.Priority.NORMAL)
    return JsonResponse({'waiting_list_entry': _waiting_list_payload(entry)}, status=201)


@csrf_exempt
@require_http_methods(['PATCH', 'DELETE'])
def reservation_detail(request, reservation_id):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reservations' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé à la Réception ou à la Direction.'}, status=403)

    reservation = get_object_or_404(
        Reservation.objects.select_related('room', 'guest', 'room__category').prefetch_related(Prefetch('folio_charges', queryset=FolioCharge.objects.select_related('created_by')), 'key_cards'),
        id=reservation_id,
        establishment=current_staff.establishment,
    )
    previous_room = reservation.room

    if request.method == 'DELETE':
        if reservation.status == Reservation.ReservationStatus.CHECKED_IN:
            return JsonResponse({'error': 'Impossible d annuler un séjour déjà en check-in.'}, status=409)
        reservation.status = Reservation.ReservationStatus.CANCELED
        reservation.save(update_fields=['status'])
        return JsonResponse({'reservation': _reservation_payload(reservation)})

    data = _payload(request)
    guest_name = (data.get('guest_name') or reservation.guest.full_name).strip()
    guest_phone = (data.get('guest_phone') if data.get('guest_phone') is not None else reservation.guest.phone).strip()
    guest_email = (data.get('guest_email') if data.get('guest_email') is not None else reservation.guest.email).strip().lower()
    guest_company = (data.get('guest_company') if data.get('guest_company') is not None else data.get('company') if data.get('company') is not None else reservation.guest.company).strip()
    guest_sex = (data.get('guest_sex') if data.get('guest_sex') is not None else reservation.guest.sex).strip()
    guest_birth_date = data.get('guest_birth_date') if data.get('guest_birth_date') is not None else (reservation.guest.birth_date.isoformat() if reservation.guest.birth_date else '')
    guest_birth_place = (data.get('guest_birth_place') if data.get('guest_birth_place') is not None else reservation.guest.birth_place).strip()
    guest_nationality = (data.get('guest_nationality') if data.get('guest_nationality') is not None else reservation.guest.nationality).strip()
    guest_profession = (data.get('guest_profession') if data.get('guest_profession') is not None else reservation.guest.profession).strip()
    guest_origin_address = (data.get('guest_origin_address') if data.get('guest_origin_address') is not None else reservation.guest.origin_address).strip()
    guest_origin_country = (data.get('guest_origin_country') if data.get('guest_origin_country') is not None else reservation.guest.origin_country).strip()
    guest_origin_city = (data.get('guest_origin_city') if data.get('guest_origin_city') is not None else reservation.guest.origin_city).strip()
    guest_residence_address = (data.get('guest_residence_address') if data.get('guest_residence_address') is not None else reservation.guest.residence_address).strip()
    guest_planned_destination = (data.get('guest_planned_destination') if data.get('guest_planned_destination') is not None else reservation.guest.planned_destination).strip()
    guest_identity_type = (data.get('guest_identity_type') if data.get('guest_identity_type') is not None else reservation.guest.identity_type).strip()
    guest_identity_number = (data.get('guest_identity_number') if data.get('guest_identity_number') is not None else reservation.guest.identity_number).strip()
    guest_passport_number = (data.get('guest_passport_number') if data.get('guest_passport_number') is not None else reservation.guest.passport_number).strip()
    guest_identity_issuing_country = (data.get('guest_identity_issuing_country') if data.get('guest_identity_issuing_country') is not None else reservation.guest.identity_issuing_country).strip()
    guest_identity_expiry_date = data.get('guest_identity_expiry_date') if data.get('guest_identity_expiry_date') is not None else (reservation.guest.identity_expiry_date.isoformat() if reservation.guest.identity_expiry_date else '')
    guest_emergency_contact_name = (data.get('guest_emergency_contact_name') if data.get('guest_emergency_contact_name') is not None else reservation.guest.emergency_contact_name).strip()
    guest_emergency_contact_phone = (data.get('guest_emergency_contact_phone') if data.get('guest_emergency_contact_phone') is not None else reservation.guest.emergency_contact_phone).strip()
    guest_emergency_contact_relationship = (data.get('guest_emergency_contact_relationship') if data.get('guest_emergency_contact_relationship') is not None else reservation.guest.emergency_contact_relationship).strip()
    guest_fiscal_identifier = (data.get('guest_fiscal_identifier') if data.get('guest_fiscal_identifier') is not None else reservation.guest.fiscal_identifier).strip()
    arrival_date = data.get('arrival_date') or reservation.arrival_date.isoformat()
    expected_arrival_time = data.get('expected_arrival_time') if data.get('expected_arrival_time') is not None else (reservation.expected_arrival_time.strftime('%H:%M') if reservation.expected_arrival_time else '')
    departure_date = data.get('departure_date') or reservation.departure_date.isoformat()
    try:
        guest_count = int(data.get('guest_count') if data.get('guest_count') is not None else reservation.guest_count)
        adult_count = int(data.get('adult_count') if data.get('adult_count') is not None else reservation.adult_count)
        child_count = int(data.get('child_count') if data.get('child_count') is not None else reservation.child_count)
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Le nombre d adultes ou d enfants est invalide.'}, status=400)
    stay_purpose = (data.get('stay_purpose') if data.get('stay_purpose') is not None else reservation.stay_purpose).strip()[:160]
    notes = (data.get('notes') if data.get('notes') is not None else reservation.notes).strip()[:240]
    vat_enabled = data.get('vat_enabled') if isinstance(data.get('vat_enabled'), bool) else reservation.vat_enabled
    if adult_count < 1 or child_count < 0 or adult_count + child_count > 20:
        return JsonResponse({'error': 'Il faut au moins un adulte et 20 personnes au maximum.'}, status=400)
    guest_count = adult_count + child_count
    room_id = data.get('room_id') or reservation.room.id
    negotiated_rate = data.get('negotiated_rate')
    discount = data.get('discount') if data.get('discount') is not None else reservation.discount
    deposit = data.get('deposit') if data.get('deposit') is not None else reservation.deposit
    source = data.get('source') or reservation.source
    if guest_sex and guest_sex not in Guest.Sex.values:
        return JsonResponse({'error': 'Sexe invalide.'}, status=400)
    try:
        parsed_birth_date = date.fromisoformat(guest_birth_date) if guest_birth_date else None
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Date de naissance invalide.'}, status=400)
    try:
        parsed_identity_expiry_date = date.fromisoformat(guest_identity_expiry_date) if guest_identity_expiry_date else None
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Date d expiration du document invalide.'}, status=400)
    if source not in Reservation.ReservationSource.values:
        return JsonResponse({'error': 'Source de réservation invalide.'}, status=400)

    try:
        arrival = date.fromisoformat(arrival_date)
        departure = date.fromisoformat(departure_date)
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Dates de séjour invalides.'}, status=400)
    try:
        parsed_expected_arrival_time = time.fromisoformat(expected_arrival_time) if expected_arrival_time else None
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Heure d arrivée invalide.'}, status=400)
    if departure <= arrival:
        return JsonResponse({'error': 'La date de départ doit être après la date d arrivée.'}, status=400)
    try:
        room = current_staff.establishment.rooms.get(id=room_id)
    except (Room.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'error': 'Chambre invalide pour cet hôtel.'}, status=400)
    if room.id != reservation.room_id and room.status not in {Room.RoomStatus.AVAILABLE, Room.RoomStatus.CLEANING}:
        return JsonResponse({'error': 'La nouvelle chambre n est pas disponible.'}, status=409)
    if _room_has_overlap(room, arrival, departure, exclude_id=reservation.id):
        return JsonResponse({'error': 'Cette chambre est déjà réservée sur cette période.'}, status=409)
    try:
        discount = _money(discount)
        deposit = _money(deposit)
        negotiated_rate = _money(negotiated_rate) if negotiated_rate not in {None, ''} else None
    except (InvalidOperation, ValueError):
        return JsonResponse({'error': 'Tarif ou réduction invalide.'}, status=400)
    if deposit < 0:
        return JsonResponse({'error': 'Acompte invalide.'}, status=400)
    effective_rate = negotiated_rate if negotiated_rate is not None else (room.category.nightly_rate if room.id != reservation.room_id else reservation.nightly_rate)
    if discount < 0 or (negotiated_rate is not None and negotiated_rate < 0):
        return JsonResponse({'error': 'Tarif et reduction doivent etre positifs ou nuls.'}, status=400)
    if discount > effective_rate * (departure - arrival).days:
        return JsonResponse({'error': 'La reduction depasse le prix total de l hebergement.'}, status=400)
    previous_deposit = reservation.deposit

    reservation.guest.full_name = guest_name
    reservation.guest.phone = guest_phone
    reservation.guest.email = guest_email
    reservation.guest.company = guest_company
    reservation.guest.sex = guest_sex
    reservation.guest.birth_date = parsed_birth_date
    reservation.guest.birth_place = guest_birth_place
    reservation.guest.nationality = guest_nationality
    reservation.guest.profession = guest_profession
    reservation.guest.origin_address = guest_origin_address
    reservation.guest.origin_country = guest_origin_country
    reservation.guest.origin_city = guest_origin_city
    reservation.guest.residence_address = guest_residence_address
    reservation.guest.planned_destination = guest_planned_destination
    reservation.guest.identity_type = guest_identity_type
    reservation.guest.identity_number = guest_identity_number
    reservation.guest.passport_number = guest_passport_number
    reservation.guest.identity_issuing_country = guest_identity_issuing_country
    reservation.guest.identity_expiry_date = parsed_identity_expiry_date
    reservation.guest.emergency_contact_name = guest_emergency_contact_name
    reservation.guest.emergency_contact_phone = guest_emergency_contact_phone
    reservation.guest.emergency_contact_relationship = guest_emergency_contact_relationship
    reservation.guest.fiscal_identifier = guest_fiscal_identifier
    reservation.guest.save(update_fields=['full_name', 'phone', 'email', 'company', 'sex', 'birth_date', 'birth_place', 'nationality', 'profession', 'origin_address', 'origin_country', 'origin_city', 'residence_address', 'planned_destination', 'identity_type', 'identity_number', 'passport_number', 'identity_issuing_country', 'identity_expiry_date', 'emergency_contact_name', 'emergency_contact_phone', 'emergency_contact_relationship', 'fiscal_identifier'])
    reservation.arrival_date = arrival
    reservation.expected_arrival_time = parsed_expected_arrival_time
    reservation.departure_date = departure
    reservation.guest_count = guest_count
    reservation.adult_count = adult_count
    reservation.child_count = child_count
    reservation.stay_purpose = stay_purpose
    reservation.notes = notes
    reservation.vat_enabled = vat_enabled
    reservation.room = room
    reservation.negotiated_rate = negotiated_rate
    reservation.discount = discount
    reservation.deposit = deposit
    reservation.source = source
    reservation.save(update_fields=['arrival_date', 'expected_arrival_time', 'departure_date', 'guest_count', 'adult_count', 'child_count', 'stay_purpose', 'notes', 'vat_enabled', 'room', 'negotiated_rate', 'discount', 'deposit', 'source'])
    # L'acompte modifie ici (champ direct sur la reservation) doit aussi apparaitre comme une
    # ecriture folio datee et attribuee, sinon il n'est jamais compte dans le "montant journalier"
    # du receptionniste ni dans l'historique de service (voir _folio_summary : le champ deposit
    # reste la seule source du total encaisse, cette ecriture est purement une trace d'audit).
    deposit_delta = deposit - previous_deposit
    if deposit_delta > 0:
        FolioCharge.objects.create(
            reservation=reservation,
            service=FolioCharge.Service.DEPOSIT,
            description='Acompte complementaire',
            amount=deposit_delta,
            currency=reservation.currency,
            created_by=request.user,
        )
        _write_audit(current_staff.establishment, request.user, AuditLog.Action.PAYMENT, 'FolioCharge', f'Acompte complementaire: {deposit_delta} {reservation.currency}', reservation.id, request=request)
    elif deposit_delta < 0:
        FolioCharge.objects.create(
            reservation=reservation,
            service=FolioCharge.Service.REFUND,
            description='Correction de l acompte',
            amount=-deposit_delta,
            currency=reservation.currency,
            created_by=request.user,
        )
        _write_audit(current_staff.establishment, request.user, AuditLog.Action.PAYMENT, 'FolioCharge', f'Correction de l acompte: {-deposit_delta} {reservation.currency}', reservation.id, request=request)
    if reservation.status == Reservation.ReservationStatus.CHECKED_IN and previous_room.id != room.id:
        previous_room.status = Room.RoomStatus.CLEANING
        previous_room.housekeeping_status = Room.HousekeepingStatus.DIRTY
        previous_room.save(update_fields=['status', 'housekeeping_status'])
        room.status = Room.RoomStatus.OCCUPIED
        room.housekeeping_status = Room.HousekeepingStatus.INSPECTED
        room.save(update_fields=['status', 'housekeeping_status'])
    if deposit_delta != 0:
        reservation.refresh_from_db()
    return JsonResponse({'reservation': _reservation_payload(reservation)})


@csrf_exempt
@require_http_methods(['POST'])
def reservation_status(request, reservation_id):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reception' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé à la Réception ou à la Direction.'}, status=403)

    reservation = get_object_or_404(
        Reservation.objects.select_related('room', 'guest', 'room__category'),
        id=reservation_id,
        establishment=current_staff.establishment,
    )
    data = _payload(request)
    action = (data.get('action') or '').strip()

    if action == 'confirm':
        if reservation.status != Reservation.ReservationStatus.PENDING:
            return JsonResponse({'error': 'Seules les réservations en attente peuvent être confirmées.'}, status=409)
        reservation.status = Reservation.ReservationStatus.CONFIRMED
        reservation.save(update_fields=['status'])
        return JsonResponse({'reservation': _reservation_payload(reservation), 'room_stats': _room_stats(current_staff.establishment)})

    if action == 'check_in':
        if reservation.status not in {Reservation.ReservationStatus.CONFIRMED, Reservation.ReservationStatus.PENDING}:
            return JsonResponse({'error': 'Cette réservation ne peut pas passer en check-in.'}, status=409)
        if reservation.room.status != Room.RoomStatus.AVAILABLE:
            return JsonResponse({'error': 'La chambre n est pas disponible.'}, status=409)
        reservation.status = Reservation.ReservationStatus.CHECKED_IN
        if not reservation.police_registered_at:
            reservation.police_registered_at = timezone.now()
            reservation.police_registered_by = request.user.get_full_name() or request.user.username
        if not reservation.guest_access_code:
            reservation.guest_access_code = _generate_guest_access_code(current_staff.establishment)
        reservation.room.status = Room.RoomStatus.OCCUPIED
        reservation.room.housekeeping_status = Room.HousekeepingStatus.INSPECTED
        reservation.room.save(update_fields=['status', 'housekeeping_status'])
        reservation.save(update_fields=['status', 'guest_access_code', 'police_registered_at', 'police_registered_by'])
        return JsonResponse({'reservation': _reservation_payload(reservation), 'room_stats': _room_stats(current_staff.establishment)})

    if action == 'check_out':
        if reservation.status != Reservation.ReservationStatus.CHECKED_IN:
            return JsonResponse({'error': 'Cette réservation n est pas en séjour.'}, status=409)
        if _folio_summary(reservation)['balance'] > 0 and current_staff.role != StaffMember.Role.MANAGER:
            return JsonResponse({'error': 'Le solde doit être encaissé avant le check-out.'}, status=409)
        reservation.status = Reservation.ReservationStatus.CHECKED_OUT
        if not reservation.invoice_number:
            reservation.invoice_number = f"INV-{current_staff.establishment.slug[:8].upper()}-{timezone.localdate():%Y%m%d}-{reservation.id:06d}"
        reservation.room.status = Room.RoomStatus.CLEANING
        reservation.room.housekeeping_status = Room.HousekeepingStatus.DIRTY
        reservation.room.save(update_fields=['status', 'housekeeping_status'])
        reservation.save(update_fields=['status', 'invoice_number'])
        reservation.key_cards.filter(status=KeyCard.CardStatus.ACTIVE).update(status=KeyCard.CardStatus.DISABLED)
        # Affectation automatique du nettoyage a une gouvernante libre (voir
        # _auto_assign_checkout_cleaning) : si toutes sont occupees, la chambre reste en
        # attente et la Direction est prevenue.
        _auto_assign_checkout_cleaning(current_staff.establishment, reservation.room, request.user)
        return JsonResponse({'reservation': _reservation_payload(reservation), 'room_stats': _room_stats(current_staff.establishment)})

    if action == 'no_show':
        if reservation.status not in {Reservation.ReservationStatus.PENDING, Reservation.ReservationStatus.CONFIRMED}:
            return JsonResponse({'error': 'Seules les réservations attendues peuvent être marquees no-show.'}, status=409)
        reservation.status = Reservation.ReservationStatus.NO_SHOW
        reservation.no_show_at = timezone.now()
        reservation.save(update_fields=['status', 'no_show_at'])
        _write_audit(current_staff.establishment, request.user, AuditLog.Action.CANCEL, 'Reservation', f'No-show: {reservation.guest.full_name}', reservation.id, request=request)
        return JsonResponse({'reservation': _reservation_payload(reservation), 'room_stats': _room_stats(current_staff.establishment)})

    if action == 'extend':
        if reservation.status not in {Reservation.ReservationStatus.CONFIRMED, Reservation.ReservationStatus.CHECKED_IN}:
            return JsonResponse({'error': 'Cette réservation ne peut pas être prolongee.'}, status=409)
        try:
            new_departure = date.fromisoformat(data.get('departure_date'))
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Nouvelle date de départ invalide.'}, status=400)
        if new_departure <= reservation.departure_date:
            return JsonResponse({'error': 'La prolongation doit être après le départ actuel.'}, status=400)
        if _room_has_overlap(reservation.room, reservation.arrival_date, new_departure, exclude_id=reservation.id):
            return JsonResponse({'error': 'La chambre est déjà réservée sur la période de prolongation.'}, status=409)
        reservation.departure_date = new_departure
        reservation.actual_departure_date = None
        reservation.save(update_fields=['departure_date', 'actual_departure_date'])
        _write_audit(current_staff.establishment, request.user, AuditLog.Action.UPDATE, 'Reservation', f'Prolongation jusqu au {new_departure.isoformat()}: {reservation.guest.full_name}', reservation.id, request=request)
        return JsonResponse({'reservation': _reservation_payload(reservation), 'room_stats': _room_stats(current_staff.establishment)})

    if action == 'early_departure':
        if reservation.status != Reservation.ReservationStatus.CHECKED_IN:
            return JsonResponse({'error': 'Seul un séjour en check-in peut avoir un départ anticipé.'}, status=409)
        try:
            actual_departure = date.fromisoformat(data.get('actual_departure_date'))
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Date de départ anticipé invalide.'}, status=400)
        if actual_departure < reservation.arrival_date or actual_departure > reservation.departure_date:
            return JsonResponse({'error': 'Le départ anticipé doit rester dans la période du séjour.'}, status=400)
        # Solde calcule sur le sejour RACCOURCI (nuits reellement passees), et non plus sur le sejour
        # initial complet : sinon un client ayant regle exactement ses nuits restait bloque.
        initial_departure = reservation.departure_date
        reservation.departure_date = max(actual_departure, reservation.arrival_date + timedelta(days=1))
        shortened_balance = _folio_summary(reservation)['balance']
        reservation.departure_date = initial_departure
        if shortened_balance > 0 and current_staff.role != StaffMember.Role.MANAGER:
            return JsonResponse({'error': 'Le solde doit être encaissé avant le départ anticipé.'}, status=409)
        reservation.actual_departure_date = actual_departure
        reservation.departure_date = actual_departure
        reservation.status = Reservation.ReservationStatus.CHECKED_OUT
        reservation.room.status = Room.RoomStatus.CLEANING
        reservation.room.housekeeping_status = Room.HousekeepingStatus.DIRTY
        reservation.room.save(update_fields=['status', 'housekeeping_status'])
        reservation.save(update_fields=['actual_departure_date', 'departure_date', 'status'])
        reservation.key_cards.filter(status=KeyCard.CardStatus.ACTIVE).update(status=KeyCard.CardStatus.DISABLED)
        _write_audit(current_staff.establishment, request.user, AuditLog.Action.CHECK_OUT, 'Reservation', f'Depart anticipe le {actual_departure.isoformat()}: {reservation.guest.full_name}', reservation.id, request=request)
        _auto_assign_checkout_cleaning(current_staff.establishment, reservation.room, request.user)
        return JsonResponse({'reservation': _reservation_payload(reservation), 'room_stats': _room_stats(current_staff.establishment)})

    return JsonResponse({'error': 'Action réservation invalide.'}, status=400)


@csrf_exempt
@require_http_methods(['POST'])
def folio_charge_collection(request, reservation_id):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reception' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé à la Réception ou à la Direction.'}, status=403)

    reservation = get_object_or_404(
        Reservation.objects.select_related('room', 'guest', 'room__category').prefetch_related(Prefetch('folio_charges', queryset=FolioCharge.objects.select_related('created_by')), 'key_cards'),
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
        created_by=request.user,
    )
    reservation.refresh_from_db()
    _write_audit(current_staff.establishment, request.user, AuditLog.Action.PAYMENT if service in {FolioCharge.Service.PAYMENT, FolioCharge.Service.REFUND} else AuditLog.Action.UPDATE, 'FolioCharge', f'{description}: {amount} {reservation.currency}', reservation.id, request=request)
    return JsonResponse({'reservation': _reservation_payload(reservation)}, status=201)


@csrf_exempt
@require_http_methods(['POST'])
def reservation_document_collection(request, reservation_id):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reception' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé à la Réception ou à la Direction.'}, status=403)
    reservation = get_object_or_404(Reservation.objects.select_related('room', 'guest'), id=reservation_id, establishment=current_staff.establishment)
    data = _payload(request)
    document_type = (data.get('document_type') or '').strip()
    file_name = (data.get('file_name') or '').strip()
    storage_reference = (data.get('storage_reference') or '').strip()
    notes = (data.get('notes') or '').strip()
    if not document_type or not file_name:
        return JsonResponse({'error': 'Type et nom du document obligatoires.'}, status=400)
    document = ReservationDocument.objects.create(reservation=reservation, document_type=document_type, file_name=file_name, storage_reference=storage_reference, notes=notes, uploaded_by=request.user)
    _write_audit(current_staff.establishment, request.user, AuditLog.Action.CREATE, 'ReservationDocument', f'Document ajoute: {document.file_name}', document.id, request=request)
    reservation.refresh_from_db()
    return JsonResponse({'document_id': document.id, 'reservation': _reservation_payload(reservation)}, status=201)


@csrf_exempt
@require_http_methods(['POST'])
def reservation_occupant_collection(request, reservation_id):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reception' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé à la Réception ou à la Direction.'}, status=403)
    reservation = get_object_or_404(Reservation.objects.select_related('room', 'guest'), id=reservation_id, establishment=current_staff.establishment)
    data = _payload(request)
    full_name = (data.get('full_name') or '').strip()
    if not full_name:
        return JsonResponse({'error': 'Nom de l occupant obligatoire.'}, status=400)
    occupant = ReservationOccupant.objects.create(
        reservation=reservation,
        full_name=full_name,
        relationship=(data.get('relationship') or '').strip(),
        phone=(data.get('phone') or '').strip(),
        id_reference=(data.get('id_reference') or '').strip(),
        is_primary=bool(data.get('is_primary')),
    )
    _write_audit(current_staff.establishment, request.user, AuditLog.Action.CREATE, 'ReservationOccupant', f'Occupant ajoute: {occupant.full_name}', occupant.id, request=request)
    reservation.refresh_from_db()
    return JsonResponse({'occupant_id': occupant.id, 'reservation': _reservation_payload(reservation)}, status=201)


@csrf_exempt
@require_http_methods(['POST'])
def reservation_message_collection(request, reservation_id):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reception' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé à la Réception ou à la Direction.'}, status=403)
    reservation = get_object_or_404(Reservation.objects.select_related('room', 'guest'), id=reservation_id, establishment=current_staff.establishment)
    data = _payload(request)
    message_type = data.get('message_type') or GuestMessage.MessageType.CUSTOM
    if message_type not in GuestMessage.MessageType.values:
        return JsonResponse({'error': 'Type de message invalide.'}, status=400)
    subject = (data.get('subject') or '').strip()
    body = (data.get('body') or '').strip()
    if not subject:
        subject = 'Confirmation de reservation' if message_type == GuestMessage.MessageType.CONFIRMATION else 'Rappel de sejour'
    if not body:
        body = f'Bonjour {reservation.guest.full_name}, votre sejour en chambre {reservation.room.number} est prevu du {reservation.arrival_date.isoformat()} au {reservation.departure_date.isoformat()}.'
    message = GuestMessage.objects.create(
        reservation=reservation,
        message_type=message_type,
        channel=data.get('channel') or 'internal',
        recipient=(data.get('recipient') or reservation.guest.email or reservation.guest.phone or '').strip(),
        subject=subject,
        body=body,
        sent_by=request.user,
    )
    _write_audit(current_staff.establishment, request.user, AuditLog.Action.CREATE, 'GuestMessage', f'Message client: {message.get_message_type_display()}', message.id, request=request)
    reservation.refresh_from_db()
    return JsonResponse({'message_id': message.id, 'reservation': _reservation_payload(reservation)}, status=201)


@csrf_exempt
@require_http_methods(['POST'])
def key_card_collection(request, reservation_id):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reception' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé à la Réception ou à la Direction.'}, status=403)

    reservation = get_object_or_404(
        Reservation.objects.select_related('room', 'guest', 'room__category').prefetch_related(Prefetch('folio_charges', queryset=FolioCharge.objects.select_related('created_by')), 'key_cards'),
        id=reservation_id,
        establishment=current_staff.establishment,
    )
    if reservation.status != Reservation.ReservationStatus.CHECKED_IN:
        return JsonResponse({'error': 'La carte RFID se créé après check-in.'}, status=409)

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
        return JsonResponse({'error': 'Accès réservé à la Réception ou à la Direction.'}, status=403)

    card = get_object_or_404(
        KeyCard.objects.select_related('reservation', 'reservation__establishment'),
        id=card_id,
        reservation__establishment=current_staff.establishment,
    )
    card.status = KeyCard.CardStatus.DISABLED
    card.save(update_fields=['status'])
    reservation = Reservation.objects.select_related('room', 'guest', 'room__category').prefetch_related(Prefetch('folio_charges', queryset=FolioCharge.objects.select_related('created_by')), 'key_cards').get(id=card.reservation_id)
    return JsonResponse({'reservation': _reservation_payload(reservation)})


@csrf_exempt
@require_http_methods(['GET'])
def reception_today(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reception' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé à la Réception ou à la Direction.'}, status=403)
    today = timezone.localdate()
    reservations = current_staff.establishment.reservations.select_related('guest', 'room', 'room__category').prefetch_related(Prefetch('folio_charges', queryset=FolioCharge.objects.select_related('created_by')), 'key_cards', 'documents', 'occupants', 'guest_messages')
    arrivals = reservations.filter(arrival_date=today).exclude(status__in=[Reservation.ReservationStatus.CHECKED_OUT, Reservation.ReservationStatus.NO_SHOW, Reservation.ReservationStatus.CANCELED])
    departures = reservations.filter(departure_date=today).exclude(status__in=[Reservation.ReservationStatus.CHECKED_OUT, Reservation.ReservationStatus.NO_SHOW, Reservation.ReservationStatus.CANCELED])
    alerts = []
    for reservation in arrivals:
        if reservation.folio_charges.count() == 0 and reservation.deposit == 0:
            alerts.append({'reservation_id': reservation.id, 'level': 'normal', 'message': f'Arrivée sans acompte : {reservation.guest.full_name}'})
    for reservation in departures:
        balance = _folio_summary(reservation)['balance']
        if balance > 0:
            alerts.append({'reservation_id': reservation.id, 'level': 'high', 'message': f'Solde ouvert avant départ : {reservation.guest.full_name} ({balance} {reservation.currency})'})
    return JsonResponse({
        'date': today.isoformat(),
        'arrivals': [_reservation_payload(reservation) for reservation in arrivals],
        'departures': [_reservation_payload(reservation) for reservation in departures],
        'alerts': alerts,
    })


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def reception_handover_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reception' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé à la Réception ou à la Direction.'}, status=403)
    establishment = current_staff.establishment
    if request.method == 'GET':
        return JsonResponse({'handovers': [_handover_payload(handover) for handover in establishment.reception_handovers.select_related('created_by')[:20]]})
    data = _payload(request)
    shift_label = (data.get('shift_label') or '').strip()
    notes = (data.get('notes') or '').strip()
    if not shift_label or not notes:
        return JsonResponse({'error': 'Shift et consignes obligatoires.'}, status=400)
    handover = ReceptionHandover.objects.create(establishment=establishment, shift_label=shift_label, notes=notes, open_alerts=(data.get('open_alerts') or '').strip(), created_by=request.user)
    _write_audit(establishment, request.user, AuditLog.Action.CREATE, 'ReceptionHandover', f'Passation reception: {handover.shift_label}', handover.id, request=request)
    return JsonResponse({'handover': _handover_payload(handover)}, status=201)


# Cloture (rapport journalier) de la Gouvernante : strictement personnelle, a
# l'initiative de l'agent de housekeeping lui-meme. Contrairement a la passation
# reception (partagee entre toute l'equipe), chaque Gouvernante ne voit ici que
# ses propres clotures ; seul le Manager peut consulter celles de toute
# l'equipe (lecture seule, il ne cloture pas a la place d'un agent).
@csrf_exempt
@require_http_methods(['GET', 'POST'])
def housekeeping_closure_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'ClotureHousekeeping' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé à la Gouvernante ou à la Direction.'}, status=403)

    establishment = current_staff.establishment
    is_manager = current_staff.role == StaffMember.Role.MANAGER

    if request.method == 'GET':
        closures_qs = establishment.housekeeping_closures.select_related('staff', 'staff__user')
        if not is_manager:
            closures_qs = closures_qs.filter(staff=current_staff)
        closures = list(closures_qs[:30])
        response_data = {'closures': [_closure_payload(closure) for closure in closures]}
        if not is_manager:
            last_closure = closures[0] if closures else None
            period_start = last_closure.created_at if last_closure else None
            rooms_qs = RoomAssignment.objects.filter(
                establishment=establishment,
                assigned_to=current_staff,
                status=RoomAssignment.Status.DONE,
                completed_at__isnull=False,
            )
            requests_qs = GuestRequest.objects.filter(
                establishment=establishment,
                assigned_to=current_staff,
                status=GuestRequest.Status.DONE,
                resolved_at__isnull=False,
            )
            if period_start:
                rooms_qs = rooms_qs.filter(completed_at__gte=period_start)
                requests_qs = requests_qs.filter(resolved_at__gte=period_start)
            rooms_qs = rooms_qs.select_related('room').order_by('-completed_at')[:100]
            requests_qs = requests_qs.select_related('room').order_by('-resolved_at')[:100]
            response_data['today_summary'] = {
                'period_start': period_start.isoformat() if period_start else None,
                'rooms_done': rooms_qs.count(),
                'requests_done': requests_qs.count(),
                'room_details': [
                    {'room': item.room.number, 'completed_at': item.completed_at.isoformat()}
                    for item in rooms_qs
                ],
                'request_details': [
                    {
                        'room': item.room.number if item.room_id else '-',
                        'type': item.get_request_type_display(),
                        'resolved_at': item.resolved_at.isoformat(),
                    }
                    for item in requests_qs
                ],
            }
        return JsonResponse(response_data)

    if current_staff.role != StaffMember.Role.HOUSEKEEPING:
        return JsonResponse({'error': 'Seule la Gouvernante peut clôturer son propre service.'}, status=403)

    data = _payload(request)
    last_closure = establishment.housekeeping_closures.filter(staff=current_staff).order_by('-created_at').first()
    period_start = last_closure.created_at if last_closure else None
    rooms_qs = RoomAssignment.objects.filter(
        establishment=establishment,
        assigned_to=current_staff,
        status=RoomAssignment.Status.DONE,
        completed_at__isnull=False,
    )
    requests_qs = GuestRequest.objects.filter(
        establishment=establishment,
        assigned_to=current_staff,
        status=GuestRequest.Status.DONE,
        resolved_at__isnull=False,
    )
    if period_start:
        rooms_qs = rooms_qs.filter(completed_at__gte=period_start)
        requests_qs = requests_qs.filter(resolved_at__gte=period_start)
    closure = HousekeepingClosure.objects.create(
        establishment=establishment,
        staff=current_staff,
        rooms_done=rooms_qs.count(),
        requests_done=requests_qs.count(),
        notes=(data.get('notes') or '').strip(),
        period_start=period_start,
    )
    _write_audit(establishment, request.user, AuditLog.Action.HOUSEKEEPING, 'HousekeepingClosure', f'Cloture gouvernante: {current_staff.user.get_full_name() or current_staff.user.email}', closure.id, request=request)
    return JsonResponse({'closure': _closure_payload(closure)}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST', 'PATCH'])
def reception_cash_station_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reception' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé à la Réception ou à la Direction.'}, status=403)
    establishment = current_staff.establishment
    if request.method == 'GET':
        return JsonResponse({'cash_stations': [_cash_station_payload(station) for station in establishment.reception_cash_stations.select_related('opened_by', 'closed_by')[:30]]})
    data = _payload(request)
    if request.method == 'PATCH':
        try:
            station = establishment.reception_cash_stations.get(id=data.get('id'))
        except (ReceptionCashStation.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Poste de caisse introuvable.'}, status=404)
        if data.get('status') == ReceptionCashStation.Status.CLOSED:
            station.status = ReceptionCashStation.Status.CLOSED
            station.closed_by = request.user
            station.closed_at = timezone.now()
            station.save(update_fields=['status', 'closed_by', 'closed_at'])
            _write_audit(establishment, request.user, AuditLog.Action.UPDATE, 'ReceptionCashStation', f'Caisse fermee: {station.name}', station.id, request=request)
        return JsonResponse({'cash_station': _cash_station_payload(station)})
    name = (data.get('name') or '').strip()
    if not name:
        return JsonResponse({'error': 'Nom du poste obligatoire.'}, status=400)
    try:
        opening_float = _money(data.get('opening_float') or 0)
    except (InvalidOperation, ValueError):
        return JsonResponse({'error': 'Fond initial invalide.'}, status=400)
    station = ReceptionCashStation.objects.create(establishment=establishment, name=name, opening_float=opening_float, currency=(data.get('currency') or establishment.default_currency).upper()[:3], opened_by=request.user)
    _write_audit(establishment, request.user, AuditLog.Action.CREATE, 'ReceptionCashStation', f'Caisse ouverte: {station.name}', station.id, request=request)
    return JsonResponse({'cash_station': _cash_station_payload(station)}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def channel_manager_sync(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Reception' not in ROLE_MODULES.get(current_staff.role, []) and current_staff.role != StaffMember.Role.MANAGER:
        return JsonResponse({'error': 'Accès réservé à la Réception ou à la Direction.'}, status=403)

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
            message='Disponibilités et tarifs recalculés localement.',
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
@require_http_methods(['GET', 'POST', 'PATCH'])
def staff_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)

    if request.method == 'GET':
        staff_members = current_staff.establishment.staff_members.select_related('user')
        return JsonResponse({'staff': [_staff_payload(staff) for staff in staff_members]})

    if current_staff.role != StaffMember.Role.MANAGER:
        return JsonResponse({'error': 'Accès réservé au Manager / Directeur.'}, status=403)

    data = _payload(request)
    if request.method == 'PATCH':
        # Gestion d'un membre du personnel existant par la Direction : changer de role, desactiver /
        # reactiver le compte (depart d'un employe) ou definir un nouveau mot de passe.
        try:
            member = current_staff.establishment.staff_members.select_related('user').get(id=data.get('staff_id'))
        except (StaffMember.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Membre du personnel introuvable.'}, status=404)
        action = data.get('action')
        if member.id == current_staff.id and action in {'role', 'deactivate'}:
            return JsonResponse({'error': 'Vous ne pouvez pas modifier votre propre rôle ni désactiver votre propre compte.'}, status=400)
        member_name = member.user.get_full_name() or member.user.email
        if action == 'role':
            role = data.get('role')
            if role not in StaffMember.Role.values:
                return JsonResponse({'error': 'Rôle invalide.'}, status=400)
            member.role = role
            member.save(update_fields=['role'])
            summary = f'Rôle modifié : {member_name} -> {member.get_role_display()}'
        elif action in {'deactivate', 'activate'}:
            member.is_active = action == 'activate'
            member.save(update_fields=['is_active'])
            if not member.is_active:
                StaffSessionToken.objects.filter(staff=member).delete()
            summary = ('Compte réactivé : ' if member.is_active else 'Compte désactivé : ') + member_name
        elif action == 'password':
            password = data.get('password') or ''
            if len(password) < 8:
                return JsonResponse({'error': 'Le mot de passe doit contenir au moins 8 caractères.'}, status=400)
            member.user.set_password(password)
            member.user.save(update_fields=['password'])
            StaffSessionToken.objects.filter(staff=member).delete()
            summary = f'Mot de passe réinitialisé : {member_name}'
        else:
            return JsonResponse({'error': 'Action invalide.'}, status=400)
        _write_audit(current_staff.establishment, request.user, AuditLog.Action.UPDATE, 'StaffMember', summary, member.id, request=request)
        return JsonResponse({'staff': _staff_payload(member)})

    full_name = (data.get('name') or '').strip()
    email = (data.get('email') or '').strip().lower()
    password = data.get('password') or ''
    role = data.get('role')

    if role not in StaffMember.Role.values:
        return JsonResponse({'error': 'Rôle invalide.'}, status=400)
    if not full_name:
        return JsonResponse({'error': 'Le nom du personnel est obligatoire.'}, status=400)
    if not email:
        return JsonResponse({'error': "L'email du personnel est obligatoire."}, status=400)
    if len(password) < 8:
        return JsonResponse({'error': 'Le mot de passe doit contenir au moins 8 caractères.'}, status=400)
    if _staff_email_exists(current_staff.establishment, email):
        return JsonResponse({'error': 'Cet email est déjà utilisé.'}, status=409)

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
    _write_audit(
        current_staff.establishment,
        request.user,
        AuditLog.Action.CREATE,
        'StaffMember',
        f'Compte créé : {full_name} ({staff.get_role_display()})',
        staff.id,
        request=request,
    )

    return JsonResponse({'staff': _staff_payload(staff)}, status=201)


@csrf_exempt
@require_http_methods(['GET'])
def daily_orders_report(request):
    # Rapport journalier imprimable des commandes (Serveur/Barman, Cuisine, Direction).
    # Les ecrans operationnels POS/Cuisine ne recoivent que les 40 dernieres commandes : un rapport
    # de journee base sur ces listes serait incomplet des qu'il y a plus de 40 commandes. Cet endpoint
    # renvoie TOUTES les commandes de la date demandee (date locale de creation), en lecture seule.
    # scope=pos : toutes les commandes (Restaurant/Bar/Blanchisserie) - reserve aux roles ayant POS.
    # scope=kitchen : uniquement les commandes Restaurant - reserve aux roles ayant Cuisine.
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    scope = request.GET.get('scope') or 'pos'
    modules = ROLE_MODULES.get(current_staff.role, [])
    if scope == 'kitchen':
        if 'Cuisine' not in modules:
            return JsonResponse({'error': 'Accès réservé à la Cuisine ou à la Direction.'}, status=403)
    elif scope == 'pos':
        if 'POS' not in modules and 'Rapports' not in modules:
            return JsonResponse({'error': 'Accès réservé au Serveur / Barman ou à la Direction.'}, status=403)
    else:
        return JsonResponse({'error': 'Paramètre scope invalide (pos ou kitchen).'}, status=400)
    try:
        report_date = datetime.strptime(request.GET.get('date') or '', '%Y-%m-%d').date()
    except ValueError:
        report_date = timezone.localdate()
    orders = current_staff.establishment.pos_orders.filter(created_at__date=report_date)
    if scope == 'kitchen':
        orders = orders.filter(service=PosOrder.Service.RESTAURANT)
    orders = orders.select_related(
        'room', 'reservation', 'created_by', 'table', 'assigned_server', 'assigned_server__user',
        'assigned_housekeeper', 'assigned_housekeeper__user',
    ).prefetch_related('items', 'items__product').order_by('created_at')
    return JsonResponse({
        'date': report_date.isoformat(),
        'scope': scope,
        'orders': [_pos_order_payload(order) for order in orders],
    })


@csrf_exempt
@require_http_methods(['GET'])
def manager_period_finance(request):
    # KPIs financiers du tableau de bord Direction, pour une periode donnee
    # (jour/semaine/mois/trimestre/annee/perso). Deux choses sont corrigees ici par rapport a un
    # calcul naif cote frontend :
    # 1) Contrairement a `management_dashboard` et `pos_order_collection` (qui ne renvoient que
    #    les commandes POS les plus recentes, plafonnees a 20/40 pour rester legers sur les
    #    ecrans operationnels), cet endpoint interroge TOUTES les commandes POS de la periode
    #    demandee directement en base : aucune commande payee ou transferee sur chambre n'est
    #    ignoree, meme si l'etablissement en a plus de 20/40 sur la periode choisie.
    # 2) L'argent encaisse par la Reception (acomptes, paiements ulterieurs, reglements de note)
    #    est lu directement dans les lignes FolioCharge (DEPOSIT/PAYMENT/REFUND), a leur date
    #    reelle d'encaissement (`created_at`) - et non plus a partir de la valeur comptable
    #    figee de la note (`accommodation_total`, attribuee a la date d'arrivee). Sans ca, un
    #    paiement supplementaire encaisse APRES la creation de la reservation (via
    #    `folio_charge_collection`) n'apparaissait jamais dans aucun total du tableau de bord.
    # Voir aussi les `buckets` : memes totaux, decoupes par tranche de `bucket_days` jours (pour
    # le graphique d'evolution et les mini-courbes des KPI). Et `transactions` : le detail ligne
    # par ligne de chaque encaissement de la periode courante (journal), pour que le Manager
    # puisse voir le detail derriere le total agrege, pas seulement le chiffre du KPI.
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if current_staff.role not in {StaffMember.Role.MANAGER, StaffMember.Role.ACCOUNTANT}:
        return JsonResponse({'error': 'Accès réservé au Manager / Directeur ou au Comptable.'}, status=403)

    establishment = current_staff.establishment

    def _parse_date(value):
        if not value:
            return None
        try:
            return datetime.strptime(value, '%Y-%m-%d').date()
        except ValueError:
            return None

    current_from = _parse_date(request.GET.get('from'))
    current_to = _parse_date(request.GET.get('to'))
    if not current_from or not current_to:
        return JsonResponse({'error': 'Parametres from/to invalides (format attendu: AAAA-MM-JJ).'}, status=400)
    previous_from = _parse_date(request.GET.get('previous_from'))
    previous_to = _parse_date(request.GET.get('previous_to'))
    try:
        bucket_days = max(1, int(request.GET.get('bucket_days') or 1))
    except (TypeError, ValueError):
        bucket_days = 1

    # GUEST_RECEIVED ajoute au meme titre que ROOM_CHARGED (voir le commentaire complet dans
    # `_management_summary`) : une commande de room-service reste a ce statut, jamais ROOM_CHARGED, une
    # fois que le client l'a confirmee recue - sans cet ajout, `room_charged_total` ci-dessous ignorait
    # tout le room-service et `orders_count` sous-comptait les commandes reellement en attente de reglement.
    paid_statuses = [PosOrder.Status.PAID, PosOrder.Status.ROOM_CHARGED, PosOrder.Status.GUEST_RECEIVED]
    cash_folio_services = [FolioCharge.Service.DEPOSIT, FolioCharge.Service.PAYMENT, FolioCharge.Service.REFUND]

    default_currency = (establishment.default_currency or 'USD').strip().upper()
    tax_factor = Decimal('1') + ((Decimal(str(establishment.tax_rate or 0)) + Decimal(str(establishment.other_tax_rate or 0))) / Decimal('100'))
    service_keys = ('accommodation', 'restaurant', 'bar', 'laundry')
    pos_service_keys = ('restaurant', 'bar', 'laundry')

    def _to_default(amount, currency):
        # Tous les totaux de ce tableau de bord sont exprimes dans la devise principale de
        # l'hotel : un paiement ou un ticket saisi en devise locale (ex : 3500 CDF) ne doit
        # jamais etre additionne tel quel a des USD.
        try:
            return _convert_money(amount or 0, currency or default_currency, default_currency, establishment)
        except CurrencyConversionError:
            return Decimal(str(amount or 0))

    def _local_date(value):
        return timezone.localtime(value).date() if timezone.is_aware(value) else value.date()

    def _folio_cash_lines(date_from, date_to):
        return FolioCharge.objects.filter(
            reservation__establishment=establishment,
            created_at__date__gte=date_from,
            created_at__date__lte=date_to,
            service__in=cash_folio_services,
        )

    def _folio_cash_collected(date_from, date_to):
        # Argent reellement encaisse a la reception sur les notes clients (acomptes a l'arrivee
        # + tout paiement ulterieur, y compris le reglement d'une note "room charge" au depart),
        # quelle que soit la date d'arrivee de la reservation - seule la date reelle de
        # l'encaissement (created_at de la ligne FolioCharge) compte. C'est ce qui manquait
        # avant : un paiement supplementaire enregistre apres la creation de la reservation
        # (`folio_charge_collection`) n'etait jamais repris dans aucun total du tableau de bord.
        if not date_from or not date_to:
            return 0.0
        collected = Decimal('0')
        for row in _folio_cash_lines(date_from, date_to).values('service', 'currency').annotate(total=Sum('amount')):
            amount = _to_default(row['total'], row['currency'])
            if row['service'] == FolioCharge.Service.REFUND:
                collected -= amount
            else:
                collected += amount
        return float(_money(collected))

    def _folio_cash_by_service(date_from, date_to):
        # Ventilation de ce meme argent encaisse a la reception entre ce qu'il a reellement
        # regle : la nuitee (Hebergement) ou les consommations Restaurant/Bar/Blanchisserie
        # transferees sur la chambre. Sans ca, quand un client reglait sa note au depart, ses
        # consommations room-service tombaient entierement dans "Hebergement" et le Restaurant
        # et le Bar affichaient 0 alors que le client avait bien commande.
        # Regle (premier facture, premier regle) : chaque acompte/paiement de la note couvre
        # d'abord l'hebergement, puis les consommations dans l'ordre ou elles ont ete ajoutees
        # (TVA comprise) ; un trop-percu reste en Hebergement ; un remboursement annule les
        # derniers montants affectes. Seuls les encaissements dates dans la periode comptent,
        # mais l'ordre de reglement tient compte de tout l'historique de la note.
        result = {key: Decimal('0') for key in service_keys}
        if not date_from or not date_to:
            return result
        reservation_ids = set(_folio_cash_lines(date_from, date_to).values_list('reservation_id', flat=True))
        if not reservation_ids:
            return result
        reservations = Reservation.objects.filter(id__in=reservation_ids).prefetch_related('folio_charges')
        for reservation in reservations:
            lines = sorted(reservation.folio_charges.all(), key=lambda line: (line.created_at, line.id))
            accommodation = max(_money((_reservation_rate(reservation) * _reservation_nights(reservation)) - reservation.discount), Decimal('0'))
            billed = [['accommodation', max(_to_default(accommodation, reservation.currency), Decimal('0')) * tax_factor]]
            for line in lines:
                if line.service in cash_folio_services:
                    continue
                key = line.service if line.service in service_keys else 'accommodation'
                billed.append([key, max(_to_default(line.amount, line.currency), Decimal('0')) * tax_factor])
            cursor = 0
            allocations = []  # pile [index_facture ou None, cle, montant] pour annuler en cas de remboursement
            for line in lines:
                if line.service not in cash_folio_services:
                    continue
                amount = _to_default(line.amount, line.currency)
                in_range = date_from <= _local_date(line.created_at) <= date_to
                if line.service == FolioCharge.Service.REFUND:
                    remaining = amount
                    while remaining > 0 and allocations:
                        index, key, allocated = allocations[-1]
                        taken = min(remaining, allocated)
                        if index is not None:
                            billed[index][1] += taken
                            cursor = min(cursor, index)
                        if in_range:
                            result[key] -= taken
                        remaining -= taken
                        if taken >= allocated:
                            allocations.pop()
                        else:
                            allocations[-1][2] = allocated - taken
                    if remaining > 0 and in_range:
                        result['accommodation'] -= remaining
                    continue
                remaining = amount
                while remaining > 0 and cursor < len(billed):
                    capacity = billed[cursor][1]
                    if capacity <= 0:
                        cursor += 1
                        continue
                    taken = min(remaining, capacity)
                    billed[cursor][1] = capacity - taken
                    key = billed[cursor][0]
                    allocations.append([cursor, key, taken])
                    if in_range:
                        result[key] += taken
                    remaining -= taken
                if remaining > 0:
                    allocations.append([None, 'accommodation', remaining])
                    if in_range:
                        result['accommodation'] += remaining
        return result

    def _totals_for_range(date_from, date_to):
        empty = {
            'restaurant': 0.0, 'bar': 0.0, 'laundry': 0.0, 'total': 0.0,
            'paid_total': 0.0, 'room_charged_total': 0.0, 'orders_count': 0,
            'folio_collected': 0.0, 'cash_collected_total': 0.0,
            'collected_by_service': {key: 0.0 for key in service_keys},
            'sales_by_service': {key: 0.0 for key in service_keys},
            'room_charged_by_service': {key: 0.0 for key in pos_service_keys},
        }
        if not date_from or not date_to:
            return empty
        orders = establishment.pos_orders.filter(
            _pos_realized_q(),
            created_at__date__gte=date_from,
            created_at__date__lte=date_to,
        )
        totals = dict(empty)
        paid_by_service = {key: Decimal('0') for key in pos_service_keys}
        sales_by_service = {key: Decimal('0') for key in pos_service_keys}
        room_charged_by_service = {key: Decimal('0') for key in pos_service_keys}
        paid_total = Decimal('0')
        room_charged_total = Decimal('0')
        for row in orders.values('service', 'status', 'currency').annotate(net=Sum(POS_NET_AMOUNT), gross=Sum('total_amount')):
            net = _to_default(row['net'], row['currency'])
            service = row['service']
            if row['status'] == PosOrder.Status.PAID:
                paid_total += net
                if service in paid_by_service:
                    paid_by_service[service] += net
            else:
                # Transferee sur chambre, recue par le client, ou room-service en cours (deja sur la note).
                room_charged_total += _to_default(row['gross'], row['currency'])
                if service in room_charged_by_service:
                    room_charged_by_service[service] += net
            if service in sales_by_service:
                sales_by_service[service] += net
        # Repartition Restaurant/Bar/Blanchisserie (champs historiques) : uniquement les commandes
        # reellement encaissees sur le moment (payees en especes/carte), pas les room-charges - une
        # room-charge est une dette ajoutee a la note du client, pas encore de l'argent recu ;
        # elle est comptee plus bas (folio_collected) le jour ou le client regle sa note, et
        # `collected_by_service` la rattache alors a son vrai service.
        for key in pos_service_keys:
            totals[key] = float(_money(paid_by_service[key]))
        totals['total'] = totals['restaurant'] + totals['bar'] + totals['laundry']
        totals['paid_total'] = float(_money(paid_total))
        totals['room_charged_total'] = float(_money(room_charged_total))
        totals['orders_count'] = orders.count()
        totals['folio_collected'] = _folio_cash_collected(date_from, date_to)
        totals['cash_collected_total'] = totals['paid_total'] + totals['folio_collected']
        # Chiffre d'affaires encaisse ventile par service : ventes payees sur le moment + part
        # des encaissements de la reception qui regle des consommations de ce service. La somme
        # des 4 postes vaut exactement cash_collected_total (le reste d'arrondi va en Hebergement).
        folio_split = _folio_cash_by_service(date_from, date_to)
        collected = {key: _money(folio_split[key] + paid_by_service.get(key, Decimal('0'))) for key in pos_service_keys}
        collected['accommodation'] = _money(Decimal(str(totals['cash_collected_total'])) - sum(collected.values(), Decimal('0')))
        totals['collected_by_service'] = {key: float(collected[key]) for key in service_keys}
        # Ventes par service (comptabilite d'engagement) : tout ce qui a ete vendu sur la periode,
        # paye sur le moment OU transfere sur la note chambre (room-service compris).
        totals['sales_by_service'] = {key: float(_money(sales_by_service[key])) for key in pos_service_keys}
        # Hebergement vendu : les nuitees des sejours commences (check-in) ou termines qui tombent
        # DANS la periode (au prorata) - un client arrive avant la periode et toujours en chambre
        # compte pour ses nuits de la periode (avant : seulement si son arrivee y tombait, d'ou
        # un Hebergement a 0 sur « Jour » pour un client deja installe). Devise principale.
        accommodation_sales = Decimal('0')
        range_end = date_to + timedelta(days=1)
        stays = establishment.reservations.filter(
            arrival_date__lt=range_end,
            departure_date__gt=date_from,
            status__in=[Reservation.ReservationStatus.CHECKED_IN, Reservation.ReservationStatus.CHECKED_OUT],
        )
        for stay in stays:
            nights = _reservation_nights(stay)
            nights_in_range = (min(stay.departure_date, range_end) - max(stay.arrival_date, date_from)).days
            if nights_in_range <= 0:
                continue
            amount = max(_money((_reservation_rate(stay) * nights) - stay.discount), Decimal('0'))
            accommodation_sales += _to_default(amount * Decimal(min(nights_in_range, nights)) / Decimal(nights), stay.currency)
        totals['sales_by_service']['accommodation'] = float(_money(accommodation_sales))
        totals['room_charged_by_service'] = {key: float(_money(room_charged_by_service[key])) for key in pos_service_keys}
        return totals

    current_totals = _totals_for_range(current_from, current_to)
    previous_totals = _totals_for_range(previous_from, previous_to)
    # Totaux du jour (date locale du serveur), independants de la periode choisie : alimentent les
    # cartes "Encaisse aujourd'hui" et "Panier moyen POS" du tableau de bord Direction, qui se
    # basaient avant sur les 20/40 dernieres commandes et sur la valeur comptable des arrivees.
    today_local = timezone.localdate()
    today_totals = _totals_for_range(today_local, today_local)

    # Repartition des memes commandes (periode courante uniquement) en tranches de bucket_days
    # jours, pour le graphique d'evolution et les mini-courbes des cartes KPI - meme decoupage
    # que celui calcule cote frontend (voir evolutionData dans page.tsx), pour que les deux
    # tableaux (nombre de tranches, dates de debut) correspondent exactement.
    total_days = (current_to - current_from).days
    bucket_count = (total_days // bucket_days) + 1
    # Uniquement les commandes reellement encaissees (status=PAID) pour la courbe d'evolution -
    # une room-charge n'est comptee comme argent encaisse que le jour ou elle est reglee (voir
    # bucket_folio_charges plus bas, qui capte ce reglement via une FolioCharge de type PAYMENT).
    bucket_orders = list(
        establishment.pos_orders.filter(
            created_at__date__gte=current_from,
            created_at__date__lte=current_to,
            status=PosOrder.Status.PAID,
        ).values('created_at', 'total_amount', 'refunded_amount', 'currency')
    )
    bucket_folio_charges = list(
        FolioCharge.objects.filter(
            reservation__establishment=establishment,
            created_at__date__gte=current_from,
            created_at__date__lte=current_to,
            service__in=cash_folio_services,
        ).values('created_at', 'amount', 'service', 'currency')
    )
    buckets = []
    for index in range(bucket_count):
        bucket_start = current_from + timedelta(days=index * bucket_days)
        bucket_end = min(bucket_start + timedelta(days=bucket_days - 1), current_to)
        bucket_service_total = 0.0
        bucket_orders_count = 0
        for order in bucket_orders:
            created_at = order['created_at']
            order_date = timezone.localtime(created_at).date() if timezone.is_aware(created_at) else created_at.date()
            if bucket_start <= order_date <= bucket_end:
                bucket_service_total += float(_money(_to_default((order['total_amount'] or 0) - (order['refunded_amount'] or 0), order['currency'])))
                bucket_orders_count += 1
        bucket_folio_total = Decimal('0')
        for charge in bucket_folio_charges:
            created_at = charge['created_at']
            charge_date = timezone.localtime(created_at).date() if timezone.is_aware(created_at) else created_at.date()
            if bucket_start <= charge_date <= bucket_end:
                amount = _to_default(charge['amount'] or Decimal('0'), charge['currency'])
                bucket_folio_total += -amount if charge['service'] == FolioCharge.Service.REFUND else amount
        buckets.append({
            'start': bucket_start.isoformat(),
            'service_revenue': bucket_service_total,
            'folio_collected': float(_money(bucket_folio_total)),
            'cash_collected': bucket_service_total + float(_money(bucket_folio_total)),
            'orders_count': bucket_orders_count,
        })

    # Journal detaille des encaissements de la periode courante : chaque ligne individuelle
    # d'argent reellement recu (acompte, paiement, reglement de note - remboursements en negatif)
    # cote Reception, plus chaque commande POS reellement payee sur le moment cote
    # Restaurant/Bar/Blanchisserie - pour que le Manager puisse voir le detail (pas seulement le
    # total agrege) derriere le "Chiffre d'affaires" affiche, filtre exactement par la meme
    # periode (jour/semaine/mois/trimestre/annee/personnalisee) que les KPIs ci-dessus. Limite a
    # `TRANSACTIONS_LIMIT` lignes les plus recentes pour rester leger a l'affichage - contrairement
    # au plafond `[:20]`/`[:40]` corrige plus haut, cette limite ne touche JAMAIS les totaux/KPIs
    # (calcules plus haut sans aucune limite), uniquement cette liste de detail pour consultation
    # humaine ; `total_count` indique le nombre reel de lignes sur la periode.
    TRANSACTIONS_LIMIT = 300
    POS_SERVICE_LABELS = {
        PosOrder.Service.RESTAURANT: 'Restaurant',
        PosOrder.Service.BAR: 'Bar',
        PosOrder.Service.LAUNDRY: 'Blanchisserie',
    }
    FOLIO_SERVICE_LABELS = {
        FolioCharge.Service.DEPOSIT: 'Acompte',
        FolioCharge.Service.PAYMENT: 'Paiement',
        FolioCharge.Service.REFUND: 'Remboursement',
    }
    transaction_items = []
    period_folio_charges = FolioCharge.objects.filter(
        reservation__establishment=establishment,
        created_at__date__gte=current_from,
        created_at__date__lte=current_to,
        service__in=cash_folio_services,
    ).select_related('reservation', 'reservation__guest', 'reservation__room')
    for charge in period_folio_charges:
        amount = float(charge.amount)
        if charge.service == FolioCharge.Service.REFUND:
            amount = -amount
        guest = charge.reservation.guest if charge.reservation else None
        room = charge.reservation.room if charge.reservation else None
        transaction_items.append({
            'id': f'folio-{charge.id}',
            'created_at': charge.created_at.isoformat(),
            'source_label': 'Reception',
            'service_label': FOLIO_SERVICE_LABELS.get(charge.service, charge.service),
            'description': charge.description,
            'guest_name': guest.full_name if guest else '',
            'room_number': room.number if room else '',
            'amount': amount,
            'currency': charge.currency,
        })
    period_paid_orders = establishment.pos_orders.filter(
        created_at__date__gte=current_from,
        created_at__date__lte=current_to,
        status=PosOrder.Status.PAID,
    ).select_related('room', 'reservation', 'reservation__guest', 'table')
    for order in period_paid_orders:
        guest = order.reservation.guest if order.reservation else None
        room = order.room or (order.reservation.room if order.reservation else None)
        transaction_items.append({
            'id': f'pos-{order.id}',
            'created_at': order.created_at.isoformat(),
            'source_label': POS_SERVICE_LABELS.get(order.service, order.service),
            'service_label': f'Commande {order.order_number}',
            'description': order.note or (order.table.name if order.table else ''),
            'guest_name': guest.full_name if guest else '',
            'room_number': room.number if room else '',
            'amount': float(order.total_amount - order.refunded_amount),
            'currency': order.currency,
        })
    transaction_items.sort(key=lambda item: item['created_at'], reverse=True)

    return JsonResponse({
        'current': current_totals,
        'previous': previous_totals,
        'today': today_totals,
        'buckets': buckets,
        'transactions': {
            'items': transaction_items[:TRANSACTIONS_LIMIT],
            'total_count': len(transaction_items),
        },
    })


@csrf_exempt
@require_http_methods(['GET'])
def management_dashboard(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if current_staff.role not in {StaffMember.Role.MANAGER, StaffMember.Role.ACCOUNTANT}:
        return JsonResponse({'error': 'Accès réservé au Manager / Directeur ou au Comptable.'}, status=403)

    establishment = current_staff.establishment
    products = establishment.stock_products.all()
    tickets = establishment.maintenance_tickets.select_related('room')
    # Pas de plafond ici (contrairement aux [:20]/[:30] plus bas, qui restent des listes operationnelles
    # "recentes" volontairement limitees) : le module Stocks (Manager/Comptable) pagine desormais cote
    # frontend la liste "Derniers mouvements" et a donc besoin de la totalite des mouvements pour que la
    # pagination soit correcte - un plafond ici avait aussi pour effet de faire sous-compter le KPI
    # "Mouvements" du tableau de bord Direction des qu'un etablissement avait plus de 12 mouvements au
    # total (meme bug de principe que le plafond [:20]/[:40] deja corrige sur les commandes POS).
    movements = StockMovement.objects.select_related('product').filter(product__establishment=establishment)
    housekeeping_logs = establishment.housekeeping_logs.select_related('room', 'created_by')[:20]
    assignments = establishment.room_assignments.select_related('room', 'room__category', 'assigned_to', 'assigned_to__user')[:30]
    checklists = establishment.housekeeping_checklists.select_related('room', 'validated_by')[:20]
    audit_logs = establishment.audit_logs.select_related('user')[:20]
    notifications = list(_notifications_visible_to(establishment, current_staff)[:20])
    notifications_broadcast_read_at = _broadcast_read_map(notifications, current_staff.user)
    approvals = establishment.manager_approvals.select_related('reservation', 'reservation__guest', 'reservation__room', 'requested_by', 'reviewed_by')[:30]
    suppliers = establishment.suppliers.all()
    purchase_orders = establishment.purchase_orders.select_related('supplier', 'created_by').prefetch_related('lines__product')[:30]
    # Toutes les demandes en attente (a traiter par le Manager), puis les 30 dernieres traitees.
    # L'ordre par defaut (statut alphabetique) placait « approved » avant « pending » : au-dela de
    # 30 demandes, une demande en attente pouvait disparaitre du tableau de bord.
    purchase_requests = list(
        establishment.purchase_requests.filter(status=PurchaseRequest.Status.PENDING).select_related('requested_by', 'reviewed_by').order_by('-requested_at')
    ) + list(
        establishment.purchase_requests.exclude(status=PurchaseRequest.Status.PENDING).select_related('requested_by', 'reviewed_by').order_by('-requested_at')[:30]
    )
    pos_orders = establishment.pos_orders.select_related('room', 'reservation', 'created_by', 'assigned_housekeeper', 'assigned_housekeeper__user').prefetch_related('items', 'items__product')[:20]
    cash_closures = establishment.cash_closures.select_related('validated_by')[:12]
    return JsonResponse(
        {
            'summary': _management_summary(establishment),
            'housekeeping_productivity': _housekeeping_productivity(establishment),
            'products': [_stock_product_payload(product) for product in products],
            'critical_products': [_stock_product_payload(product) for product in products.filter(quantity__lte=F('min_threshold'), is_prepared_dish=False)],
            'movements': [_stock_movement_payload(movement) for movement in movements],
            'maintenance_tickets': [_maintenance_ticket_payload(ticket) for ticket in tickets],
            'housekeeping_logs': [_housekeeping_log_payload(log) for log in housekeeping_logs],
            'room_assignments': [_assignment_payload(assignment) for assignment in assignments],
            'housekeeping_checklists': [_checklist_payload(checklist) for checklist in checklists],
            'audit_logs': [_audit_payload(log) for log in audit_logs],
            'notifications': [_notification_payload(notification, notifications_broadcast_read_at.get(notification.id)) for notification in notifications],
            'unread_notifications': _unread_notification_count(establishment, current_staff),
            'manager_approvals': [_approval_payload(approval) for approval in approvals],
            'suppliers': [_supplier_payload(supplier) for supplier in suppliers],
            'purchase_orders': [_purchase_order_payload(order) for order in purchase_orders],
            'purchase_requests': [_purchase_request_payload(item) for item in purchase_requests],
            'pos_orders': [_pos_order_payload(order) for order in pos_orders],
            'cash_closures': [_cash_closure_payload(closure) for closure in cash_closures],
            'settings': {
                'name': establishment.name,
                'province': establishment.province,
                'hotel_classification': establishment.hotel_classification,
                'bed_capacity': establishment.bed_capacity,
                'fiscal_identifier': establishment.fiscal_identifier,
                'phone': establishment.phone,
                'email': establishment.email,
                'tax_rate': float(establishment.tax_rate),
                'other_tax_rate': float(establishment.other_tax_rate),
                'default_currency': establishment.default_currency,
                'local_currency': establishment.local_currency,
                'exchange_rate': float(establishment.exchange_rate),
                'is_public': establishment.is_public,
                'city': establishment.city,
                'address': establishment.address,
                'latitude': float(establishment.latitude) if establishment.latitude is not None else None,
                'longitude': float(establishment.longitude) if establishment.longitude is not None else None,
                'receipt_header': _hotel_receipt_header_raw(establishment),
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
        return JsonResponse({'error': 'Accès réservé au Manager / Directeur ou au Comptable.'}, status=403)

    data = _payload(request)
    establishment = current_staff.establishment
    if 'tax_rate' in data:
        tax_rate = _money(data.get('tax_rate'))
        if tax_rate < 0:
            return JsonResponse({'error': 'TVA invalide.'}, status=400)
        establishment.tax_rate = tax_rate
    if 'other_tax_rate' in data:
        other_tax_rate = _money(data.get('other_tax_rate'))
        if other_tax_rate < 0:
            return JsonResponse({'error': 'Autres taxes invalides.'}, status=400)
        establishment.other_tax_rate = other_tax_rate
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
        # Nom, telephone et e-mail de l'hotel : affiches sur le site public (boutons Appeler,
        # WhatsApp, e-mail) mais jusqu'ici impossibles a modifier depuis l'application.
        if 'name' in data:
            name = (data.get('name') or '').strip()
            if not name:
                return JsonResponse({'error': "Le nom de l'hôtel est obligatoire."}, status=400)
            establishment.name = name[:160]
        if 'province' in data:
            establishment.province = (data.get('province') or '').strip()[:120]
        if 'hotel_classification' in data:
            establishment.hotel_classification = (data.get('hotel_classification') or '').strip()[:80]
        if 'bed_capacity' in data:
            try:
                capacity = int(data.get('bed_capacity') or 0)
            except (TypeError, ValueError):
                return JsonResponse({'error': 'Capacite de lits invalide.'}, status=400)
            if capacity < 0:
                return JsonResponse({'error': 'Capacite de lits invalide.'}, status=400)
            establishment.bed_capacity = capacity or None
        if 'fiscal_identifier' in data:
            establishment.fiscal_identifier = (data.get('fiscal_identifier') or '').strip()[:80]
        if 'phone' in data:
            establishment.phone = (data.get('phone') or '').strip()[:40]
        if 'email' in data:
            email = (data.get('email') or '').strip().lower()
            if email and not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', email):
                return JsonResponse({'error': 'Adresse e-mail invalide.'}, status=400)
            establishment.email = email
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
        if 'receipt_header' in data:
            incoming = data.get('receipt_header')
            if not isinstance(incoming, dict):
                return JsonResponse({'error': 'En-tête des documents invalide.'}, status=400)
            header = _hotel_receipt_header_raw(establishment)
            for field, max_length in RECEIPT_HEADER_FIELDS.items():
                if field not in incoming:
                    continue
                value = str(incoming.get(field) or '').strip()
                if len(value) > max_length:
                    return JsonResponse({'error': f'En-tête des documents : texte trop long ({max_length} caractères maximum).'}, status=400)
                if field == 'email' and value and not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', value):
                    return JsonResponse({'error': "Adresse e-mail de l'en-tête invalide."}, status=400)
                header[field] = value
            establishment.receipt_header = header

    establishment.save(update_fields=['name', 'province', 'hotel_classification', 'bed_capacity', 'fiscal_identifier', 'phone', 'email', 'tax_rate', 'other_tax_rate', 'exchange_rate', 'default_currency', 'local_currency', 'is_public', 'city', 'address', 'latitude', 'longitude', 'receipt_header'])
    return JsonResponse({'settings': {
        'name': establishment.name,
        'province': establishment.province,
        'hotel_classification': establishment.hotel_classification,
        'bed_capacity': establishment.bed_capacity,
        'fiscal_identifier': establishment.fiscal_identifier,
        'phone': establishment.phone,
        'email': establishment.email,
        'tax_rate': float(establishment.tax_rate),
        'other_tax_rate': float(establishment.other_tax_rate),
        'exchange_rate': float(establishment.exchange_rate),
        'default_currency': establishment.default_currency,
        'local_currency': establishment.local_currency,
        'is_public': establishment.is_public,
        'city': establishment.city,
        'address': establishment.address,
        'latitude': float(establishment.latitude) if establishment.latitude is not None else None,
        'longitude': float(establishment.longitude) if establishment.longitude is not None else None,
        'receipt_header': _hotel_receipt_header_raw(establishment),
    }})


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def cash_closure_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if current_staff.role not in {StaffMember.Role.MANAGER, StaffMember.Role.ACCOUNTANT}:
        return JsonResponse({'error': 'Accès réservé au Manager / Directeur ou au Comptable.'}, status=403)

    if request.method == 'GET':
        closures = current_staff.establishment.cash_closures.select_related('validated_by')
        report_date = request.GET.get('date')
        if report_date:
            try:
                selected_date = date.fromisoformat(report_date)
            except ValueError:
                return JsonResponse({'error': 'Date invalide (format attendu: AAAA-MM-JJ).'}, status=400)
            closures = closures.filter(created_at__date=selected_date)
        closures = closures.order_by('created_at', 'id')
        return JsonResponse({'closures': [_cash_closure_payload(closure) for closure in closures]})

    data = _payload(request)
    period_label = (data.get('period_label') or timezone.localdate().isoformat()).strip()
    # Montant theorique : valeur transmise par l'ecran Finance, ou a defaut recalculee ici (meme source).
    theoretical_amount = _money(data.get('theoretical_amount')) if data.get('theoretical_amount') not in [None, ''] else _money(_cash_summary(current_staff.establishment)['theoretical_total'])
    actual_amount = _money(data.get('actual_amount') if data.get('actual_amount') not in [None, ''] else theoretical_amount)
    currency = (data.get('currency') or current_staff.establishment.default_currency).strip().upper()
    journal = (data.get('journal') or '').strip()
    if actual_amount < 0:
        return JsonResponse({'error': 'Montant réel invalide.'}, status=400)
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
        return JsonResponse({'error': 'Accès réservé au Serveur / Barman ou à la Direction.'}, status=403)

    establishment = current_staff.establishment
    # Serveur/Barman : uniquement son perimetre (Bar et Blanchisserie). Le Restaurant (plats) est
    # prepare et suivi par la Cuisine : il ne le voit pas et ne peut pas en saisir.
    is_server = current_staff.role == StaffMember.Role.SERVER
    pos_zones = [StockProduct.Zone.BAR, StockProduct.Zone.LAUNDRY] if is_server else [StockProduct.Zone.RESTAURANT, StockProduct.Zone.BAR, StockProduct.Zone.LAUNDRY]
    # Un plat propose par la Cuisine n'est vendable qu'une fois son prix fixe par le Manager.
    products = establishment.stock_products.filter(zone__in=pos_zones, price_pending=False)

    if request.method == 'GET':
        orders = establishment.pos_orders.select_related('room', 'reservation', 'created_by', 'table', 'assigned_server', 'assigned_server__user', 'assigned_housekeeper', 'assigned_housekeeper__user').prefetch_related('items', 'items__product')
        if is_server:
            orders = orders.exclude(service=PosOrder.Service.RESTAURANT)
        orders = orders[:40]
        checked_in_reservations = establishment.reservations.select_related('room', 'guest', 'room__category').filter(status=Reservation.ReservationStatus.CHECKED_IN)
        return JsonResponse({
            'products': [_stock_product_payload(product) for product in products],
            'orders': [_pos_order_payload(order) for order in orders],
            'tables': [_pos_table_payload(table) for table in establishment.pos_tables.select_related('assigned_server', 'assigned_server__user')],
            'checked_in_reservations': [_reservation_payload(reservation) for reservation in checked_in_reservations],
            'cash_sessions': [_pos_cash_session_payload(session) for session in establishment.pos_cash_sessions.select_related('server', 'server__user', 'opened_by', 'closed_by')[:20]],
            'consumption_report': _pos_consumption_report(establishment),
        })

    data = _payload(request)
    service = data.get('service') or PosOrder.Service.RESTAURANT
    customer_type = data.get('customer_type') or PosOrder.CustomerType.EXTERNAL
    payment_method = data.get('payment_method') or PosOrder.PaymentMethod.CASH
    requested_status = data.get('status') or ''
    note = (data.get('note') or '').strip()
    split_payments = data.get('split_payments') or []
    discount_amount = _money(data.get('discount_amount') or 0)
    tip_amount = _money(data.get('tip_amount') or 0)
    items_data = data.get('items') or []

    if service not in PosOrder.Service.values:
        return JsonResponse({'error': 'Service POS invalide.'}, status=400)
    if is_server and service == PosOrder.Service.RESTAURANT:
        return JsonResponse({'error': "Le Restaurant est géré par la Cuisine : le Serveur / Barman saisit le Bar et la Blanchisserie."}, status=403)
    if customer_type not in PosOrder.CustomerType.values:
        return JsonResponse({'error': 'Type client invalide.'}, status=400)
    if payment_method not in PosOrder.PaymentMethod.values:
        return JsonResponse({'error': 'Mode de paiement invalide.'}, status=400)
    if requested_status and requested_status not in PosOrder.Status.values:
        return JsonResponse({'error': 'Statut POS invalide.'}, status=400)
    if discount_amount < 0 or tip_amount < 0:
        return JsonResponse({'error': 'Remise ou pourboire invalide.'}, status=400)
    if not isinstance(items_data, list) or not items_data:
        return JsonResponse({'error': 'Le ticket doit contenir au moins un produit.'}, status=400)

    table = None
    if data.get('table_id'):
        try:
            table = establishment.pos_tables.get(id=data.get('table_id'))
        except (PosTable.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Table invalide pour cet hôtel.'}, status=400)

    assigned_server = None
    if data.get('assigned_server_id'):
        try:
            assigned_server = establishment.staff_members.select_related('user').get(id=data.get('assigned_server_id'), role=StaffMember.Role.SERVER)
        except (StaffMember.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Serveur invalide pour cet hôtel.'}, status=400)
    elif current_staff.role == StaffMember.Role.SERVER:
        assigned_server = current_staff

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
            return JsonResponse({'error': 'Room Charge réservé à un séjour en check-in dans cet hôtel.'}, status=400)
        room = reservation.room
    elif payment_method == PosOrder.PaymentMethod.ROOM_CHARGE:
        return JsonResponse({'error': 'Choisissez une chambre pour le Room Charge.'}, status=400)

    parsed_items = []
    total = Decimal('0')
    for item_data in items_data:
        product = None
        product_name = (item_data.get('product_name') or '').strip()
        try:
            product_id = item_data.get('product_id')
            if product_id:
                product = products.get(id=product_id, zone=service)
                product_name = product.name
        except (StockProduct.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Produit invalide pour ce service POS.'}, status=400)

        quantity = _money(item_data.get('quantity'))
        unit_price = _money(item_data.get('unit_price') if item_data.get('unit_price') not in [None, ''] else (product.unit_cost if product else 0))
        if not product_name:
            return JsonResponse({'error': 'Nom produit obligatoire.'}, status=400)
        if quantity <= 0:
            return JsonResponse({'error': 'Quantité produit obligatoire.'}, status=400)
        if unit_price < 0:
            return JsonResponse({'error': 'Prix produit invalide.'}, status=400)
        if product and not product.is_available:
            return JsonResponse({'error': f'{product.name} est en rupture.'}, status=409)
        if _tracks_stock(product) and product.quantity < quantity:
            return JsonResponse({'error': f'Stock insuffisant pour {product.name}.'}, status=409)

        supplement_amount = _money(item_data.get('supplement_amount') or 0)
        if supplement_amount < 0:
            return JsonResponse({'error': 'Supplement invalide.'}, status=400)
        line_total = _money((quantity * unit_price) + supplement_amount)
        parsed_items.append({
            'product': product,
            'product_name': product_name,
            'quantity': quantity,
            'unit_price': unit_price,
            'preparation_note': (item_data.get('preparation_note') or '').strip(),
            'options': (item_data.get('options') or '').strip(),
            'supplement_amount': supplement_amount,
            'line_total': line_total,
            # Devise du prix saisi : celle du produit (ligne libre : devise du ticket).
            '_currency': product.currency.upper() if product and product.currency else None,
        })

    # Devise du ticket : celle du sejour pour un Room Charge (debite sur la note de la chambre),
    # sinon celle des produits s'ils sont tous dans la meme devise (comportement inchange), sinon
    # la devise principale de l'hotel. Les lignes dans une autre devise sont converties au taux de
    # l'hotel : un ticket ne melange jamais des CDF et des USD dans un meme total.
    product_currencies = {item['_currency'] for item in parsed_items if item['_currency']}
    if reservation is not None:
        currency = (reservation.currency or establishment.default_currency).upper()
    elif len(product_currencies) == 1:
        currency = next(iter(product_currencies))
    else:
        currency = establishment.default_currency.upper()
    for parsed_item in parsed_items:
        source_currency = parsed_item.pop('_currency') or currency
        if source_currency != currency:
            try:
                parsed_item['line_total'] = _money(_convert_money(parsed_item['line_total'], source_currency, currency, establishment))
                parsed_item['unit_price'] = _money(_convert_money(parsed_item['unit_price'], source_currency, currency, establishment))
                parsed_item['supplement_amount'] = _money(_convert_money(parsed_item['supplement_amount'], source_currency, currency, establishment))
            except CurrencyConversionError:
                return JsonResponse({'error': f"{parsed_item['product_name']} : devise du prix non prise en charge."}, status=409)
        total += parsed_item['line_total']

    total = max(total - discount_amount + tip_amount, Decimal('0'))
    if total <= 0:
        return JsonResponse({'error': 'Total ticket invalide.'}, status=400)

    if split_payments and not isinstance(split_payments, list):
        return JsonResponse({'error': 'Paiements partages invalides.'}, status=400)
    if split_payments:
        split_total = Decimal('0')
        for payment in split_payments:
            method = payment.get('method')
            if method not in PosOrder.PaymentMethod.values or method == PosOrder.PaymentMethod.ROOM_CHARGE:
                return JsonResponse({'error': 'Mode de paiement partage invalide.'}, status=400)
            try:
                split_total += _money(payment.get('amount'))
            except (InvalidOperation, ValueError):
                return JsonResponse({'error': 'Montant de paiement partage invalide.'}, status=400)
        if split_total != _money(total):
            return JsonResponse({'error': 'Le total des paiements partages doit egaler le total du ticket.'}, status=400)

    open_statuses = {PosOrder.Status.OPEN, PosOrder.Status.HELD, PosOrder.Status.SENT, PosOrder.Status.RECEIVED, PosOrder.Status.PREPARING, PosOrder.Status.READY, PosOrder.Status.SERVED}
    status = requested_status if requested_status in open_statuses else PosOrder.Status.ROOM_CHARGED if payment_method == PosOrder.PaymentMethod.ROOM_CHARGE else PosOrder.Status.PAID
    with transaction.atomic():
        order = PosOrder.objects.create(
            establishment=establishment,
            order_number=_pos_order_number(establishment),
            service=service,
            customer_type=customer_type,
            payment_method=payment_method,
            status=status,
            table=table,
            assigned_server=assigned_server,
            split_payments=split_payments,
            discount_amount=discount_amount,
            tip_amount=tip_amount,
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
            if _tracks_stock(product) and status not in open_statuses:
                product.quantity -= parsed_item['quantity']
                if product.quantity <= 0:
                    product.is_available = False
                    product.save(update_fields=['quantity', 'is_available'])
                else:
                    product.save(update_fields=['quantity'])
                StockMovement.objects.create(
                    product=product,
                    movement_type=StockMovement.MovementType.OUT,
                    quantity=parsed_item['quantity'],
                    note=f'Ticket {order.order_number}',
                    created_by=request.user,
                )

        if table:
            table.status = PosTable.Status.OCCUPIED if status in open_statuses else PosTable.Status.FREE
            table.save(update_fields=['status'])

        if reservation and status not in open_statuses:
            description = ', '.join(f"{item['product_name']} x{item['quantity']}" for item in parsed_items)
            FolioCharge.objects.create(
                reservation=reservation,
                service=service,
                description=f'{order.order_number} - {description}'[:180],
                amount=order.total_amount,
                currency=order.currency,
            )

    if service in {PosOrder.Service.RESTAURANT, PosOrder.Service.BAR} and status in {PosOrder.Status.RECEIVED, PosOrder.Status.PREPARING}:
        order.kitchen_printed_at = timezone.now()
        order.save(update_fields=['kitchen_printed_at'])

    order = PosOrder.objects.select_related('room', 'reservation', 'created_by', 'table', 'assigned_server', 'assigned_server__user', 'assigned_housekeeper', 'assigned_housekeeper__user').prefetch_related('items', 'items__product').get(id=order.id)
    return JsonResponse({
        'order': _pos_order_payload(order),
        'products': [_stock_product_payload(product) for product in products],
    }, status=201)


def _order_folio_charges(order):
    # Lignes de note client creees pour cette commande (positives), reconnues a leur numero de ticket.
    if not order.reservation_id:
        return FolioCharge.objects.none()
    return FolioCharge.objects.filter(
        reservation_id=order.reservation_id,
        service=order.service,
        description__startswith=order.order_number,
        amount__gt=0,
    )


def _order_stock_applied(order, previous_status):
    # Le stock d'une commande est deja retire si elle a ete creee depuis la chambre (retrait a la
    # creation) ou si elle etait deja payee / transferee sur chambre / recue par le client.
    return order.placed_by_guest or previous_status in {PosOrder.Status.PAID, PosOrder.Status.ROOM_CHARGED, PosOrder.Status.GUEST_RECEIVED}


def _apply_order_stock(order, user, direction):
    # direction = -1 : sortie de stock (vente) ; +1 : retour en stock (annulation).
    for item in order.items.select_related('product'):
        product = item.product
        if not _tracks_stock(product):
            continue
        if direction < 0:
            product.quantity -= item.quantity
            if product.quantity <= 0:
                product.is_available = False
        else:
            product.quantity += item.quantity
            if product.quantity > 0:
                product.is_available = True
        product.save(update_fields=['quantity', 'is_available'])
        StockMovement.objects.create(
            product=product,
            movement_type=StockMovement.MovementType.OUT if direction < 0 else StockMovement.MovementType.IN,
            quantity=item.quantity,
            note=f"{'Ticket' if direction < 0 else 'Annulation ticket'} {order.order_number}",
            created_by=user,
        )


@csrf_exempt
@require_http_methods(['PATCH'])
def pos_order_detail(request, order_id):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'POS' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé au Serveur / Barman ou à la Direction.'}, status=403)

    establishment = current_staff.establishment
    order = get_object_or_404(
        PosOrder.objects.select_related(
            'table', 'reservation', 'room', 'assigned_server', 'assigned_server__user',
            'assigned_housekeeper', 'assigned_housekeeper__user',
        ).prefetch_related('items', 'items__product'),
        id=order_id,
        establishment=establishment,
    )
    if current_staff.role == StaffMember.Role.SERVER and order.service == PosOrder.Service.RESTAURANT:
        return JsonResponse({'error': 'Commande Restaurant : gérée par la Cuisine.'}, status=403)
    data = _payload(request)
    action = (data.get('action') or '').strip()
    open_statuses = {PosOrder.Status.OPEN, PosOrder.Status.HELD, PosOrder.Status.SENT, PosOrder.Status.RECEIVED, PosOrder.Status.PREPARING, PosOrder.Status.READY, PosOrder.Status.SERVED}

    if action == 'status':
        status = data.get('status')
        if status not in PosOrder.Status.values:
            return JsonResponse({'error': 'Statut POS invalide.'}, status=400)
        previous_status = order.status
        if status in {PosOrder.Status.VOID, PosOrder.Status.REFUNDED}:
            return JsonResponse({'error': "Utilisez les actions Annuler ou Rembourser."}, status=400)
        settled_statuses = {PosOrder.Status.PAID, PosOrder.Status.ROOM_CHARGED, PosOrder.Status.GUEST_RECEIVED}
        if status in settled_statuses and previous_status in open_statuses:
            # Ticket enregistre "non paye" puis regle : le stock et la note client n'avaient jamais
            # ete mis a jour (ils ne l'etaient qu'a la creation d'un ticket deja paye).
            with transaction.atomic():
                if not _order_stock_applied(order, previous_status):
                    _apply_order_stock(order, request.user, -1)
                if order.reservation_id and order.payment_method == PosOrder.PaymentMethod.ROOM_CHARGE and not _order_folio_charges(order).exists():
                    description = ', '.join(f'{item.product_name} x{item.quantity}' for item in order.items.all())
                    FolioCharge.objects.create(
                        reservation=order.reservation,
                        service=order.service,
                        description=f'{order.order_number} - {description}'[:180],
                        amount=order.total_amount,
                        currency=order.currency,
                        created_by=request.user,
                    )
                if status == PosOrder.Status.PAID and order.payment_method == PosOrder.PaymentMethod.ROOM_CHARGE:
                    status = PosOrder.Status.ROOM_CHARGED
        order.status = status
        if status in {PosOrder.Status.RECEIVED, PosOrder.Status.PREPARING} and not order.kitchen_printed_at:
            order.kitchen_printed_at = timezone.now()
        if order.table:
            order.table.status = PosTable.Status.FREE if status not in open_statuses else PosTable.Status.OCCUPIED
            order.table.save(update_fields=['status'])
        order.save(update_fields=['status', 'kitchen_printed_at'])
        # Commande chambre marquee prete par le Serveur/Barman : la Gouvernante deja
        # chargee de la livrer (assignee des la creation, voir _notify_new_guest_order)
        # en est avertie individuellement pour aller la chercher et l'apporter.
        if status == PosOrder.Status.READY:
            _notify_order_ready_for_delivery(order, request.user)
        return JsonResponse({'order': _pos_order_payload(order)})

    if action == 'transfer_table':
        try:
            table = establishment.pos_tables.get(id=data.get('table_id'))
        except (PosTable.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Table destination invalide.'}, status=400)
        old_table = order.table
        order.table = table
        order.save(update_fields=['table'])
        table.status = PosTable.Status.OCCUPIED
        table.save(update_fields=['status'])
        if old_table and not old_table.orders.filter(status__in=open_statuses).exclude(id=order.id).exists():
            old_table.status = PosTable.Status.FREE
            old_table.save(update_fields=['status'])
        return JsonResponse({'order': _pos_order_payload(order)})

    if action == 'merge_table':
        try:
            source = establishment.pos_tables.get(id=data.get('source_table_id'))
        except (PosTable.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Table source invalide.'}, status=400)
        source.orders.filter(status__in=open_statuses).update(table=order.table)
        source.status = PosTable.Status.FREE
        source.save(update_fields=['status'])
        return JsonResponse({'order': _pos_order_payload(order)})

    if action == 'duplicate':
        order.duplicate_prints += 1
        order.save(update_fields=['duplicate_prints'])
        _write_audit(establishment, request.user, AuditLog.Action.EXPORT, 'PosOrder', f'Duplicata ticket: {order.order_number}', order.id, request=request)
        return JsonResponse({'order': _pos_order_payload(order)})

    if action == 'refund':
        if order.status not in {PosOrder.Status.PAID, PosOrder.Status.ROOM_CHARGED}:
            return JsonResponse({'error': 'Seul un ticket payé ou transféré peut être rembourse.'}, status=409)
        amount = _money(data.get('amount') or order.total_amount)
        if amount <= 0 or amount > order.total_amount - order.refunded_amount:
            return JsonResponse({'error': 'Montant de remboursement invalide.'}, status=400)
        order.refunded_amount += amount
        order.status = PosOrder.Status.REFUNDED if order.refunded_amount >= order.total_amount else order.status
        order.save(update_fields=['refunded_amount', 'status'])
        if order.reservation_id and order.payment_method == PosOrder.PaymentMethod.ROOM_CHARGE:
            # Ticket transfere sur la note du client : le remboursement diminue sa note.
            FolioCharge.objects.create(
                reservation=order.reservation,
                service=order.service,
                description=f'{order.order_number} - remboursement'[:180],
                amount=-amount,
                currency=order.currency,
                created_by=request.user,
            )
        _write_audit(establishment, request.user, AuditLog.Action.PAYMENT, 'PosOrder', f'Remboursement POS {order.order_number}: {amount} {order.currency}', order.id, request=request)
        return JsonResponse({'order': _pos_order_payload(order)})

    if action == 'void':
        if current_staff.role != StaffMember.Role.MANAGER and not order.manager_approval_id:
            approval = ManagerApproval.objects.create(
                establishment=establishment,
                reservation=order.reservation,
                approval_type=ManagerApproval.ApprovalType.CANCELLATION,
                amount=order.total_amount,
                currency=order.currency,
                reason=f'Annulation ticket POS {order.order_number}',
                requested_by=request.user,
            )
            order.manager_approval = approval
            order.save(update_fields=['manager_approval'])
            return JsonResponse({'order': _pos_order_payload(order), 'approval_required': True})
        if order.status == PosOrder.Status.VOID:
            return JsonResponse({'order': _pos_order_payload(order)})
        previous_status = order.status
        with transaction.atomic():
            # Les produits reviennent en stock s'ils avaient ete retires, et la consommation est
            # retiree de la note du client si elle y avait ete ajoutee.
            if _order_stock_applied(order, previous_status) and previous_status != PosOrder.Status.REFUNDED:
                _apply_order_stock(order, request.user, +1)
            _order_folio_charges(order).delete()
            order.status = PosOrder.Status.VOID
            if order.table:
                order.table.status = PosTable.Status.FREE
                order.table.save(update_fields=['status'])
            order.save(update_fields=['status'])
        _write_audit(establishment, request.user, AuditLog.Action.CANCEL, 'PosOrder', f'Ticket annule: {order.order_number}', order.id, request=request)
        return JsonResponse({'order': _pos_order_payload(order)})

    return JsonResponse({'error': 'Action POS invalide.'}, status=400)


@csrf_exempt
@require_http_methods(['GET', 'PATCH'])
def kitchen_ticket_collection(request):
    """Ecran Cuisine : uniquement les commandes food (service=Restaurant, quel
    que soit le client - salle ou Room Service), sans acces aux tables, aux
    paiements ni a l'annulation qui restent du perimetre Serveur/Barman (POS).
    La Cuisine fait progresser une commande jusqu'a 'Prete' ; c'est ensuite le
    Serveur (salle) ou le Room Service (chambre) qui la marque 'Servie'."""
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Cuisine' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé à la Cuisine ou à la Direction.'}, status=403)

    establishment = current_staff.establishment
    # SENT inclus : une commande Restaurant passee depuis la chambre apparait en Cuisine des son
    # envoi (avant, elle n'y arrivait qu'une fois la notification « Nouvelle commande » lue).
    active_statuses = [PosOrder.Status.SENT, PosOrder.Status.RECEIVED, PosOrder.Status.PREPARING, PosOrder.Status.READY]

    if request.method == 'GET':
        orders = establishment.pos_orders.filter(
            service=PosOrder.Service.RESTAURANT,
            status__in=active_statuses,
        # Plus recente en premier (comme l'historique juste en dessous) : la Cuisine doit
        # voir tout de suite ce qui vient d'arriver, plutot que de devoir faire defiler
        # au-dela des tickets les plus anciens pour la retrouver.
        ).select_related('room', 'reservation', 'table').prefetch_related('items', 'items__product').order_by('-created_at')
        history = establishment.pos_orders.filter(
            service=PosOrder.Service.RESTAURANT,
            # Servie en salle, ou remise en chambre (le client a confirme la reception).
            status__in=[PosOrder.Status.SERVED, PosOrder.Status.GUEST_RECEIVED],
        ).select_related('room', 'table').prefetch_related('items', 'items__product').order_by('-created_at')[:15]
        return JsonResponse({
            'tickets': [_pos_order_payload(order) for order in orders],
            'history': [_pos_order_payload(order) for order in history],
        })

    data = _payload(request)
    try:
        order = establishment.pos_orders.get(id=data.get('order_id'), service=PosOrder.Service.RESTAURANT)
    except (PosOrder.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'error': 'Commande introuvable.'}, status=404)

    status = data.get('status')
    # La Cuisine ne peut faire avancer une commande que jusqu'a "Prete" : la
    # remise en salle ou en chambre (Servie) reste au Serveur / Room Service.
    kitchen_allowed_status = {PosOrder.Status.PREPARING, PosOrder.Status.READY}
    if status not in kitchen_allowed_status:
        return JsonResponse({'error': "La Cuisine ne peut faire evoluer une commande que vers 'En préparation' ou 'Prête'."}, status=400)
    if order.status not in active_statuses:
        return JsonResponse({'error': 'Cette commande est déjà servie, annulée ou remboursée.'}, status=409)
    if order.status == PosOrder.Status.SENT:
        # La Cuisine prend la commande directement depuis sa file : sa notification « Nouvelle
        # commande » n'a plus d'objet, elle est marquee lue pour ne pas rester dans la cloche.
        own_notifications = [
            notification
            for notification in Notification.objects.filter(
                establishment=establishment,
                recipient=request.user,
                is_read=False,
                notification_type=Notification.NotificationType.RESERVATION,
            )
            if order.id in (notification.related_order_ids or [])
        ]
        if own_notifications:
            _mark_notifications_read_for(own_notifications, request.user)
    order.status = status
    if not order.kitchen_printed_at:
        order.kitchen_printed_at = timezone.now()
    # Heure « Prete » (temps de preparation du rapport du jour) ; effacee si la commande est remise
    # en preparation (erreur de manipulation).
    order.kitchen_ready_at = timezone.now() if status == PosOrder.Status.READY else None
    order.save(update_fields=['status', 'kitchen_printed_at', 'kitchen_ready_at'])
    # Commande chambre marquee prete par la Cuisine : la Gouvernante deja chargee de la
    # livrer (voir _notify_new_guest_order) doit en etre avertie exactement comme quand
    # c'est le Serveur/Barman qui marque prete depuis pos_order_detail - sinon une
    # commande Restaurant restait prete sans jamais prevenir personne pour aller la
    # chercher.
    if status == PosOrder.Status.READY:
        _notify_order_ready_for_delivery(order, request.user)
    return JsonResponse({'order': _pos_order_payload(order)})


def _kitchen_staff_or_error(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return None, JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Cuisine' not in ROLE_MODULES.get(current_staff.role, []):
        return None, JsonResponse({'error': 'Accès réservé à la Cuisine ou à la Direction.'}, status=403)
    return current_staff, None


@csrf_exempt
@require_http_methods(['GET', 'POST', 'PATCH'])
def kitchen_dish_collection(request):
    """Plats de la carte Restaurant, geres par la Cuisine :
    - plat deja connu (ex : Poulet mayo) : la Cuisine le dit « Disponible » -> il apparait au client ;
      « Termine » -> il disparait du menu client et de la caisse ;
    - nouvelle recette : la Cuisine l'ajoute SANS prix (« prix en attente »), invisible au client ;
      les Managers sont notifies, fixent le prix (ou refusent la recette) et le plat apparait.
    La Cuisine ne modifie jamais un prix. Un plat cuisine n'a pas de stock compte (is_prepared_dish).
    """
    current_staff, error = _kitchen_staff_or_error(request)
    if error:
        return error
    establishment = current_staff.establishment
    is_manager = current_staff.role == StaffMember.Role.MANAGER
    dishes = establishment.stock_products.filter(zone=StockProduct.Zone.RESTAURANT).select_related('proposed_by')

    def listing(status=200, **extra):
        payload = {'dishes': [_kitchen_dish_payload(dish) for dish in dishes.order_by('price_pending', 'name')]}
        payload.update(extra)
        return JsonResponse(payload, status=status)

    if request.method == 'GET':
        return listing()

    data = _payload(request)
    if request.method == 'POST':
        name = (data.get('name') or '').strip()[:120]
        description = (data.get('description') or '').strip()[:240]
        variants = (data.get('variants') or '').strip()[:240]
        if not name:
            return JsonResponse({'error': 'Nom du plat obligatoire.'}, status=400)
        existing = dishes.filter(name__iexact=name).first()
        if existing:
            return JsonResponse({'error': f'« {existing.name} » existe déjà : rendez-le simplement disponible.'}, status=409)
        unit_cost = Decimal('0')
        currency = establishment.default_currency
        price_pending = True
        if is_manager and data.get('unit_cost') not in (None, ''):
            try:
                unit_cost = _money(data.get('unit_cost'))
            except (InvalidOperation, ValueError):
                return JsonResponse({'error': 'Prix invalide.'}, status=400)
            currency = (data.get('currency') or establishment.default_currency).strip().upper()
            if unit_cost <= 0 or currency not in {establishment.default_currency.upper(), establishment.local_currency.upper()}:
                return JsonResponse({'error': 'Prix ou devise invalide.'}, status=400)
            price_pending = False
        dish = StockProduct.objects.create(
            establishment=establishment,
            name=name,
            zone=StockProduct.Zone.RESTAURANT,
            unit='portion',
            quantity=0,
            unit_cost=unit_cost,
            currency=currency,
            is_available=True,
            variants=variants,
            description=description,
            is_prepared_dish=True,
            price_pending=price_pending,
            proposed_by=request.user,
        )
        _write_audit(establishment, request.user, AuditLog.Action.CREATE, 'StockProduct', f'Plat ajoute par la cuisine : {name}', dish.id, request=request)
        if price_pending:
            proposer = current_staff.user.get_full_name() or current_staff.user.email
            managers = establishment.staff_members.select_related('user').filter(role=StaffMember.Role.MANAGER, is_active=True)
            for manager in managers:
                _notify(
                    establishment,
                    title=f'Nouveau plat à tarifer : {name}',
                    message=f'Proposé par {proposer} (Cuisine). Fixez le prix pour qu\'il apparaisse au client.',
                    notification_type=Notification.NotificationType.STOCK,
                    priority=Notification.Priority.HIGH,
                    recipient=manager.user,
                    action_link=f'kitchen_dish:{dish.id}',
                )
        return listing(status=201, dish=_kitchen_dish_payload(dish))

    try:
        dish = dishes.get(id=data.get('dish_id'))
    except (StockProduct.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'error': 'Plat introuvable.'}, status=404)
    action = (data.get('action') or '').strip()

    if action in {'available', 'finished'}:
        dish.is_available = action == 'available'
        dish.save(update_fields=['is_available'])
        _write_audit(
            establishment, request.user, AuditLog.Action.UPDATE, 'StockProduct',
            f"Plat {'disponible' if dish.is_available else 'termine'} : {dish.name}", dish.id, request=request,
        )
        return listing(dish=_kitchen_dish_payload(dish))

    if action == 'set_price':
        if not is_manager:
            return JsonResponse({'error': 'Le prix est fixé par le Manager / Directeur.'}, status=403)
        try:
            unit_cost = _money(data.get('unit_cost'))
        except (InvalidOperation, ValueError):
            return JsonResponse({'error': 'Prix invalide.'}, status=400)
        currency = (data.get('currency') or dish.currency or establishment.default_currency).strip().upper()
        if unit_cost <= 0:
            return JsonResponse({'error': 'Le prix doit être supérieur à 0.'}, status=400)
        if currency not in {establishment.default_currency.upper(), establishment.local_currency.upper()}:
            return JsonResponse({'error': 'Devise invalide.'}, status=400)
        was_pending = dish.price_pending
        old_price = f'{dish.unit_cost} {dish.currency}'
        dish.unit_cost = unit_cost
        dish.currency = currency
        dish.price_pending = False
        dish.save(update_fields=['unit_cost', 'currency', 'price_pending'])
        _write_audit(
            establishment, request.user, AuditLog.Action.UPDATE, 'StockProduct',
            f'Prix du plat {dish.name} : {unit_cost} {currency}', dish.id,
            old_value={'price': old_price}, new_value={'price': f'{unit_cost} {currency}'}, request=request,
        )
        if was_pending and dish.proposed_by_id and dish.proposed_by_id != request.user.id:
            _notify(
                establishment,
                title=f'Prix validé : {dish.name}',
                message=f'{unit_cost} {currency}. ' + ('Le plat est maintenant visible pour les clients.' if dish.is_available else 'Rendez-le disponible pour qu il apparaisse aux clients.'),
                notification_type=Notification.NotificationType.STOCK,
                recipient=dish.proposed_by,
                action_link=f'kitchen_dish:{dish.id}',
            )
        return listing(dish=_kitchen_dish_payload(dish))

    if action == 'reject':
        if not is_manager:
            return JsonResponse({'error': 'Seul le Manager / Directeur peut refuser une recette.'}, status=403)
        if not dish.price_pending:
            return JsonResponse({'error': "Ce plat a déjà un prix : utilisez « Terminé » pour le retirer du menu."}, status=400)
        if dish.pos_items.exists():
            return JsonResponse({'error': 'Ce plat a déjà été commandé : il ne peut pas être supprimé.'}, status=409)
        name, proposer = dish.name, dish.proposed_by
        _write_audit(establishment, request.user, AuditLog.Action.CANCEL, 'StockProduct', f'Recette refusee : {name}', dish.id, request=request)
        dish.delete()
        if proposer and proposer.id != request.user.id:
            reason = (data.get('reason') or '').strip()[:200]
            _notify(
                establishment,
                title=f'Recette refusée : {name}',
                message=reason or 'La Direction n a pas retenu ce plat pour la carte.',
                notification_type=Notification.NotificationType.STOCK,
                recipient=proposer,
            )
        return listing()

    return JsonResponse({'error': 'Action inconnue.'}, status=400)


def _kitchen_dish_payload(dish):
    payload = _stock_product_payload(dish)
    payload['proposed_by'] = (dish.proposed_by.get_full_name() or dish.proposed_by.email) if dish.proposed_by else ''
    payload['created_at'] = dish.created_at.isoformat()
    return payload


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def kitchen_stock_collection(request):
    """Stock vu par la Cuisine : ingredients (zone Cuisine) et articles Restaurant comptes en stock.
    La Cuisine declare ce qu'elle consomme (sortie de stock) et demande un reapprovisionnement
    (demande d'achat envoyee a la Direction). Les entrees de stock restent au Manager / Comptable
    (module Stocks, achats)."""
    current_staff, error = _kitchen_staff_or_error(request)
    if error:
        return error
    establishment = current_staff.establishment
    items = establishment.stock_products.filter(
        Q(zone=StockProduct.Zone.KITCHEN) | Q(zone=StockProduct.Zone.RESTAURANT, is_prepared_dish=False),
    ).order_by('zone', 'name')

    def listing(status=201 if request.method == 'POST' else 200):
        movements = StockMovement.objects.filter(product__in=items).select_related('product').order_by('-created_at')[:30]
        requests = establishment.purchase_requests.filter(service=PurchaseRequest.Service.RESTAURANT).select_related('requested_by', 'reviewed_by').order_by('-requested_at')[:20]
        return JsonResponse({
            'items': [_stock_product_payload(item) for item in items],
            'movements': [_stock_movement_payload(movement) for movement in movements],
            'purchase_requests': [_purchase_request_payload(item) for item in requests],
        }, status=status)

    if request.method == 'GET':
        return listing()

    data = _payload(request)
    action = (data.get('action') or '').strip()
    try:
        quantity = _money(data.get('quantity'))
    except (InvalidOperation, ValueError):
        return JsonResponse({'error': 'Quantité invalide.'}, status=400)
    if quantity <= 0:
        return JsonResponse({'error': 'Quantité obligatoire.'}, status=400)

    if action == 'consume':
        try:
            item = items.get(id=data.get('product_id'))
        except (StockProduct.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Article introuvable.'}, status=404)
        if item.quantity < quantity:
            return JsonResponse({'error': f'Stock insuffisant : il reste {item.quantity} {item.unit}.'}, status=409)
        note = (data.get('note') or '').strip()[:150]
        with transaction.atomic():
            StockMovement.objects.create(
                product=item,
                movement_type=StockMovement.MovementType.OUT,
                quantity=quantity,
                note=f'Cuisine - {note}' if note else 'Cuisine - consommation',
                created_by=request.user,
            )
            item.quantity -= quantity
            update_fields = ['quantity']
            if item.zone == StockProduct.Zone.RESTAURANT and item.quantity <= 0:
                item.is_available = False
                update_fields.append('is_available')
            item.save(update_fields=update_fields)
        return listing()

    if action == 'request':
        item_name = (data.get('item_name') or '').strip()[:160]
        reason = (data.get('reason') or '').strip()[:240] or 'Reapprovisionnement cuisine'
        if not item_name:
            return JsonResponse({'error': 'Article obligatoire.'}, status=400)
        purchase_request = PurchaseRequest.objects.create(
            establishment=establishment,
            service=PurchaseRequest.Service.RESTAURANT,
            item_name=item_name,
            quantity=quantity,
            estimated_amount=0,
            currency=establishment.default_currency,
            reason=reason,
            requested_by=request.user,
        )
        _write_audit(establishment, request.user, AuditLog.Action.CREATE, 'PurchaseRequest', f'Demande achat cuisine : {item_name}', purchase_request.id, request=request)
        _notify(
            establishment, 'Nouvelle demande d achat', f'Cuisine - {item_name} ({quantity})',
            Notification.NotificationType.STOCK, Notification.Priority.HIGH, action_link=f'purchase_request:{purchase_request.id}',
        )
        return listing()

    return JsonResponse({'error': 'Action inconnue.'}, status=400)


@csrf_exempt
@require_http_methods(['GET'])
def housekeeping_delivery_collection(request):
    """Commandes chambre (room-service) dont la Gouvernante connectee a la charge de la
    livraison (PosOrder.assigned_housekeeper, voir _pick_least_busy_housekeeper). Lui
    permet de voir le detail complet (articles, note...) depuis ses notifications
    "Commande a livrer" / "Commande prete" (qui portent son id en related_order_ids,
    voir _notify_new_guest_order et _notify_order_ready_for_delivery) sans lui donner
    acces au module POS complet (tables, encaissement...) qui reste reserve au
    Serveur/Barman et a la Direction.
    """
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if current_staff.role != StaffMember.Role.HOUSEKEEPING:
        return JsonResponse({'error': 'Accès réservé à la Gouvernante.'}, status=403)

    orders = current_staff.pos_orders_to_deliver.select_related('room', 'reservation', 'table').prefetch_related('items', 'items__product').order_by('-created_at')[:40]
    return JsonResponse({'orders': [_pos_order_payload(order) for order in orders]})


@csrf_exempt
@require_http_methods(['GET', 'POST', 'PATCH'])
def pos_table_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'POS' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé au Serveur / Barman ou à la Direction.'}, status=403)
    establishment = current_staff.establishment
    if request.method == 'GET':
        return JsonResponse({'tables': [_pos_table_payload(table) for table in establishment.pos_tables.select_related('assigned_server', 'assigned_server__user')]})
    data = _payload(request)
    if request.method == 'PATCH':
        try:
            table = establishment.pos_tables.get(id=data.get('id'))
        except (PosTable.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Table introuvable.'}, status=404)
        if data.get('status') in PosTable.Status.values:
            table.status = data.get('status')
        table.area = (data.get('area') if data.get('area') is not None else table.area).strip()
        table.save(update_fields=['status', 'area'])
        return JsonResponse({'table': _pos_table_payload(table)})
    if current_staff.role != StaffMember.Role.MANAGER:
        return JsonResponse({'error': 'La création des tables est réservée au Manager / Directeur.'}, status=403)
    name = (data.get('name') or '').strip()
    if not name:
        return JsonResponse({'error': 'Nom de table obligatoire.'}, status=400)
    assigned_server = None
    if data.get('assigned_server_id'):
        try:
            assigned_server = establishment.staff_members.get(id=data.get('assigned_server_id'), role=StaffMember.Role.SERVER)
        except (StaffMember.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Serveur invalide.'}, status=400)
    table = PosTable.objects.create(
        establishment=establishment,
        name=name,
        area=(data.get('area') or '').strip(),
        seats=int(data.get('seats') or 2),
        assigned_server=assigned_server,
        position_x=int(data.get('position_x') or 0),
        position_y=int(data.get('position_y') or 0),
    )
    return JsonResponse({'table': _pos_table_payload(table)}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST', 'PATCH'])
def pos_cash_session_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'POS' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé au Serveur / Barman ou à la Direction.'}, status=403)
    establishment = current_staff.establishment
    if request.method == 'GET':
        sessions = establishment.pos_cash_sessions.select_related('server', 'server__user', 'opened_by', 'closed_by')[:30]
        return JsonResponse({'cash_sessions': [_pos_cash_session_payload(session) for session in sessions]})
    data = _payload(request)
    if request.method == 'PATCH':
        try:
            session = establishment.pos_cash_sessions.get(id=data.get('id'))
        except (PosCashSession.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Session caisse introuvable.'}, status=404)
        session.status = PosCashSession.Status.CLOSED
        session.closing_amount = _money(data.get('closing_amount') or 0)
        session.closed_by = request.user
        session.closed_at = timezone.now()
        session.save(update_fields=['status', 'closing_amount', 'closed_by', 'closed_at'])
        return JsonResponse({'cash_session': _pos_cash_session_payload(session)})
    service = data.get('service') or PosOrder.Service.RESTAURANT
    if service not in PosOrder.Service.values:
        return JsonResponse({'error': 'Service caisse invalide.'}, status=400)
    server = current_staff if current_staff.role == StaffMember.Role.SERVER else None
    session = PosCashSession.objects.create(
        establishment=establishment,
        service=service,
        station_name=(data.get('station_name') or 'Poste POS').strip(),
        server=server,
        opening_float=_money(data.get('opening_float') or 0),
        currency=(data.get('currency') or establishment.default_currency).upper()[:3],
        opened_by=request.user,
    )
    return JsonResponse({'cash_session': _pos_cash_session_payload(session)}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def expense_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if current_staff.role not in {StaffMember.Role.MANAGER, StaffMember.Role.ACCOUNTANT}:
        return JsonResponse({'error': 'Acces reserve au Manager ou au Comptable.'}, status=403)
    establishment = current_staff.establishment

    def payload(expense):
        return {
            'id': expense.id,
            'expense_date': expense.expense_date.isoformat(),
            'description': expense.description,
            'category': expense.category,
            'beneficiary': expense.beneficiary,
            'quantity': float(expense.quantity),
            'amount': float(expense.amount),
            'currency': expense.currency,
            'payment_method': expense.payment_method,
            'payment_method_label': expense.get_payment_method_display(),
            'receipt_reference': expense.receipt_reference,
            'requested_by': expense.requested_by.get_full_name() or expense.requested_by.username if expense.requested_by else '',
            'paid_by': expense.paid_by.get_full_name() or expense.paid_by.username if expense.paid_by else '',
            'authorized_by': expense.authorized_by.get_full_name() or expense.authorized_by.username if expense.authorized_by else '',
            'created_at': expense.created_at.isoformat(),
        }

    if request.method == 'GET':
        expenses = establishment.expenses.select_related('requested_by', 'paid_by', 'authorized_by')
        date_from = request.GET.get('from')
        date_to = request.GET.get('to')
        if date_from:
            try:
                expenses = expenses.filter(expense_date__gte=date.fromisoformat(date_from))
            except ValueError:
                return JsonResponse({'error': 'Date de debut invalide.'}, status=400)
        if date_to:
            try:
                expenses = expenses.filter(expense_date__lte=date.fromisoformat(date_to))
            except ValueError:
                return JsonResponse({'error': 'Date de fin invalide.'}, status=400)
        return JsonResponse({'expenses': [payload(expense) for expense in expenses]})

    data = _payload(request)
    try:
        expense_date = date.fromisoformat(data.get('expense_date') or '')
        amount = _money(data.get('amount'))
        quantity = Decimal(str(data.get('quantity') or 1)).quantize(Decimal('0.01'))
    except (TypeError, ValueError, InvalidOperation):
        return JsonResponse({'error': 'Date, quantite ou montant invalide.'}, status=400)
    description = (data.get('description') or '').strip()
    category = (data.get('category') or '').strip()
    currency = (data.get('currency') or establishment.default_currency).strip().upper()
    payment_method = data.get('payment_method') or HotelExpense.PaymentMethod.CASH
    if not description or not category:
        return JsonResponse({'error': 'Designation et categorie sont obligatoires.'}, status=400)
    if amount <= 0 or quantity <= 0:
        return JsonResponse({'error': 'Le montant et la quantite doivent etre positifs.'}, status=400)
    if len(currency) != 3:
        return JsonResponse({'error': 'Devise invalide.'}, status=400)
    if payment_method not in HotelExpense.PaymentMethod.values:
        return JsonResponse({'error': 'Moyen de paiement invalide.'}, status=400)
    expense = HotelExpense.objects.create(
        establishment=establishment,
        expense_date=expense_date,
        description=description[:180],
        category=category[:80],
        beneficiary=(data.get('beneficiary') or '').strip()[:160],
        quantity=quantity,
        amount=amount,
        currency=currency,
        payment_method=payment_method,
        receipt_reference=(data.get('receipt_reference') or '').strip()[:120],
        requested_by=request.user,
        paid_by=request.user,
        authorized_by=request.user if current_staff.role == StaffMember.Role.MANAGER else None,
    )
    _write_audit(establishment, request.user, AuditLog.Action.CREATE, 'HotelExpense', f'Depense enregistree: {expense.description} - {expense.amount} {expense.currency}', expense.id, request=request)
    return JsonResponse({'expense': payload(expense)}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def stock_product_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Stocks' not in ROLE_MODULES.get(current_staff.role, []):
        return JsonResponse({'error': 'Accès réservé au Manager ou au Comptable.'}, status=403)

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
        return JsonResponse({'error': 'Quantités et coûts doivent être positifs.'}, status=400)
    if len(currency) != 3:
        return JsonResponse({'error': 'Devise invalide.'}, status=400)
    if current_staff.establishment.stock_products.filter(name=name, zone=zone).exists():
        return JsonResponse({'error': 'Ce produit existe déjà dans cette zone.'}, status=409)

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
        return JsonResponse({'error': 'Accès réservé au Manager ou au Comptable.'}, status=403)

    data = _payload(request)
    try:
        product = current_staff.establishment.stock_products.get(id=data.get('product_id'))
    except (StockProduct.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'error': 'Produit invalide pour cet hôtel.'}, status=400)
    movement_type = data.get('movement_type') or StockMovement.MovementType.IN
    quantity = _money(data.get('quantity'))
    note = (data.get('note') or '').strip()
    if movement_type not in StockMovement.MovementType.values:
        return JsonResponse({'error': 'Type de mouvement invalide.'}, status=400)
    if quantity <= 0:
        return JsonResponse({'error': 'Quantité obligatoire.'}, status=400)
    if product.is_prepared_dish:
        return JsonResponse({'error': "Plat cuisiné : pas de stock à compter. Sa disponibilité se gère depuis l'écran Cuisine."}, status=400)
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
        # Un produit tombe a 0 etait marque "en rupture" par le POS, mais un reapprovisionnement ne le
        # remettait jamais en vente : la disponibilite suit desormais la quantite.
        product.is_available = product.quantity > 0
        product.save(update_fields=['quantity', 'is_available'])

    return JsonResponse({'product': _stock_product_payload(product), 'movement': _stock_movement_payload(movement)}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST', 'PATCH'])
def maintenance_ticket_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if 'Maintenance' not in ROLE_MODULES.get(current_staff.role, []) and current_staff.role != StaffMember.Role.MANAGER:
        return JsonResponse({'error': 'Accès réservé à la Maintenance ou à la Direction.'}, status=403)

    if request.method == 'GET':
        tickets = current_staff.establishment.maintenance_tickets.select_related('room')
        return JsonResponse({'tickets': [_maintenance_ticket_payload(ticket) for ticket in tickets]})

    data = _payload(request)
    if request.method == 'PATCH':
        # La Gouvernante peut signaler un incident (POST) mais seule l'equipe
        # Maintenance ou la Direction peut faire evoluer / cloturer un ticket :
        # signaler et resoudre restent deux responsabilites distinctes.
        if current_staff.role not in {StaffMember.Role.MAINTENANCE, StaffMember.Role.MANAGER}:
            return JsonResponse({'error': "Seule l'équipe Maintenance ou la Direction peut mettre à jour un incident."}, status=403)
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
            return JsonResponse({'error': 'Chambre invalide pour cet hôtel.'}, status=400)
    if not title:
        return JsonResponse({'error': 'Titre incident obligatoire.'}, status=400)
    if priority not in MaintenanceTicket.Priority.values:
        return JsonResponse({'error': 'Priorité invalide.'}, status=400)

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
def guest_request_collection(request):
    """Demandes clients non-marchandes (serviettes, nettoyage, intervention,
    appel reception) cote staff. Chaque role ne voit que les demandes qui lui
    appartiennent (routage automatique via GUEST_REQUEST_ROLES) ; une Gouvernante
    ne voit en plus que les demandes qui lui sont personnellement assignees
    (voir public_guest_request) ; le Manager/Directeur voit l'ensemble, sans
    aucune restriction."""
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)

    is_manager = current_staff.role == StaffMember.Role.MANAGER
    if is_manager:
        visible_types = list(GuestRequest.RequestType.values)
    else:
        visible_types = [
            request_type for request_type, roles in GUEST_REQUEST_ROLES.items()
            if current_staff.role in roles
        ]
    if not visible_types:
        return JsonResponse({'error': 'Accès réservé aux services concernes par les demandes clients.'}, status=403)

    # Au-dela du type de demande, une Gouvernante ne doit voir que celles qui lui
    # sont personnellement assignees (chacun voit ce qui lui appartient) ; seul le
    # Manager echappe a cette restriction supplementaire.
    scope_to_self = not is_manager and current_staff.role == StaffMember.Role.HOUSEKEEPING

    establishment = current_staff.establishment
    if request.method == 'GET':
        requests_qs = establishment.guest_requests.filter(request_type__in=visible_types)
        if scope_to_self:
            requests_qs = requests_qs.filter(assigned_to=current_staff)
        requests_qs = requests_qs.select_related('room', 'reservation', 'reservation__guest', 'assigned_to', 'assigned_to__user')[:100]
        return JsonResponse({'requests': [_guest_request_payload(item) for item in requests_qs]})

    data = _payload(request)
    try:
        lookup = establishment.guest_requests.filter(id=data.get('request_id'), request_type__in=visible_types)
        if scope_to_self:
            lookup = lookup.filter(assigned_to=current_staff)
        guest_request = lookup.get()
    except (GuestRequest.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'error': 'Demande introuvable ou hors de votre perimetre.'}, status=404)
    status = data.get('status') or guest_request.status
    if status not in GuestRequest.Status.values:
        return JsonResponse({'error': 'Statut invalide.'}, status=400)
    guest_request.status = status
    guest_request.handled_by = request.user
    guest_request.resolved_at = timezone.now() if status in {GuestRequest.Status.DONE, GuestRequest.Status.CANCELLED} else None
    guest_request.save(update_fields=['status', 'handled_by', 'resolved_at'])
    _write_audit(
        establishment,
        request.user,
        AuditLog.Action.UPDATE,
        'GuestRequest',
        f'Demande {guest_request.get_request_type_display()} -> {guest_request.get_status_display()}',
        guest_request.id,
        request=request,
    )
    return JsonResponse({'request': _guest_request_payload(guest_request)})


@csrf_exempt
@require_http_methods(['GET', 'PATCH'])
def notification_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)

    notifications = _notifications_visible_to(current_staff.establishment, current_staff)
    if request.method == 'PATCH':
        data = _payload(request)
        notification_id = data.get('notification_id')
        if notification_id == 'all':
            # "Non lues du point de vue de current_staff.user" : ses propres notifications
            # (recipient=lui) avec is_read=False, plus les diffusions generales qu'il n'a
            # pas encore lues lui-meme (voir _mark_notifications_read_for / NotificationRead)
            # - jamais celles qu'un collegue a deja lues pour son propre compte.
            unread = list(
                notifications.filter(Q(recipient=current_staff.user, is_read=False) | Q(recipient__isnull=True))
                .exclude(recipient__isnull=True, reads__user=current_staff.user)
            )
            acked = _mark_notifications_read_for(unread, current_staff.user)
            _ack_sent_orders_from_notifications(acked)
        else:
            try:
                notification = notifications.get(id=notification_id)
            except (Notification.DoesNotExist, ValueError, TypeError):
                return JsonResponse({'error': 'Notification introuvable.'}, status=404)
            acked = _mark_notifications_read_for([notification], current_staff.user)
            _ack_sent_orders_from_notifications(acked)

    notifications = notifications[:40]
    broadcast_read_at = _broadcast_read_map(notifications, current_staff.user)
    return JsonResponse({
        'unread_count': _unread_notification_count(current_staff.establishment, current_staff),
        'notifications': [_notification_payload(notification, broadcast_read_at.get(notification.id)) for notification in notifications],
    })


@csrf_exempt
@require_http_methods(['GET', 'POST', 'PATCH'])
def manager_approval_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if current_staff.role not in {StaffMember.Role.MANAGER, StaffMember.Role.RECEPTIONIST, StaffMember.Role.ACCOUNTANT}:
        return JsonResponse({'error': 'Accès réservé aux opérations de réception, finance ou direction.'}, status=403)

    establishment = current_staff.establishment
    if request.method == 'GET':
        approvals = establishment.manager_approvals.select_related('reservation', 'reservation__guest', 'reservation__room', 'requested_by', 'reviewed_by')[:80]
        return JsonResponse({'approvals': [_approval_payload(approval) for approval in approvals]})

    data = _payload(request)
    if request.method == 'PATCH':
        if current_staff.role != StaffMember.Role.MANAGER:
            return JsonResponse({'error': 'Validation réservée au Manager / Directeur.'}, status=403)
        try:
            approval = establishment.manager_approvals.select_related('reservation', 'reservation__guest', 'reservation__room').get(id=data.get('approval_id'))
        except (ManagerApproval.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Demande de validation introuvable.'}, status=404)
        status = data.get('status') or approval.status
        if status not in [ManagerApproval.Status.APPROVED, ManagerApproval.Status.REJECTED]:
            return JsonResponse({'error': 'Décision manager invalide.'}, status=400)
        if approval.status != ManagerApproval.Status.PENDING:
            # Une demande deja tranchee ne se retraite pas : son effet (remise, remboursement...)
            # serait applique une seconde fois.
            return JsonResponse({'error': 'Cette demande a déjà été traitée.'}, status=409)
        approval.status = status
        approval.reviewed_by = request.user
        approval.reviewed_note = (data.get('reviewed_note') or '').strip()[:240]
        approval.reviewed_at = timezone.now()
        with transaction.atomic():
            if status == ManagerApproval.Status.APPROVED:
                approval.applied_summary = _apply_manager_approval(approval, request.user, request)[:240]
                approval.applied_at = timezone.now()
            approval.save(update_fields=['status', 'reviewed_by', 'reviewed_note', 'reviewed_at', 'applied_summary', 'applied_at'])
        _write_audit(establishment, request.user, AuditLog.Action.UPDATE, 'ManagerApproval', f'Demande {approval.get_approval_type_display()} {approval.get_status_display()}', approval.id, request=request)
        _notify(
            establishment,
            f'Demande {approval.get_status_display().lower()}',
            ' - '.join(part for part in [
                f'{approval.get_approval_type_display()} - {approval.reason}',
                approval.applied_summary,
                f'Note : {approval.reviewed_note}' if approval.reviewed_note else '',
            ] if part)[:240],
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
            return JsonResponse({'error': 'Réservation invalide pour cet hôtel.'}, status=400)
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
def purchase_request_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    establishment = current_staff.establishment
    if request.method == 'GET':
        requests = establishment.purchase_requests.select_related('requested_by', 'reviewed_by')[:80]
        return JsonResponse({'purchase_requests': [_purchase_request_payload(item) for item in requests]})

    data = _payload(request)
    if request.method == 'PATCH':
        if current_staff.role != StaffMember.Role.MANAGER:
            return JsonResponse({'error': 'Validation réservée au Manager / Directeur.'}, status=403)
        try:
            purchase_request = establishment.purchase_requests.get(id=data.get('request_id'))
        except (PurchaseRequest.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Demande d achat introuvable.'}, status=404)
        if purchase_request.status != PurchaseRequest.Status.PENDING:
            return JsonResponse({'error': 'Cette demande a déjà été traitée.'}, status=400)
        status = data.get('status')
        if status not in {PurchaseRequest.Status.APPROVED, PurchaseRequest.Status.REJECTED}:
            return JsonResponse({'error': 'Décision d achat invalide.'}, status=400)
        purchase_request.status = status
        purchase_request.reviewed_by = request.user
        purchase_request.reviewed_note = (data.get('reviewed_note') or '').strip()[:240]
        purchase_request.reviewed_at = timezone.now()
        purchase_request.save(update_fields=['status', 'reviewed_by', 'reviewed_note', 'reviewed_at'])
        _write_audit(establishment, request.user, AuditLog.Action.UPDATE, 'PurchaseRequest', f'Demande achat {purchase_request.get_status_display()}: {purchase_request.item_name}', purchase_request.id, request=request)
        # Le demandeur voit la decision et, en cas de refus, le motif donne par la Direction.
        decision_message = f'{purchase_request.get_service_display()} - {purchase_request.item_name}'
        if purchase_request.reviewed_note:
            decision_message += f' - Motif : {purchase_request.reviewed_note}'
        _notify(
            establishment,
            f'Demande achat {purchase_request.get_status_display().lower()}',
            decision_message,
            Notification.NotificationType.STOCK,
            Notification.Priority.NORMAL,
            purchase_request.requested_by,
            action_link=f'purchase_request:{purchase_request.id}',
        )
        return JsonResponse({'purchase_request': _purchase_request_payload(purchase_request)})

    service = data.get('service')
    if service not in PurchaseRequest.Service.values:
        return JsonResponse({'error': 'Service demandeur invalide.'}, status=400)
    item_name = (data.get('item_name') or '').strip()
    reason = (data.get('reason') or '').strip()
    quantity = _money(data.get('quantity'))
    estimated_amount = _money(data.get('estimated_amount'))
    currency = (data.get('currency') or establishment.default_currency).strip().upper()
    if not item_name or not reason:
        return JsonResponse({'error': 'Article et motif obligatoires.'}, status=400)
    if quantity <= 0 or estimated_amount < 0 or len(currency) != 3:
        return JsonResponse({'error': 'Quantité, montant ou devise invalide.'}, status=400)
    purchase_request = PurchaseRequest.objects.create(
        establishment=establishment,
        service=service,
        item_name=item_name,
        quantity=quantity,
        estimated_amount=estimated_amount,
        currency=currency,
        reason=reason,
        requested_by=request.user,
    )
    _write_audit(establishment, request.user, AuditLog.Action.CREATE, 'PurchaseRequest', f'Demande achat creee: {item_name}', purchase_request.id, request=request)
    _notify(
        establishment, 'Nouvelle demande d achat', f'{purchase_request.get_service_display()} - {item_name}',
        Notification.NotificationType.STOCK, Notification.Priority.HIGH, action_link=f'purchase_request:{purchase_request.id}',
    )
    return JsonResponse({'purchase_request': _purchase_request_payload(purchase_request)}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST', 'PATCH'])
def purchase_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if current_staff.role not in {StaffMember.Role.MANAGER, StaffMember.Role.ACCOUNTANT}:
        return JsonResponse({'error': 'Accès réservé au Manager / Directeur ou au Comptable.'}, status=403)

    establishment = current_staff.establishment
    if request.method == 'GET':
        suppliers = establishment.suppliers.all()
        orders = establishment.purchase_orders.select_related('supplier', 'created_by').prefetch_related('lines__product')[:80]
        return JsonResponse({
            'suppliers': [_supplier_payload(supplier) for supplier in suppliers],
            'purchase_orders': [_purchase_order_payload(order) for order in orders],
        })

    data = _payload(request)
    if request.method == 'PATCH':
        try:
            order = establishment.purchase_orders.select_related('supplier').prefetch_related('lines__product').get(id=data.get('order_id'))
        except (PurchaseOrder.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Bon de commande introuvable.'}, status=404)
        status = data.get('status') or order.status
        if status not in PurchaseOrder.Status.values:
            return JsonResponse({'error': 'Statut de commande invalide.'}, status=400)
        if status in {PurchaseOrder.Status.PARTIALLY_RECEIVED, PurchaseOrder.Status.RECEIVED}:
            received_items = data.get('received_items') or []
            if not order.lines.exists():
                return JsonResponse({'error': 'Ajoutez au moins une ligne avant de receptionner ce bon.'}, status=400)
            received_by_product = {}
            for item in received_items:
                try:
                    quantity = _money(item.get('quantity'))
                    product_id = int(item.get('product_id'))
                except (AttributeError, TypeError, ValueError):
                    return JsonResponse({'error': 'Ligne de réception invalide.'}, status=400)
                if quantity <= 0:
                    return JsonResponse({'error': 'Les quantités reçues doivent être positives.'}, status=400)
                received_by_product[product_id] = received_by_product.get(product_id, Decimal('0')) + quantity
            with transaction.atomic():
                locked_order = establishment.purchase_orders.select_for_update().get(id=order.id)
                lines = {line.product_id: line for line in locked_order.lines.select_related('product')}
                for product_id, quantity in received_by_product.items():
                    line = lines.get(product_id)
                    if line is None or line.received_quantity + quantity > line.ordered_quantity:
                        return JsonResponse({'error': 'La quantité reçue depasse la quantité commandee.'}, status=400)
                    line.received_quantity += quantity
                    line.save(update_fields=['received_quantity'])
                    product = StockProduct.objects.select_for_update().get(id=product_id, establishment=establishment)
                    product.quantity = F('quantity') + quantity
                    product.is_available = True
                    product.save(update_fields=['quantity', 'is_available'])
                    StockMovement.objects.create(product=product, movement_type=StockMovement.MovementType.IN, quantity=quantity, note=f'Reception {locked_order.order_number}', created_by=request.user)
                all_received = all(line.received_quantity >= line.ordered_quantity for line in locked_order.lines.all())
                locked_order.status = PurchaseOrder.Status.RECEIVED if all_received else PurchaseOrder.Status.PARTIALLY_RECEIVED
                locked_order.received_at = timezone.now()
                locked_order.save(update_fields=['status', 'received_at'])
                order = locked_order
        else:
            order.status = status
            order.save(update_fields=['status'])
        _write_audit(establishment, request.user, AuditLog.Action.UPDATE, 'PurchaseOrder', f'Bon {order.order_number}: {order.get_status_display()}', order.id, request=request)
        _notify(establishment, 'Reception de marchandises', f'{order.order_number} - {order.get_status_display()}', Notification.NotificationType.STOCK, Notification.Priority.NORMAL)
        return JsonResponse({'purchase_order': _purchase_order_payload(order)})

    if data.get('kind') == 'line':
        try:
            order = establishment.purchase_orders.get(id=data.get('order_id'))
            product = establishment.stock_products.get(id=data.get('product_id'))
            ordered_quantity = _money(data.get('quantity'))
            unit_cost = _money(data.get('unit_cost') or product.unit_cost)
        except (PurchaseOrder.DoesNotExist, StockProduct.DoesNotExist, AttributeError, TypeError, ValueError):
            return JsonResponse({'error': 'Bon ou produit de stock invalide.'}, status=400)
        if order.status in {PurchaseOrder.Status.RECEIVED, PurchaseOrder.Status.CANCELED}:
            return JsonResponse({'error': 'Ce bon ne peut plus être modifié.'}, status=400)
        if ordered_quantity <= 0 or unit_cost < 0:
            return JsonResponse({'error': 'Quantité ou coût unitaire invalide.'}, status=400)
        line, created = PurchaseOrderLine.objects.get_or_create(
            purchase_order=order,
            product=product,
            defaults={'ordered_quantity': ordered_quantity, 'unit_cost': unit_cost},
        )
        if not created:
            line.ordered_quantity += ordered_quantity
            line.unit_cost = unit_cost
            line.save(update_fields=['ordered_quantity', 'unit_cost'])
        _sync_purchase_order_total(order)
        _write_audit(establishment, request.user, AuditLog.Action.UPDATE, 'PurchaseOrder', f'Ligne ajoutee au bon {order.order_number}: {product.name}', order.id, request=request)
        return JsonResponse({'purchase_order': _purchase_order_payload(order)})

    if data.get('kind') == 'supplier':
        name = (data.get('name') or '').strip()
        if not name:
            return JsonResponse({'error': 'Nom fournisseur obligatoire.'}, status=400)
        if establishment.suppliers.filter(name=name).exists():
            return JsonResponse({'error': 'Ce fournisseur existe déjà.'}, status=409)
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
        return JsonResponse({'error': 'Fournisseur invalide pour cet hôtel.'}, status=400)
    total_amount = _money(data.get('total_amount'))
    currency = (data.get('currency') or establishment.default_currency).strip().upper()
    if total_amount < 0 or len(currency) != 3:
        return JsonResponse({'error': 'Montant ou devise invalide.'}, status=400)
    expected_date = None
    if data.get('expected_date'):
        try:
            expected_date = date.fromisoformat(data.get('expected_date'))
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Date de réception attendue invalide.'}, status=400)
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
    for item in data.get('items') or []:
        try:
            product = establishment.stock_products.get(id=item.get('product_id'))
            ordered_quantity = _money(item.get('quantity'))
            unit_cost = _money(item.get('unit_cost') or product.unit_cost)
        except (StockProduct.DoesNotExist, AttributeError, TypeError, ValueError):
            order.delete()
            return JsonResponse({'error': 'Produit de stock invalide.'}, status=400)
        if ordered_quantity <= 0 or unit_cost < 0:
            order.delete()
            return JsonResponse({'error': 'Quantité ou coût unitaire invalide.'}, status=400)
        PurchaseOrderLine.objects.create(purchase_order=order, product=product, ordered_quantity=ordered_quantity, unit_cost=unit_cost)
    _sync_purchase_order_total(order)
    _write_audit(establishment, request.user, AuditLog.Action.CREATE, 'PurchaseOrder', f'Bon de commande cree: {order.order_number}', order.id, request=request)
    _notify(establishment, 'Bon de commande cree', f'{supplier.name} - {order.order_number}', Notification.NotificationType.STOCK, Notification.Priority.NORMAL)
    return JsonResponse({'purchase_order': _purchase_order_payload(order)}, status=201)


def _sync_purchase_order_total(order):
    # Le montant d'un bon de commande suit ses lignes (quantite x cout unitaire) des qu'il en a :
    # auparavant il restait fige sur le "montant estime" saisi a la creation, meme apres ajout de lignes.
    lines_total = sum((line.ordered_quantity * line.unit_cost for line in order.lines.all()), Decimal('0'))
    if lines_total > 0 and lines_total != order.total_amount:
        order.total_amount = _money(lines_total)
        order.save(update_fields=['total_amount'])


@require_http_methods(['GET'])
def audit_log_collection(request):
    current_staff = _current_staff(request)
    if current_staff is None:
        return JsonResponse({'error': 'Connexion requise.'}, status=401)
    if current_staff.role not in {StaffMember.Role.MANAGER, StaffMember.Role.ACCOUNTANT}:
        return JsonResponse({'error': 'Accès réservé au Manager / Directeur ou au Comptable.'}, status=403)

    logs = current_staff.establishment.audit_logs.select_related('user')
    report_date = request.GET.get('date')
    object_type = request.GET.get('object_type')
    summary_query = request.GET.get('summary')
    if report_date:
        try:
            selected_date = datetime.strptime(report_date, '%Y-%m-%d').date()
        except ValueError:
            return JsonResponse({'error': 'Date invalide (format attendu: AAAA-MM-JJ).'}, status=400)
        logs = logs.filter(created_at__date=selected_date)
    if object_type:
        logs = logs.filter(object_type=object_type)
    if summary_query:
        logs = logs.filter(summary__icontains=summary_query)
    if not report_date and not object_type and not summary_query:
        logs = logs[:80]
    else:
        logs = logs.order_by('created_at', 'id')
    return JsonResponse({'logs': [_audit_payload(log) for log in logs]})


@require_http_methods(['GET'])
def establishment_overview(request, slug):
    establishment = get_object_or_404(Establishment, slug=slug)
    rooms = establishment.rooms.select_related('category')
    categories = establishment.room_categories.all()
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
            # En-tete imprime sur les factures, recus et tickets (Parametres du Manager).
            'receipt_header': _hotel_receipt_header(establishment),
            'manager_configured': establishment.staff_members.filter(role=StaffMember.Role.MANAGER).exists(),
            'room_stats': _room_stats(establishment),
            'room_categories': [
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
    _enforce_billing(establishment)
    if not establishment.is_public or establishment.subscription_status == Establishment.SubscriptionStatus.SUSPENDED:
        return JsonResponse({'error': 'Le site public de cet hôtel est désactivé.'}, status=404)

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
            return JsonResponse({'error': 'Catégorie de chambre invalide.'}, status=400)
        try:
            arrival = date.fromisoformat(arrival_date)
            departure = date.fromisoformat(departure_date)
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Dates de séjour invalides.'}, status=400)
        if departure <= arrival:
            return JsonResponse({'error': 'La date de départ doit être après la date d arrivée.'}, status=400)

        room = None
        for candidate in category.rooms.filter(status=Room.RoomStatus.AVAILABLE):
            if not _room_has_overlap(candidate, arrival, departure):
                room = candidate
                break
        if room is None:
            return JsonResponse({'error': 'Aucune chambre disponible dans cette catégorie pour cette période.'}, status=409)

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
    resolve = _site_image_resolver(establishment)
    categories = []
    for category in establishment.room_categories.all():
        profile = public_site.merged_category_profile(category.name, category.public_profile)
        if profile['hidden']:
            continue
        categories.append(
            {
                'id': category.id,
                'name': category.name,
                'nightly_rate': float(category.nightly_rate),
                'currency': category.currency,
                'rooms': category.rooms.count(),
                'available_rooms': category.rooms.filter(status=Room.RoomStatus.AVAILABLE).count(),
                'public': public_site.resolve_images(profile, resolve),
            }
        )
    categories.sort(key=lambda item: item['public']['position'])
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
            'categories': categories,
            # Tout le contenu de la page (textes FR/EN, images, sections, couleurs), gere par le Manager.
            'site': public_site.resolve_images(public_site.merged_site(establishment.public_site), resolve),
        }
    )


# ---------------------------------------------------------------------------
# Site public : contenu et images geres par le Manager (Parametres > Site public)
# ---------------------------------------------------------------------------

SITE_IMAGE_MAX_BYTES = 8 * 1024 * 1024
SITE_IMAGE_MAX_COUNT = 300
SITE_IMAGE_SIGNATURES = (
    (b'\xff\xd8\xff', 'image/jpeg'),
    (b'\x89PNG\r\n\x1a\n', 'image/png'),
    (b'GIF87a', 'image/gif'),
    (b'GIF89a', 'image/gif'),
)


def _site_image_type(data):
    for signature, content_type in SITE_IMAGE_SIGNATURES:
        if data.startswith(signature):
            return content_type
    if len(data) > 12 and data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    return None


def _site_image_url(establishment, image_id):
    return f'/api/public/hotels/{establishment.slug}/images/{image_id}/'


def _site_image_resolver(establishment):
    """Fonction ref -> adresse : img:<id> (image de cet hotel) ou lien https, sinon ''."""
    image_ids = set(establishment.site_images.values_list('id', flat=True))

    def resolve(ref):
        if not isinstance(ref, str) or not ref:
            return ''
        if ref.startswith('img:'):
            try:
                image_id = int(ref[4:])
            except ValueError:
                return ''
            return _site_image_url(establishment, image_id) if image_id in image_ids else ''
        return ref if re.match(r'^https?://', ref, re.IGNORECASE) else ''

    return resolve


def _site_image_payload(image, establishment, used_ids=None):
    return {
        'id': image.id,
        'ref': f'img:{image.id}',
        'url': _site_image_url(establishment, image.id),
        'file_name': image.file_name,
        'content_type': image.content_type,
        'size': image.size,
        'width': image.width,
        'height': image.height,
        'used': image.id in used_ids if used_ids is not None else None,
        'created_at': image.created_at.isoformat() if image.created_at else None,
    }


def _site_manager(request):
    """(staff, None) pour le Manager connecte, sinon (None, reponse d'erreur)."""
    current_staff = _current_staff(request)
    if current_staff is None:
        return None, JsonResponse({'error': 'Connexion requise.'}, status=401)
    if current_staff.role != StaffMember.Role.MANAGER:
        return None, JsonResponse({'error': 'Accès réservé au Manager / Directeur.'}, status=403)
    return current_staff, None


def _site_editor_payload(establishment):
    stored_site = public_site.merged_site(establishment.public_site)
    used_ids = public_site.image_ids_in(stored_site)
    categories = []
    for category in establishment.room_categories.all():
        profile = public_site.merged_category_profile(category.name, category.public_profile)
        used_ids |= public_site.image_ids_in(profile)
        categories.append(
            {
                'id': category.id,
                'name': category.name,
                'nightly_rate': float(category.nightly_rate),
                'currency': category.currency,
                'rooms': category.rooms.count(),
                'profile': profile,
                'defaults': public_site.default_category_profile(category.name),
            }
        )
    # Le contenu des images (colonne data) n'est jamais charge pour la liste.
    images = establishment.site_images.defer('data')
    return {
        'site': stored_site,
        'defaults': public_site.default_site(),
        'categories': categories,
        'images': [_site_image_payload(image, establishment, used_ids) for image in images],
        'hotel': {
            'name': establishment.name,
            'slug': establishment.slug,
            'city': establishment.city,
            'address': establishment.address,
            'phone': establishment.phone,
            'email': establishment.email,
            'is_public': establishment.is_public,
        },
        'options': {
            'sections': list(public_site.SECTION_KEYS),
            'icons': list(public_site.ICONS),
            'socials': list(public_site.SOCIAL_KEYS),
            'max_image_bytes': SITE_IMAGE_MAX_BYTES,
        },
    }


@csrf_exempt
@require_http_methods(['GET', 'PATCH'])
def management_public_site(request):
    current_staff, error = _site_manager(request)
    if error:
        return error
    establishment = current_staff.establishment
    if request.method == 'PATCH':
        try:
            data = _payload(request)
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({'error': 'Contenu invalide.'}, status=400)
        if not isinstance(data, dict):
            return JsonResponse({'error': 'Contenu invalide.'}, status=400)
        image_ids = set(establishment.site_images.values_list('id', flat=True))
        with transaction.atomic():
            if 'site' in data:
                cleaned = public_site.clean_site(data.get('site'), image_ids)
                establishment.public_site = public_site.stored_diff(cleaned, public_site.DEFAULT_SITE)
                establishment.save(update_fields=['public_site'])
            profiles = data.get('categories')
            if isinstance(profiles, dict):
                for category in establishment.room_categories.all():
                    incoming = profiles.get(str(category.id))
                    if incoming is None:
                        continue
                    # Nom et tarif de la categorie, modifiables depuis la fiche de la chambre.
                    pricing = incoming.get('pricing') if isinstance(incoming, dict) else None
                    if pricing is not None:
                        _, pricing_error, pricing_status = _apply_category_pricing(category, pricing, request)
                        if pricing_error:
                            transaction.set_rollback(True)
                            return JsonResponse({'error': f'{category.name} : {pricing_error}'}, status=pricing_status)
                    default = public_site.default_category_profile(category.name)
                    cleaned = public_site.clean_category_profile(incoming, default, image_ids)
                    category.public_profile = public_site.stored_diff(cleaned, default)
                    category.save(update_fields=['public_profile'])
        _write_audit(establishment, request.user, AuditLog.Action.UPDATE, 'PublicSite', 'Site public modifié', establishment.id, request=request)
    return JsonResponse(_site_editor_payload(establishment))


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def management_site_images(request):
    current_staff, error = _site_manager(request)
    if error:
        return error
    establishment = current_staff.establishment
    if request.method == 'POST':
        upload = request.FILES.get('file')
        if upload is None:
            return JsonResponse({'error': 'Aucune image reçue.'}, status=400)
        if upload.size > SITE_IMAGE_MAX_BYTES:
            return JsonResponse({'error': 'Image trop lourde (8 Mo maximum).'}, status=400)
        if establishment.site_images.count() >= SITE_IMAGE_MAX_COUNT:
            return JsonResponse({'error': f'Médiathèque pleine ({SITE_IMAGE_MAX_COUNT} images). Supprimez des images inutilisées.'}, status=400)
        data = upload.read()
        content_type = _site_image_type(data)
        if content_type is None:
            return JsonResponse({'error': 'Format non pris en charge : envoyez une image JPEG, PNG, WebP ou GIF.'}, status=400)

        def dimension(name):
            try:
                value = int(request.POST.get(name) or 0)
            except ValueError:
                return None
            return value if 0 < value <= 20000 else None

        image = SiteImage.objects.create(
            establishment=establishment,
            data=data,
            content_type=content_type,
            file_name=(upload.name or '')[:160],
            size=len(data),
            width=dimension('width'),
            height=dimension('height'),
            uploaded_by=request.user,
        )
        return JsonResponse({'image': _site_image_payload(image, establishment, set())}, status=201)
    payload = _site_editor_payload(establishment)
    return JsonResponse({'images': payload['images']})


@csrf_exempt
@require_http_methods(['DELETE'])
def management_site_image_detail(request, image_id):
    current_staff, error = _site_manager(request)
    if error:
        return error
    image = get_object_or_404(SiteImage, id=image_id, establishment=current_staff.establishment)
    image.delete()
    return JsonResponse({'deleted': image_id})


@require_http_methods(['GET', 'HEAD'])
def public_site_image(request, slug, image_id):
    image = get_object_or_404(SiteImage, id=image_id, establishment__slug=slug)
    etag = f'"site-image-{image.id}-{image.size}"'
    if request.headers.get('If-None-Match') == etag:
        return HttpResponseNotModified()
    response = HttpResponse(bytes(image.data), content_type=image.content_type)
    # Une image n'est jamais modifiee (on en envoie une nouvelle) : cache long cote navigateur.
    response['Cache-Control'] = 'public, max-age=31536000, immutable'
    response['ETag'] = etag
    response['X-Content-Type-Options'] = 'nosniff'
    return response


def _guest_access_error(establishment, room_number, access_code):
    """Distingue un code d'acces chambre perime (sejour termine : check-out, no-show,
    annulation) d'un code simplement invalide, pour afficher au client un message
    approprie plutot qu'une erreur generique qui l'inciterait a reessayer pour rien.
    Retourne un JsonResponse a renvoyer tel quel.
    """
    ended_stay = establishment.reservations.filter(
        room__number=room_number,
        guest_access_code=access_code,
        status__in=[
            Reservation.ReservationStatus.CHECKED_OUT,
            Reservation.ReservationStatus.NO_SHOW,
            Reservation.ReservationStatus.CANCELED,
        ],
    ).exists()
    if ended_stay:
        return JsonResponse(
            {
                'expired': True,
                'hotel_name': establishment.name,
                'error': f"Vous n'êtes plus dans cette chambre. Merci d'avoir sejourne chez {establishment.name}.",
            },
            status=410,
        )
    return JsonResponse(
        {'error': "Accès invalide. Vérifiez le numéro de chambre et le code remis à la réception."},
        status=404,
    )


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def public_room_service(request, slug, room_number, code):
    """Espace client en chambre : consulter le menu Restaurant/Bar/Blanchisserie
    et passer commande sans compte staff, a partir du numero de chambre et du
    code d'acces remis a la reception au moment du check-in.
    """
    establishment = get_object_or_404(Establishment, slug=slug)
    access_code = (code or '').strip().upper()

    try:
        reservation = establishment.reservations.select_related('room', 'guest').get(
            room__number=room_number,
            guest_access_code=access_code,
            status=Reservation.ReservationStatus.CHECKED_IN,
        )
    except Reservation.DoesNotExist:
        return _guest_access_error(establishment, room_number, access_code)

    service_zones = [StockProduct.Zone.RESTAURANT, StockProduct.Zone.BAR, StockProduct.Zone.LAUNDRY]
    # Menu client : produits disponibles en stock, plus les plats cuisines que la Cuisine a dits
    # « Disponible » (pas de stock compte). Un plat dont le prix attend le Manager reste cache.
    products = establishment.stock_products.filter(
        Q(quantity__gt=0) | Q(is_prepared_dish=True),
        zone__in=service_zones,
        is_available=True,
        price_pending=False,
    )

    if request.method == 'GET':
        orders = reservation.pos_orders.filter(placed_by_guest=True).select_related('assigned_housekeeper', 'assigned_housekeeper__user').prefetch_related('items', 'items__product').order_by('-created_at')[:20]
        # Total converti dans la devise du sejour, commande par commande (une ancienne commande
        # enregistree dans une autre devise ne doit pas etre additionnee telle quelle).
        guest_orders_total = Decimal('0')
        guest_orders_by_currency = reservation.pos_orders.filter(placed_by_guest=True).exclude(
            status__in=[PosOrder.Status.VOID, PosOrder.Status.REFUNDED],
        ).order_by().values('currency').annotate(total=Sum(POS_NET_AMOUNT))
        for row in guest_orders_by_currency:
            try:
                guest_orders_total += _convert_money(row['total'] or 0, row['currency'], reservation.currency, establishment)
            except CurrencyConversionError:
                guest_orders_total += Decimal(str(row['total'] or 0))
        folio = _folio_summary(reservation)
        stay = {
            'arrival_date': reservation.arrival_date.isoformat(),
            'departure_date': reservation.departure_date.isoformat(),
            'nights': folio['nights'],
            'room_rate': float(_reservation_rate(reservation)),
            'currency': reservation.currency,
            'paid_total': folio['paid_total'],
            'gross_total': folio['gross_total'],
            'balance': folio['balance'],
            'guest_orders_total': float(_money(guest_orders_total)),
        }
        return JsonResponse({
            'hotel': {'name': establishment.name, 'slug': establishment.slug},
            'room': {'number': reservation.room.number},
            'guest_name': reservation.guest.full_name,
            'currency': establishment.default_currency,
            'local_currency': establishment.local_currency,
            'exchange_rate': float(establishment.exchange_rate),
            'stay': stay,
            'products': [_stock_product_payload(product) for product in products],
            'orders': [_pos_order_payload(order) for order in orders],
        })

    data = _payload(request)
    items_data = data.get('items') or []
    note = (data.get('note') or '').strip()
    if not isinstance(items_data, list) or not items_data:
        return JsonResponse({'error': 'Votre panier est vide.'}, status=400)
    if len(items_data) > 40:
        return JsonResponse({'error': 'Trop de lignes dans la commande.'}, status=400)

    # La commande est facturee sur la note de la chambre : elle est enregistree dans la devise du
    # sejour, chaque prix etant converti depuis la devise du produit (ex : 3500 CDF -> 1,25 USD).
    order_currency = (reservation.currency or establishment.default_currency).upper()
    by_zone = {}
    for item_data in items_data:
        try:
            product = products.get(id=item_data.get('product_id'))
        except (StockProduct.DoesNotExist, ValueError, TypeError):
            return JsonResponse({'error': 'Un produit du panier n est plus disponible.'}, status=409)
        quantity = _money(item_data.get('quantity'))
        if quantity <= 0:
            return JsonResponse({'error': 'Quantité invalide.'}, status=400)
        if _tracks_stock(product) and product.quantity < quantity:
            return JsonResponse({'error': f'{product.name} : stock insuffisant.'}, status=409)
        try:
            _convert_money(product.unit_cost, product.currency, order_currency, establishment)
        except CurrencyConversionError:
            return JsonResponse({'error': f'{product.name} : devise du prix non prise en charge.'}, status=409)
        by_zone.setdefault(product.zone, []).append({
            'product': product,
            'quantity': quantity,
            'options': (item_data.get('options') or '').strip()[:180],
        })

    # Une seule Gouvernante est choisie pour toute la commande (meme si elle couvre
    # plusieurs zones/tickets), pas une par ticket : c'est elle qui ira chercher et
    # apportera l'ensemble en chambre une fois pret (voir _notify_new_guest_order).
    delivery_housekeeper = _pick_least_busy_housekeeper(establishment)

    created_order_ids = []
    with transaction.atomic():
        for zone, zone_items in by_zone.items():
            total = Decimal('0')
            order = PosOrder.objects.create(
                establishment=establishment,
                order_number=_pos_order_number(establishment),
                service=zone,
                customer_type=PosOrder.CustomerType.ROOM,
                payment_method=PosOrder.PaymentMethod.ROOM_CHARGE,
                # Pas encore "Recue" : elle ne le devient qu'une fois qu'un Serveur/Barman a
                # cliqué sa notification (voir notification_collection) - voir PosOrder.Status.SENT.
                status=PosOrder.Status.SENT,
                reservation=reservation,
                room=reservation.room,
                assigned_housekeeper=delivery_housekeeper,
                total_amount=0,
                currency=order_currency,
                note=note[:240],
                placed_by_guest=True,
            )
            description_parts = []
            for entry in zone_items:
                product = entry['product']
                unit_price = _money(_convert_money(product.unit_cost, product.currency, order_currency, establishment))
                line_total = _money(_convert_money(entry['quantity'] * product.unit_cost, product.currency, order_currency, establishment))
                total += line_total
                description_parts.append(f"{product.name} x{entry['quantity']}")
                PosOrderItem.objects.create(
                    order=order,
                    product=product,
                    product_name=product.name,
                    service=zone,
                    quantity=entry['quantity'],
                    unit_price=unit_price,
                    options=entry['options'],
                    line_total=line_total,
                )
                if _tracks_stock(product):
                    product.quantity -= entry['quantity']
                    if product.quantity <= 0:
                        product.is_available = False
                        product.save(update_fields=['quantity', 'is_available'])
                    else:
                        product.save(update_fields=['quantity'])
                    StockMovement.objects.create(
                        product=product,
                        movement_type=StockMovement.MovementType.OUT,
                        quantity=entry['quantity'],
                        note=f'Commande chambre {reservation.room.number} - {order.order_number}',
                    )
            order.total_amount = _money(total)
            order.save(update_fields=['total_amount'])
            description = ', '.join(description_parts)
            FolioCharge.objects.create(
                reservation=reservation,
                service=zone,
                description=f'{order.order_number} (chambre) - {description}'[:180],
                amount=order.total_amount,
                currency=order.currency,
            )
            _write_audit(
                establishment,
                None,
                AuditLog.Action.CREATE,
                'PosOrder',
                f'Commande client en chambre {reservation.room.number}: {order.order_number}',
                order.id,
                request=request,
            )
            created_order_ids.append(order.id)

    orders = PosOrder.objects.filter(id__in=created_order_ids).select_related('room', 'assigned_housekeeper', 'assigned_housekeeper__user').prefetch_related('items', 'items__product')
    _notify_new_guest_order(establishment, reservation, list(orders), delivery_housekeeper)
    return JsonResponse({'orders': [_pos_order_payload(order) for order in orders]}, status=201)


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def public_guest_request(request, slug, room_number, code):
    """Espace client en chambre : demandes de service hors commande (serviettes,
    nettoyage, intervention technique, appel reception). Routee automatiquement
    vers le bon role (Housekeeping / Maintenance / Reception) via
    GUEST_REQUEST_ROLES, sans jamais generer de charge facturable. Une demande
    de serviettes/nettoyage est en plus confiee a une Gouvernante precise
    (l'affectation en cours sur la chambre si elle existe, sinon la Gouvernante
    active la moins chargee du moment - voir _pick_least_busy_housekeeper) pour
    que chacune ne voie que ce qui lui appartient.
    """
    establishment = get_object_or_404(Establishment, slug=slug)
    access_code = (code or '').strip().upper()

    try:
        reservation = establishment.reservations.select_related('room', 'guest').get(
            room__number=room_number,
            guest_access_code=access_code,
            status=Reservation.ReservationStatus.CHECKED_IN,
        )
    except Reservation.DoesNotExist:
        return _guest_access_error(establishment, room_number, access_code)

    if request.method == 'GET':
        requests_qs = reservation.guest_requests.order_by('-created_at')[:20]
        return JsonResponse({'requests': [_guest_request_payload(item) for item in requests_qs]})

    data = _payload(request)
    request_type = data.get('request_type') or GuestRequest.RequestType.OTHER
    if request_type not in GuestRequest.RequestType.values:
        return JsonResponse({'error': 'Type de demande invalide.'}, status=400)
    message = (data.get('message') or '').strip()[:280]

    # Serviettes/nettoyage : confie a la Gouvernante en charge de la chambre (son
    # affectation en cours), et a defaut a la Gouvernante active la moins chargee
    # du moment (voir _pick_least_busy_housekeeper), pour que la demande
    # appartienne a une personne precise plutot qu'a tout le service.
    assigned_to = None
    if request_type in {GuestRequest.RequestType.TOWELS, GuestRequest.RequestType.CLEANING}:
        current_assignment = RoomAssignment.objects.filter(
            room=reservation.room,
            status__in=[RoomAssignment.Status.TODO, RoomAssignment.Status.IN_PROGRESS],
            assigned_to__isnull=False,
        ).order_by('-created_at').first()
        if current_assignment:
            assigned_to = current_assignment.assigned_to
        else:
            assigned_to = _pick_least_busy_housekeeper(establishment)

    guest_request = GuestRequest.objects.create(
        establishment=establishment,
        reservation=reservation,
        room=reservation.room,
        request_type=request_type,
        message=message,
        assigned_to=assigned_to,
    )

    if request_type in {GuestRequest.RequestType.TOWELS, GuestRequest.RequestType.CLEANING}:
        notification_type = Notification.NotificationType.HOUSEKEEPING
    elif request_type == GuestRequest.RequestType.MAINTENANCE:
        notification_type = Notification.NotificationType.MAINTENANCE
    else:
        notification_type = Notification.NotificationType.SYSTEM

    # Notification ciblee sur la personne assignee quand il y en a une (Gouvernante
    # precise) plutot qu'une diffusion a tout l'etablissement, pour la meme raison :
    # chacun ne doit voir que ce qui lui appartient.
    _notify(
        establishment,
        title=f'Demande client - Chambre {reservation.room.number}',
        message=f'{guest_request.get_request_type_display()}{f" : {message}" if message else ""}',
        notification_type=notification_type,
        priority=Notification.Priority.HIGH if request_type == GuestRequest.RequestType.MAINTENANCE else Notification.Priority.NORMAL,
        recipient=assigned_to.user if assigned_to else None,
    )
    _write_audit(
        establishment,
        None,
        AuditLog.Action.CREATE,
        'GuestRequest',
        f'Demande client chambre {reservation.room.number}: {guest_request.get_request_type_display()}',
        guest_request.id,
        request=request,
    )
    return JsonResponse({'request': _guest_request_payload(guest_request)}, status=201)


@csrf_exempt
@require_http_methods(['POST'])
def public_room_service_order_ack(request, slug, room_number, code, order_id):
    """Espace client en chambre : le client accuse reception d'une commande une fois
    que la Gouvernante la lui a apportee. Autorise uniquement sur une commande qui lui
    appartient (meme reservation) et seulement quand le Serveur/Barman l'a deja marquee
    'prete' - evite un accuse premature ou renvoye en double. Ferme le cycle demande par
    l'utilisateur : commande -> Serveur/Barman prepare -> Gouvernante livre -> client
    confirme reception.

    Facture aussi desormais la commande sur la note du client (bug signale par l'utilisateur :
    "bar, restaurant 0" dans Rapport par service, alors que de vraies commandes existaient). Avant ce
    correctif, une commande de room-service (placee par le client depuis sa chambre, toujours en
    payment_method=ROOM_CHARGE - voir `public_room_service`) n'etait JAMAIS ajoutee au folio du client :
    contrairement a une commande room-charge creee directement par le personnel au POS (qui cree sa
    ligne FolioCharge des sa creation, voir `pos_order_collection`), le parcours client (creation ici PUIS
    confirmation de reception plus tard, sans jamais repasser par `pos_order_collection`) ne creait cette
    ligne nulle part. Consequence concrete : le montant restait invisible du solde du client (`_folio_summary`,
    qui ne lit QUE les lignes FolioCharge, jamais les commandes POS directement) et donc n'empechait meme pas
    un check-out sans avoir paye sa consommation - en plus d'etre absent de tous les rapports de chiffre
    d'affaires (voir `_management_summary`/`_cash_summary`/`manager_period_finance`, qui comptent desormais
    aussi le statut GUEST_RECEIVED comme "realise", exactement comme ROOM_CHARGED).
    """
    establishment = get_object_or_404(Establishment, slug=slug)
    access_code = (code or '').strip().upper()

    try:
        reservation = establishment.reservations.select_related('room').get(
            room__number=room_number,
            guest_access_code=access_code,
            status=Reservation.ReservationStatus.CHECKED_IN,
        )
    except Reservation.DoesNotExist:
        return _guest_access_error(establishment, room_number, access_code)

    try:
        order = reservation.pos_orders.select_related('assigned_housekeeper', 'assigned_housekeeper__user').prefetch_related('items').get(
            id=order_id,
            placed_by_guest=True,
        )
    except (PosOrder.DoesNotExist, ValueError, TypeError):
        return JsonResponse({'error': 'Commande introuvable.'}, status=404)

    if order.status == PosOrder.Status.GUEST_RECEIVED:
        return JsonResponse({'order': _pos_order_payload(order)})
    if order.status != PosOrder.Status.READY:
        return JsonResponse({'error': "Cette commande n'est pas encore prête à être confirmée."}, status=409)

    with transaction.atomic():
        order.status = PosOrder.Status.GUEST_RECEIVED
        order.save(update_fields=['status'])
        # La commande est deja ajoutee a la note du client des sa creation (public_room_service).
        # On ne la facture ici que si cette ligne n'existe pas (anciennes commandes) : sinon le
        # client etait facture DEUX fois pour la meme commande.
        if not _order_folio_charges(order).exists():
            description = ', '.join(f'{item.product_name} x{item.quantity}' for item in order.items.all())
            FolioCharge.objects.create(
                reservation=reservation,
                service=order.service,
                description=f'{order.order_number} - {description}'[:180],
                amount=order.total_amount,
                currency=order.currency,
            )

    if order.assigned_housekeeper:
        _notify(
            establishment,
            title=f'Commande reçue - Chambre {reservation.room.number}',
            message=f'Le client confirmé avoir reçu la commande {order.order_number}.',
            notification_type=Notification.NotificationType.RESERVATION,
            priority=Notification.Priority.LOW,
            recipient=order.assigned_housekeeper.user,
        )
    _write_audit(
        establishment,
        None,
        AuditLog.Action.UPDATE,
        'PosOrder',
        f'Client confirme reception commande {order.order_number} (chambre {reservation.room.number})',
        order.id,
        request=request,
    )
    return JsonResponse({'order': _pos_order_payload(order)})



# ---------------------------------------------------------------------------
# Console de la plateforme (super-administrateur du SaaS)
# ---------------------------------------------------------------------------
# Acces reserve aux comptes Django `is_superuser` (crees avec `python manage.py createsuperuser`).
# L'identite circule dans l'en-tete `X-Platform-Token` : un jeton signe (django.core.signing, sans
# table ni migration) valable PLATFORM_TOKEN_MAX_AGE secondes. Il ne touche jamais la session ni le
# jeton `X-Staff-Token` du personnel des hotels : les deux espaces restent totalement separes.

PLATFORM_TOKEN_SALT = 'digit-hotels.platform'
PLATFORM_TOKEN_MAX_AGE = 12 * 60 * 60


def _platform_user(request):
    token = request.headers.get('X-Platform-Token') or ''
    if not token:
        return None
    try:
        data = signing.loads(token, salt=PLATFORM_TOKEN_SALT, max_age=PLATFORM_TOKEN_MAX_AGE)
    except signing.BadSignature:
        return None
    user = User.objects.filter(id=data.get('uid'), is_active=True, is_superuser=True).first()
    return user


def _platform_user_payload(user):
    return {
        'id': user.id,
        'name': user.get_full_name() or user.username,
        'username': user.username,
        'email': user.email,
    }


PLATFORM_ACTIVITY_WINDOW_DAYS = 7


# ---------------------------------------------------------------------------
# Facturation des abonnements au SaaS
# ---------------------------------------------------------------------------
# Echeance suivie : dernier jour de l'essai (statut Essai) ou dernier jour paye (statut Actif).
# Une fois l'echeance passee, l'hotel garde l'acces pendant BILLING_GRACE_DAYS jours (son Manager
# voit un avertissement), puis il est suspendu automatiquement. La verification se fait a la volee
# (connexion, chaque requete du personnel, site public, console) : aucune tache planifiee requise.
# Un hotel sans echeance (paid_until / trial_ends_at vides, ex. hotels inscrits avant la facturation)
# n'est jamais suspendu automatiquement.
BILLING_GRACE_DAYS = 7
BILLING_WARNING_DAYS = 7
DEFAULT_TRIAL_DAYS = 14
MAX_PAYMENT_MONTHS = 36

FRENCH_MONTHS = [
    'janvier', 'février', 'mars', 'avril', 'mai', 'juin',
    'juillet', 'août', 'septembre', 'octobre', 'novembre', 'décembre',
]


def _french_date(value):
    return f'{value.day} {FRENCH_MONTHS[value.month - 1]} {value.year}'


def _add_months(value, months):
    """Meme jour, `months` mois plus tard (31 janvier + 1 mois = dernier jour de fevrier)."""
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    next_month_first = date(year + month // 12, month % 12 + 1, 1)
    last_day = (next_month_first - timedelta(days=1)).day
    return date(year, month, min(value.day, last_day))


def _optional_date(value):
    """Date ISO (AAAA-MM-JJ) ou None pour une valeur vide. Leve ValueError si invalide."""
    if value in [None, '']:
        return None
    return date.fromisoformat(str(value)[:10])


def _billing_due_date(establishment):
    # Licence a vie : plus aucune echeance (une suspension manuelle reste possible).
    if establishment.lifetime_license:
        return None
    status = establishment.subscription_status
    if status == Establishment.SubscriptionStatus.TRIAL:
        return establishment.trial_ends_at
    if status == Establishment.SubscriptionStatus.ACTIVE:
        return establishment.paid_until
    return establishment.paid_until or establishment.trial_ends_at


def _billing_suspension_date(due):
    """Premier jour ou l'hotel est suspendu faute de paiement."""
    return due + timedelta(days=BILLING_GRACE_DAYS + 1)


def _enforce_billing(establishment, today=None):
    """Suspend l'hotel si son echeance est depassee de plus de BILLING_GRACE_DAYS jours."""
    if establishment.subscription_status == Establishment.SubscriptionStatus.SUSPENDED:
        return False
    due = _billing_due_date(establishment)
    today = today or timezone.localdate()
    if due is None or today < _billing_suspension_date(due):
        return False
    establishment.subscription_status = Establishment.SubscriptionStatus.SUSPENDED
    establishment.suspended_for_nonpayment = True
    establishment.save(update_fields=['subscription_status', 'suspended_for_nonpayment'])
    _write_audit(
        establishment,
        None,
        AuditLog.Action.UPDATE,
        'Establishment',
        f'Abonnement suspendu automatiquement : échéance du {_french_date(due)} dépassée',
        establishment.id,
        new_value={'subscription_status': 'suspended', 'due_date': due.isoformat()},
    )
    return True


def _billing_state(establishment, today):
    """(etat, echeance, jours restants). Etats : suspended, lifetime, no_due, overdue, due_soon, ok."""
    due = _billing_due_date(establishment)
    days_left = (due - today).days if due else None
    if establishment.subscription_status == Establishment.SubscriptionStatus.SUSPENDED:
        state = 'suspended'
    elif establishment.lifetime_license:
        state = 'lifetime'
    elif due is None:
        state = 'no_due'
    elif days_left < 0:
        state = 'overdue'
    elif days_left <= BILLING_WARNING_DAYS:
        state = 'due_soon'
    else:
        state = 'ok'
    return state, due, days_left


def _billing_notice(staff):
    """Avertissement d'echeance affiche au Manager dans son espace de gestion (sinon None)."""
    if staff.role != StaffMember.Role.MANAGER:
        return None
    establishment = staff.establishment
    state, due, days_left = _billing_state(establishment, timezone.localdate())
    is_trial = establishment.subscription_status == Establishment.SubscriptionStatus.TRIAL
    if state == 'due_soon':
        when = "aujourd'hui" if days_left == 0 else f'le {_french_date(due)}'
        if is_trial:
            message = (
                f"Votre période d'essai se termine {when}. Contactez l'équipe Digit.Hotels pour choisir votre "
                "formule et continuer à utiliser le logiciel."
            )
        else:
            message = (
                f'Votre abonnement Digit.Hotels arrive à échéance {when}. '
                'Pensez à effectuer le paiement pour éviter toute interruption.'
            )
        return {'level': 'warning', 'message': message, 'due_date': due.isoformat()}
    if state == 'overdue':
        what = "Votre période d'essai est terminée" if is_trial else 'Votre abonnement Digit.Hotels est arrivé à échéance'
        message = (
            f'{what} depuis le {_french_date(due)}. Sans paiement, l\'accès à votre espace sera suspendu le '
            f'{_french_date(_billing_suspension_date(due))}. Contactez l\'équipe Digit.Hotels.'
        )
        return {'level': 'danger', 'message': message, 'due_date': due.isoformat()}
    return None


def _plan_monthly_equivalent(plan):
    """Prix ramene a un mois (pour le revenu mensuel recurrent) : prix / duree pour un forfait,
    0 pour une licence a vie (paiement unique, pas de revenu recurrent)."""
    if plan.billing_type == SubscriptionPlan.BillingType.LIFETIME:
        return 0.0
    return float(_plan_monthly_value(plan).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def _plan_summary(plan):
    return {
        'id': plan.id,
        'name': plan.name,
        'billing_type': plan.billing_type,
        # price : prix d'un mois (par mois) ou prix total du forfait ; monthly_price : equivalent mensuel.
        'price': float(plan.monthly_price),
        'duration_months': plan.duration_months,
        'monthly_price': _plan_monthly_equivalent(plan),
        'currency': plan.currency,
    }


def _plan_payload(plan):
    return {
        **_plan_summary(plan),
        'description': plan.description,
        'is_active': plan.is_active,
        'hotels': plan.establishments.count(),
    }


PAYMENT_METHOD_LABELS = {
    SubscriptionPayment.Method.MOBILE_MONEY: 'Mobile Money',
    SubscriptionPayment.Method.CASH: 'Espèces',
    SubscriptionPayment.Method.BANK_TRANSFER: 'Virement bancaire',
    SubscriptionPayment.Method.CARD: 'Carte bancaire',
    SubscriptionPayment.Method.OTHER: 'Autre',
}


def _subscription_payment_payload(payment):
    establishment = payment.establishment
    return {
        'id': payment.id,
        'receipt_number': payment.receipt_number,
        'establishment': {
            'name': establishment.name,
            'slug': establishment.slug,
            'city': establishment.city,
            'address': establishment.address,
            'phone': establishment.phone,
            'email': establishment.email,
        },
        'plan': payment.plan.name if payment.plan else None,
        'amount': float(payment.amount),
        'currency': payment.currency,
        'method': payment.method,
        'method_label': PAYMENT_METHOD_LABELS.get(payment.method, payment.get_method_display()),
        'reference': payment.reference,
        'months': payment.months,
        'is_lifetime': payment.is_lifetime,
        'period_start': payment.period_start.isoformat(),
        'period_end': payment.period_end.isoformat() if payment.period_end else None,
        'paid_at': payment.paid_at.isoformat(),
        'note': payment.note,
        'recorded_by': (payment.recorded_by.get_full_name() or payment.recorded_by.username) if payment.recorded_by else None,
        'created_at': payment.created_at.isoformat(),
    }


def _platform_billing_payload(establishment, today):
    state, due, days_left = _billing_state(establishment, today)
    plan = establishment.plan
    last_payment = establishment.subscription_payments.order_by('-paid_at', '-id').first()
    return {
        'plan': _plan_summary(plan) if plan else None,
        'trial_ends_at': establishment.trial_ends_at.isoformat() if establishment.trial_ends_at else None,
        'paid_until': establishment.paid_until.isoformat() if establishment.paid_until else None,
        'due_date': due.isoformat() if due else None,
        'days_left': days_left,
        'state': state,
        'suspension_date': _billing_suspension_date(due).isoformat() if state == 'overdue' else None,
        'suspended_for_nonpayment': establishment.suspended_for_nonpayment,
        'lifetime': establishment.lifetime_license,
        # Debut de la periode que couvrira le PROCHAIN paiement (suite de ce qui est deja paye) :
        # affiche dans le formulaire « Enregistrer un paiement » de la console.
        'next_period_start': None if establishment.lifetime_license else _payment_period_start(establishment, today).isoformat(),
        'last_payment': {
            'paid_at': last_payment.paid_at.isoformat(),
            'amount': float(last_payment.amount),
            'currency': last_payment.currency,
            'receipt_number': last_payment.receipt_number,
        } if last_payment else None,
    }


def _platform_establishment_payload(establishment, today):
    """Fiche d'un hotel telle que la voit le super-administrateur du SaaS.

    Confidentialite : la plateforme ne recoit AUCUNE donnee d'exploitation de l'hotel (chiffre
    d'affaires, clients, reservations, occupation des chambres). Ces donnees appartiennent a
    l'hotel et ne sont visibles que par son personnel. La console ne recoit que ce qui sert a
    gerer le service : abonnement et facturation, contacts, taille du parc (nombre de chambres
    configurees), comptes du personnel, utilisation du logiciel et etat de la mise en route."""
    staff = list(establishment.staff_members.select_related('user'))
    managers = sorted(
        [member for member in staff if member.role == StaffMember.Role.MANAGER],
        key=lambda member: member.created_at,
    )
    manager = managers[0] if managers else None
    room_total = establishment.rooms.count()
    # Activite = actions du personnel de l'hotel uniquement (pas les modifications faites depuis la
    # console, ni les suspensions automatiques, qui ecrivent aussi dans le journal de l'hotel).
    staff_logs = establishment.audit_logs.filter(user__hotel_staff__establishment=establishment)
    last_activity = staff_logs.aggregate(last=Max('created_at'))['last']
    window_start = timezone.now() - timedelta(days=PLATFORM_ACTIVITY_WINDOW_DAYS)
    active_users = staff_logs.filter(created_at__gte=window_start).values('user').distinct().count()
    has_position = establishment.latitude is not None and establishment.longitude is not None
    setup = {
        'manager': manager is not None,
        'rooms': room_total > 0,
        # Au moins un compte en plus de celui du Manager.
        'team': len(staff) > 1,
        'public_site': establishment.is_public,
        'position': has_position,
    }
    return {
        'id': establishment.id,
        'name': establishment.name,
        'slug': establishment.slug,
        'city': establishment.city,
        'address': establishment.address,
        'latitude': float(establishment.latitude) if establishment.latitude is not None else None,
        'longitude': float(establishment.longitude) if establishment.longitude is not None else None,
        'phone': establishment.phone,
        'email': establishment.email,
        'is_public': establishment.is_public,
        'subscription_status': establishment.subscription_status,
        'subscription_label': establishment.get_subscription_status_display(),
        'currency': establishment.default_currency,
        'created_at': establishment.created_at.isoformat(),
        'created_by': {
            'id': establishment.created_by.id,
            'name': establishment.created_by.get_full_name() or establishment.created_by.username,
        } if establishment.created_by else None,
        'last_activity': last_activity.isoformat() if last_activity else None,
        'active_recently': bool(last_activity and last_activity >= window_start),
        'rooms': {'total': room_total},
        'staff': {
            'total': len(staff),
            'active': sum(1 for member in staff if member.is_active),
        },
        'active_users': active_users,
        'manager': {
            'name': manager.user.get_full_name() or manager.user.username,
            'email': manager.user.email,
        } if manager else None,
        'managers': [
            {
                'id': member.id,
                'name': member.user.get_full_name() or member.user.username,
                'email': member.user.email,
                'is_active': member.is_active,
                'last_login': member.user.last_login.isoformat() if member.user.last_login else None,
            }
            for member in managers
        ],
        'setup': setup,
        'setup_complete': all(setup[key] for key in ('manager', 'rooms', 'team')),
        'billing': _platform_billing_payload(establishment, today),
    }


@csrf_exempt
@require_http_methods(['POST'])
def platform_login(request):
    data = _payload(request)
    identifier = (data.get('identifier') or data.get('username') or '').strip()
    password = data.get('password') or ''
    if not identifier or not password:
        return JsonResponse({'error': "Saisissez l'identifiant et le mot de passe."}, status=400)
    user = authenticate(request, username=identifier, password=password)
    if user is None and '@' in identifier:
        candidate = User.objects.filter(email__iexact=identifier, is_superuser=True, is_active=True).first()
        if candidate and candidate.check_password(password):
            user = candidate
    if user is None:
        return JsonResponse({'error': LOGIN_ERROR_MESSAGE}, status=401)
    if not user.is_superuser or not user.is_active:
        return JsonResponse({'error': "Ce compte n'a pas accès à la console de la plateforme."}, status=403)
    token = signing.dumps({'uid': user.id}, salt=PLATFORM_TOKEN_SALT)
    return JsonResponse({'token': token, 'user': _platform_user_payload(user), 'expires_in': PLATFORM_TOKEN_MAX_AGE})


PLATFORM_SESSION_EXPIRED = 'Session expirée. Reconnectez-vous à la console.'


def _amounts_by_currency(rows):
    """Somme exacte (Decimal, jamais de flottants additionnes) par devise, arrondie au centime a la fin."""
    totals = {}
    for currency, amount in rows:
        totals[currency] = totals.get(currency, Decimal('0')) + Decimal(str(amount or 0))
    return {currency: float(total.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)) for currency, total in sorted(totals.items())}


def _plan_monthly_value(plan):
    """Equivalent mensuel exact (Decimal, non arrondi) d'une formule, pour le revenu recurrent."""
    if plan.billing_type == SubscriptionPlan.BillingType.LIFETIME:
        return Decimal('0')
    if plan.billing_type == SubscriptionPlan.BillingType.FIXED:
        return plan.monthly_price / max(plan.duration_months, 1)
    return plan.monthly_price


@require_http_methods(['GET'])
def platform_overview(request):
    user = _platform_user(request)
    if user is None:
        return JsonResponse({'error': PLATFORM_SESSION_EXPIRED}, status=401)
    today = timezone.localdate()
    hotels = list(Establishment.objects.select_related('created_by', 'plan').order_by('-created_at'))
    for hotel in hotels:
        _enforce_billing(hotel, today)
    establishments = [_platform_establishment_payload(item, today) for item in hotels]
    # Hotels a suivre : seuls les abonnements en cours comptent (un hotel suspendu n'utilise plus le service).
    running = [item for item in establishments if item['subscription_status'] != Establishment.SubscriptionStatus.SUSPENDED]
    month_start = today.replace(day=1)
    collected = SubscriptionPayment.objects.filter(paid_at__gte=month_start, paid_at__lte=today)
    totals = {
        'hotels': len(establishments),
        'active': sum(1 for item in establishments if item['subscription_status'] == Establishment.SubscriptionStatus.ACTIVE),
        'trial': sum(1 for item in establishments if item['subscription_status'] == Establishment.SubscriptionStatus.TRIAL),
        'suspended': sum(1 for item in establishments if item['subscription_status'] == Establishment.SubscriptionStatus.SUSPENDED),
        'public': sum(1 for item in establishments if item['is_public']),
        'located': sum(1 for item in establishments if item['latitude'] is not None and item['longitude'] is not None),
        'new_this_month': Establishment.objects.filter(created_at__date__gte=month_start).count(),
        'created_by_me': sum(1 for item in establishments if item['created_by'] and item['created_by']['id'] == user.id),
        'rooms': sum(item['rooms']['total'] for item in establishments),
        'staff': sum(item['staff']['active'] for item in establishments),
        'activity_window_days': PLATFORM_ACTIVITY_WINDOW_DAYS,
        'active_recently': sum(1 for item in running if item['active_recently']),
        'inactive': sum(1 for item in running if not item['active_recently']),
        'active_users': sum(item['active_users'] for item in establishments),
        'setup_incomplete': sum(1 for item in running if not item['setup_complete']),
    }
    billing = {
        # Revenu mensuel recurrent : prix mensuel des formules des hotels au statut Actif.
        # Somme des equivalents mensuels EXACTS (200 $ / 12 mois = 16,666...), arrondie une seule fois.
        'mrr': _amounts_by_currency(
            (hotel.plan.currency, _plan_monthly_value(hotel.plan))
            for hotel in hotels
            if hotel.subscription_status == Establishment.SubscriptionStatus.ACTIVE
            and hotel.plan
            and not hotel.lifetime_license
            and hotel.plan.billing_type != SubscriptionPlan.BillingType.LIFETIME
        ),
        'collected_this_month': _amounts_by_currency(collected.values_list('currency', 'amount')),
        'payments_this_month': collected.count(),
        'overdue': sum(1 for item in running if item['billing']['state'] == 'overdue'),
        'due_soon': sum(1 for item in running if item['billing']['state'] == 'due_soon'),
        'trials_ending': sum(
            1 for item in running
            if item['subscription_status'] == Establishment.SubscriptionStatus.TRIAL and item['billing']['state'] in ('due_soon', 'overdue')
        ),
        'without_plan': sum(1 for item in running if not item['billing']['plan']),
        'suspended_for_nonpayment': sum(1 for item in establishments if item['billing']['suspended_for_nonpayment']),
        'lifetime': sum(1 for item in establishments if item['billing']['lifetime']),
    }
    cities = (
        Establishment.objects.exclude(city='').values('city').annotate(total=Count('id')).order_by('-total', 'city')
    )
    return JsonResponse({
        'user': _platform_user_payload(user),
        'generated_at': timezone.now().isoformat(),
        'today': today.isoformat(),
        'totals': totals,
        'billing': billing,
        'billing_settings': {
            'grace_days': BILLING_GRACE_DAYS,
            'warning_days': BILLING_WARNING_DAYS,
            'default_trial_days': DEFAULT_TRIAL_DAYS,
        },
        'plans': [_plan_payload(plan) for plan in SubscriptionPlan.objects.all()],
        'receipt_settings': _platform_settings_payload(PlatformSettings.load()),
        'cities': [{'city': row['city'], 'total': row['total']} for row in cities],
        'establishments': establishments,
    })


def _platform_plan_from_data(data):
    """(plan, erreur) pour une valeur plan_id recue ; plan=None quand plan_id est vide."""
    plan_id = data.get('plan_id')
    if plan_id in [None, '']:
        return None, None
    plan = SubscriptionPlan.objects.filter(id=plan_id).first() if str(plan_id).isdigit() else None
    if plan is None:
        return None, JsonResponse({'error': 'Formule introuvable.'}, status=400)
    return plan, None


@csrf_exempt
@require_http_methods(['POST'])
def platform_establishment_collection(request):
    """Creation d'un hotel par un super-utilisateur depuis la console de la plateforme.

    Contrairement a l'inscription libre, le super-utilisateur n'est PAS connecte comme Manager
    de l'hotel cree (aucune session, aucun jeton X-Staff-Token) : il transmet ensuite au
    Manager l'adresse de son espace et ses identifiants."""
    user = _platform_user(request)
    if user is None:
        return JsonResponse({'error': PLATFORM_SESSION_EXPIRED}, status=401)
    data = _payload(request)

    extra_fields = {}
    status = data.get('subscription_status') or Establishment.SubscriptionStatus.ACTIVE
    if status not in Establishment.SubscriptionStatus.values:
        return JsonResponse({'error': "Statut d'abonnement inconnu."}, status=400)
    extra_fields['subscription_status'] = status
    plan, error = _platform_plan_from_data(data)
    if error:
        return error
    if plan:
        extra_fields['plan'] = plan
    if status == Establishment.SubscriptionStatus.TRIAL:
        try:
            trial_ends_at = _optional_date(data.get('trial_ends_at'))
            trial_days = int(data.get('trial_days') or DEFAULT_TRIAL_DAYS)
        except ValueError:
            return JsonResponse({'error': "Date de fin d'essai invalide."}, status=400)
        if trial_days < 1 or trial_days > 365:
            return JsonResponse({'error': "La durée d'essai doit être comprise entre 1 et 365 jours."}, status=400)
        extra_fields['trial_ends_at'] = trial_ends_at or timezone.localdate() + timedelta(days=trial_days - 1)
    address = (data.get('address') or '').strip()
    if address:
        extra_fields['address'] = address[:240]
    currency = (data.get('default_currency') or '').strip().upper()
    if currency:
        if not re.fullmatch(r'[A-Z]{3}', currency):
            return JsonResponse({'error': 'Devise invalide (code à 3 lettres, ex : USD).'}, status=400)
        extra_fields['default_currency'] = currency
    latitude = data.get('latitude')
    longitude = data.get('longitude')
    if latitude not in [None, ''] or longitude not in [None, '']:
        try:
            latitude = _coordinate(latitude) if latitude not in [None, ''] else None
            longitude = _coordinate(longitude) if longitude not in [None, ''] else None
        except ValueError:
            return JsonResponse({'error': 'Coordonnées invalides.'}, status=400)
        if (latitude is None) != (longitude is None):
            return JsonResponse({'error': 'Indiquez la latitude et la longitude ensemble.'}, status=400)
        if not (Decimal('-90') <= latitude <= Decimal('90') and Decimal('-180') <= longitude <= Decimal('180')):
            return JsonResponse({'error': 'Coordonnées hors limites.'}, status=400)
        extra_fields['latitude'] = latitude
        extra_fields['longitude'] = longitude

    establishment, staff, error = _create_establishment_with_manager(data, created_by=user, extra_fields=extra_fields)
    if error:
        return error
    _write_audit(
        establishment,
        user,
        AuditLog.Action.CREATE,
        'Establishment',
        f'Hôtel créé depuis la console de la plateforme par {user.get_full_name() or user.username}',
        establishment.id,
        new_value={'manager': staff.user.email, 'subscription_status': establishment.subscription_status},
        request=request,
    )
    establishment = Establishment.objects.select_related('created_by', 'plan').get(id=establishment.id)
    return JsonResponse(
        {
            'establishment': _platform_establishment_payload(establishment, timezone.localdate()),
            'manager': {'name': staff.user.get_full_name() or staff.user.username, 'email': staff.user.email},
        },
        status=201,
    )


@csrf_exempt
@require_http_methods(['PATCH'])
def platform_establishment_detail(request, slug):
    user = _platform_user(request)
    if user is None:
        return JsonResponse({'error': PLATFORM_SESSION_EXPIRED}, status=401)
    establishment = get_object_or_404(Establishment, slug=slug)
    data = _payload(request)
    changes = {}
    if 'subscription_status' in data:
        status = data.get('subscription_status')
        if status not in Establishment.SubscriptionStatus.values:
            return JsonResponse({'error': "Statut d'abonnement inconnu."}, status=400)
        changes['subscription_status'] = [establishment.subscription_status, status]
        establishment.subscription_status = status
        # Changement manuel : la suspension (ou la reactivation) est une decision de la console.
        establishment.suspended_for_nonpayment = False
    if 'plan_id' in data:
        plan, error = _platform_plan_from_data(data)
        if error:
            return error
        changes['plan'] = plan.name if plan else None
        establishment.plan = plan
    for field, label in [('trial_ends_at', "Date de fin d'essai invalide."), ('paid_until', "Date d'échéance invalide.")]:
        if field in data:
            try:
                value = _optional_date(data.get(field))
            except ValueError:
                return JsonResponse({'error': label}, status=400)
            setattr(establishment, field, value)
            changes[field] = value.isoformat() if value else None
    if 'lifetime_license' in data:
        changes['lifetime_license'] = [establishment.lifetime_license, bool(data.get('lifetime_license'))]
        establishment.lifetime_license = bool(data.get('lifetime_license'))
    if 'is_public' in data:
        changes['is_public'] = [establishment.is_public, bool(data.get('is_public'))]
        establishment.is_public = bool(data.get('is_public'))
    if 'city' in data:
        establishment.city = (data.get('city') or '').strip()[:120]
        changes['city'] = establishment.city
    if 'address' in data:
        establishment.address = (data.get('address') or '').strip()[:240]
        changes['address'] = establishment.address
    if 'latitude' in data or 'longitude' in data:
        latitude = data.get('latitude')
        longitude = data.get('longitude')
        try:
            latitude = _coordinate(latitude) if latitude not in [None, ''] else None
            longitude = _coordinate(longitude) if longitude not in [None, ''] else None
        except ValueError:
            return JsonResponse({'error': 'Coordonnées invalides.'}, status=400)
        if (latitude is None) != (longitude is None):
            return JsonResponse({'error': 'Indiquez la latitude et la longitude ensemble.'}, status=400)
        if latitude is not None and not (Decimal('-90') <= latitude <= Decimal('90') and Decimal('-180') <= longitude <= Decimal('180')):
            return JsonResponse({'error': 'Coordonnées hors limites.'}, status=400)
        establishment.latitude = latitude
        establishment.longitude = longitude
        changes['position'] = [str(latitude) if latitude is not None else None, str(longitude) if longitude is not None else None]
    if not changes:
        return JsonResponse({'error': 'Aucune modification reçue.'}, status=400)
    # Formule / licence a vie : l'hotel a paye une fois pour toutes, il ne peut jamais etre suspendu.
    if _is_lifetime_hotel(establishment):
        if 'subscription_status' in changes and establishment.subscription_status == Establishment.SubscriptionStatus.SUSPENDED:
            return JsonResponse({'error': "Formule à vie : cet hôtel ne peut pas être suspendu."}, status=400)
        if establishment.lifetime_license and establishment.subscription_status == Establishment.SubscriptionStatus.SUSPENDED:
            # Licence a vie accordee a un hotel deja suspendu : il est reactive d'office.
            changes['subscription_status'] = [establishment.subscription_status, Establishment.SubscriptionStatus.ACTIVE]
            establishment.subscription_status = Establishment.SubscriptionStatus.ACTIVE
            establishment.suspended_for_nonpayment = False
    # Un hotel actif ou en essai dont l'echeance est deja depassee du delai de grace serait
    # resuspendu aussitot : on demande d'abord un paiement ou une nouvelle date.
    due = _billing_due_date(establishment)
    if (
        establishment.subscription_status != Establishment.SubscriptionStatus.SUSPENDED
        and due is not None
        and timezone.localdate() >= _billing_suspension_date(due)
    ):
        return JsonResponse({
            'error': (
                f"L'échéance du {_french_date(due)} est dépassée : enregistrez un paiement ou changez la date "
                "d'échéance avant de réactiver cet hôtel."
            ),
        }, status=400)
    establishment.save()
    _write_audit(
        establishment,
        user,
        AuditLog.Action.UPDATE,
        'Establishment',
        'Modification par la console de la plateforme',
        establishment.id,
        new_value={key: value for key, value in changes.items()},
        request=request,
    )
    establishment = Establishment.objects.select_related('created_by', 'plan').get(id=establishment.id)
    return JsonResponse({'establishment': _platform_establishment_payload(establishment, timezone.localdate())})


# --- Formules d'abonnement ------------------------------------------------------------------

def _plan_fields_from_data(data, plan=None):
    """Valide et applique les champs d'une formule. Renvoie une JsonResponse d'erreur ou None."""
    plan = plan or SubscriptionPlan()
    if plan.pk is None or 'name' in data:
        name = (data.get('name') or '').strip()
        if not name:
            return JsonResponse({'error': 'Le nom de la formule est obligatoire.'}, status=400)
        plan.name = name[:80]
    if 'billing_type' in data or plan.pk is None:
        billing_type = data.get('billing_type') or SubscriptionPlan.BillingType.MONTHLY
        if billing_type not in SubscriptionPlan.BillingType.values:
            return JsonResponse({'error': 'Type de formule inconnu (par mois, forfait ou à vie).'}, status=400)
        plan.billing_type = billing_type
    if 'duration_months' in data or plan.pk is None:
        try:
            duration = 1 if data.get('duration_months') in [None, ''] else int(data.get('duration_months'))
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Durée du forfait invalide.'}, status=400)
        if duration < 1 or duration > MAX_PAYMENT_MONTHS:
            return JsonResponse({'error': f'La durée du forfait doit être comprise entre 1 et {MAX_PAYMENT_MONTHS} mois.'}, status=400)
        plan.duration_months = duration
    if plan.billing_type != SubscriptionPlan.BillingType.FIXED:
        plan.duration_months = 1
    price_key = 'price' if 'price' in data else 'monthly_price'
    if plan.pk is None or price_key in data:
        try:
            price = Decimal(str(data.get(price_key)))
        except (InvalidOperation, ValueError, TypeError):
            return JsonResponse({'error': 'Prix invalide.'}, status=400)
        if not price.is_finite() or price < 0:
            return JsonResponse({'error': 'Prix invalide.'}, status=400)
        plan.monthly_price = price.quantize(Decimal('0.01'))
    if 'currency' in data or plan.pk is None:
        currency = (data.get('currency') or 'USD').strip().upper()
        if not re.fullmatch(r'[A-Z]{3}', currency):
            return JsonResponse({'error': 'Devise invalide (code à 3 lettres, ex : USD).'}, status=400)
        plan.currency = currency
    if 'description' in data:
        plan.description = (data.get('description') or '').strip()[:240]
    if 'is_active' in data:
        plan.is_active = bool(data.get('is_active'))
    plan.save()
    return plan


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def platform_plan_collection(request):
    user = _platform_user(request)
    if user is None:
        return JsonResponse({'error': PLATFORM_SESSION_EXPIRED}, status=401)
    if request.method == 'GET':
        return JsonResponse({'plans': [_plan_payload(plan) for plan in SubscriptionPlan.objects.all()]})
    result = _plan_fields_from_data(_payload(request))
    if isinstance(result, JsonResponse):
        return result
    return JsonResponse({'plan': _plan_payload(result)}, status=201)


@csrf_exempt
@require_http_methods(['PATCH'])
def platform_plan_detail(request, plan_id):
    user = _platform_user(request)
    if user is None:
        return JsonResponse({'error': PLATFORM_SESSION_EXPIRED}, status=401)
    plan = get_object_or_404(SubscriptionPlan, id=plan_id)
    result = _plan_fields_from_data(_payload(request), plan)
    if isinstance(result, JsonResponse):
        return result
    return JsonResponse({'plan': _plan_payload(result)})


# --- Paiements d'abonnement -----------------------------------------------------------------

def _is_lifetime_hotel(establishment):
    """Licence a vie payee, ou formule a vie : jamais de suspension manuelle."""
    plan = establishment.plan
    return bool(establishment.lifetime_license or (plan and plan.billing_type == SubscriptionPlan.BillingType.LIFETIME))


PLATFORM_SETTINGS_FIELDS = {
    # champ : (longueur max, obligatoire)
    'company_name': (120, True),
    'tagline': (160, False),
    'address': (240, False),
    'phone': (60, False),
    'email': (120, False),
    'website': (160, False),
    'legal_ids': (200, False),
    'receipt_footer': (240, False),
}


def _platform_settings_payload(settings):
    payload = {field: getattr(settings, field) for field in PLATFORM_SETTINGS_FIELDS}
    payload['updated_at'] = settings.updated_at.isoformat() if settings.updated_at else None
    payload['updated_by'] = (settings.updated_by.get_full_name() or settings.updated_by.username) if settings.updated_by else None
    return payload


@csrf_exempt
@require_http_methods(['GET', 'PATCH'])
def platform_settings(request):
    """Parametres de la plateforme (menu Parametres de la console) : en-tete des recus d'abonnement,
    enregistre en base et repris sur chaque recu affiche ou imprime."""
    user = _platform_user(request)
    if user is None:
        return JsonResponse({'error': PLATFORM_SESSION_EXPIRED}, status=401)
    settings = PlatformSettings.load()
    if request.method == 'GET':
        return JsonResponse({'settings': _platform_settings_payload(settings)})
    data = _payload(request)
    changed = []
    for field, (max_length, required) in PLATFORM_SETTINGS_FIELDS.items():
        if field not in data:
            continue
        value = str(data.get(field) or '').strip()
        if required and not value:
            return JsonResponse({'error': "Le nom affiché sur les reçus est obligatoire."}, status=400)
        if len(value) > max_length:
            return JsonResponse({'error': f'Texte trop long ({max_length} caractères maximum).'}, status=400)
        if field == 'email' and value and not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', value):
            return JsonResponse({'error': 'Adresse e-mail invalide.'}, status=400)
        setattr(settings, field, value)
        changed.append(field)
    if not changed:
        return JsonResponse({'error': 'Aucune modification reçue.'}, status=400)
    settings.updated_by = user
    settings.save()
    return JsonResponse({'settings': _platform_settings_payload(settings)})


def _payment_period_start(establishment, today):
    """Debut de la periode payee : suite de la periode deja payee, fin de l'essai en cours, ou aujourd'hui."""
    status = establishment.subscription_status
    paid_until = establishment.paid_until
    if paid_until and paid_until >= today:
        return paid_until + timedelta(days=1)
    if status == Establishment.SubscriptionStatus.SUSPENDED:
        return today
    if paid_until:
        # Echeance depassee mais encore dans le delai de grace : la nouvelle periode suit l'ancienne.
        return paid_until + timedelta(days=1)
    if status == Establishment.SubscriptionStatus.TRIAL and establishment.trial_ends_at and establishment.trial_ends_at >= today:
        return establishment.trial_ends_at + timedelta(days=1)
    return today


@csrf_exempt
@require_http_methods(['GET', 'POST'])
def platform_establishment_payments(request, slug):
    user = _platform_user(request)
    if user is None:
        return JsonResponse({'error': PLATFORM_SESSION_EXPIRED}, status=401)
    establishment = get_object_or_404(Establishment.objects.select_related('plan'), slug=slug)
    if request.method == 'GET':
        payments = establishment.subscription_payments.select_related('establishment', 'plan', 'recorded_by')
        return JsonResponse({'payments': [_subscription_payment_payload(payment) for payment in payments]})

    data = _payload(request)
    today = timezone.localdate()
    if establishment.lifetime_license:
        lifetime_payment = establishment.subscription_payments.filter(is_lifetime=True).order_by('-paid_at', '-id').first()
        receipt = f' (reçu {lifetime_payment.receipt_number})' if lifetime_payment else ''
        return JsonResponse({
            'error': f"Licence à vie déjà enregistrée{receipt} : cet hôtel ne paie plus d'abonnement.",
        }, status=409)
    method = data.get('method') or ''
    if method not in SubscriptionPayment.Method.values:
        return JsonResponse({'error': 'Choisissez le moyen de paiement.'}, status=400)
    plan = establishment.plan
    # pricing = "plan" : le montant est calcule ICI d'apres la formule (jamais celui envoye par le
    # navigateur) ; "custom" : montant fixe saisi dans la console.
    pricing = data.get('pricing') or 'custom'
    if pricing not in ('plan', 'custom'):
        return JsonResponse({'error': 'Mode de calcul inconnu.'}, status=400)

    def parse_months():
        try:
            value = 1 if data.get('months') in [None, ''] else int(data.get('months'))
        except (TypeError, ValueError):
            return None
        return value if 1 <= value <= MAX_PAYMENT_MONTHS else None

    if pricing == 'plan':
        if plan is None:
            return JsonResponse({'error': "Cet hôtel n'a pas de formule : choisissez-en une ou utilisez un montant fixe."}, status=400)
        is_lifetime = plan.billing_type == SubscriptionPlan.BillingType.LIFETIME
        if is_lifetime:
            months = 0
            amount = plan.monthly_price
        elif plan.billing_type == SubscriptionPlan.BillingType.FIXED:
            months = plan.duration_months
            amount = plan.monthly_price
        else:
            months = parse_months()
            if months is None:
                return JsonResponse({'error': f'Le nombre de mois doit être compris entre 1 et {MAX_PAYMENT_MONTHS}.'}, status=400)
            amount = plan.monthly_price * months
        if amount <= 0:
            return JsonResponse({'error': 'Le prix de cette formule est de zéro : utilisez un montant fixe.'}, status=400)
    else:
        try:
            amount = Decimal(str(data.get('amount')).replace(',', '.'))
        except (InvalidOperation, ValueError, TypeError):
            return JsonResponse({'error': 'Montant invalide.'}, status=400)
        if not amount.is_finite() or amount <= 0:
            return JsonResponse({'error': 'Le montant doit être supérieur à zéro.'}, status=400)
        # Licence a vie demandee explicitement (durée « À vie »).
        is_lifetime = bool(data.get('lifetime'))
        if is_lifetime:
            months = 0
        else:
            months = parse_months()
            if months is None:
                return JsonResponse({'error': f'Le nombre de mois doit être compris entre 1 et {MAX_PAYMENT_MONTHS}.'}, status=400)
    try:
        paid_at = _optional_date(data.get('paid_at')) or today
        period_start = _optional_date(data.get('period_start')) or (paid_at if is_lifetime else _payment_period_start(establishment, today))
    except ValueError:
        return JsonResponse({'error': 'Date invalide.'}, status=400)
    if paid_at > today:
        return JsonResponse({'error': 'La date de paiement ne peut pas être dans le futur.'}, status=400)
    if pricing == 'plan':
        currency = plan.currency
    else:
        currency = (data.get('currency') or (plan.currency if plan else 'USD')).strip().upper()
    if not re.fullmatch(r'[A-Z]{3}', currency):
        return JsonResponse({'error': 'Devise invalide (code à 3 lettres, ex : USD).'}, status=400)
    period_end = None if is_lifetime else _add_months(period_start, months) - timedelta(days=1)

    previous_status = establishment.subscription_status
    with transaction.atomic():
        payment = SubscriptionPayment.objects.create(
            establishment=establishment,
            plan=plan,
            receipt_number=f'TMP-{secrets.token_hex(8)}',
            amount=amount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP),
            currency=currency,
            method=method,
            reference=(data.get('reference') or '').strip()[:120],
            months=months,
            is_lifetime=is_lifetime,
            period_start=period_start,
            period_end=period_end,
            paid_at=paid_at,
            note=(data.get('note') or '').strip()[:240],
            recorded_by=user,
        )
        payment.receipt_number = f'DH-{paid_at.year}-{payment.id:05d}'
        payment.save(update_fields=['receipt_number'])

        if is_lifetime:
            establishment.lifetime_license = True
            establishment.paid_until = None
        elif establishment.paid_until is None or period_end > establishment.paid_until:
            establishment.paid_until = period_end
        if previous_status == Establishment.SubscriptionStatus.TRIAL:
            establishment.subscription_status = Establishment.SubscriptionStatus.ACTIVE
        elif previous_status == Establishment.SubscriptionStatus.SUSPENDED and (
            # Une licence a vie ne peut jamais rester suspendue : elle reactive toujours l'hotel.
            is_lifetime or establishment.suspended_for_nonpayment or data.get('reactivate')
        ):
            establishment.subscription_status = Establishment.SubscriptionStatus.ACTIVE
            establishment.suspended_for_nonpayment = False
        establishment.save(update_fields=['paid_until', 'subscription_status', 'suspended_for_nonpayment', 'lifetime_license'])
        _write_audit(
            establishment,
            user,
            AuditLog.Action.PAYMENT,
            'SubscriptionPayment',
            f'Paiement d\'abonnement {payment.receipt_number} enregistré depuis la console',
            payment.id,
            old_value={'subscription_status': previous_status},
            new_value={
                'amount': str(payment.amount),
                'currency': payment.currency,
                'period_end': period_end.isoformat() if period_end else None,
                'lifetime': is_lifetime,
                'subscription_status': establishment.subscription_status,
            },
            request=request,
        )
    establishment = Establishment.objects.select_related('created_by', 'plan').get(id=establishment.id)
    payment = SubscriptionPayment.objects.select_related('establishment', 'plan', 'recorded_by').get(id=payment.id)
    return JsonResponse(
        {
            'payment': _subscription_payment_payload(payment),
            'establishment': _platform_establishment_payload(establishment, today),
        },
        status=201,
    )


MAX_REPORT_DAYS = 3700


def _report_buckets(start, end, group):
    """Decoupe [start, end] en tranches (jour, semaine du lundi au dimanche, mois civil)."""
    buckets = []
    cursor = start
    while cursor <= end:
        if group == 'day':
            bucket_end = cursor
        elif group == 'week':
            bucket_end = cursor + timedelta(days=6 - cursor.weekday())
        else:
            bucket_end = _add_months(cursor.replace(day=1), 1) - timedelta(days=1)
        bucket_end = min(bucket_end, end)
        buckets.append((cursor, bucket_end))
        cursor = bucket_end + timedelta(days=1)
    return buckets


@require_http_methods(['GET'])
def platform_payment_collection(request):
    """Paiements d'abonnement recus, tous hotels confondus.

    Sans parametre : les 100 derniers. Avec ?from=AAAA-MM-JJ&to=AAAA-MM-JJ (&group=day|week|month) :
    les paiements de la periode (date de paiement) et leur synthese exacte par devise, moyen de
    paiement, formule et tranche de temps."""
    user = _platform_user(request)
    if user is None:
        return JsonResponse({'error': PLATFORM_SESSION_EXPIRED}, status=401)
    payments = SubscriptionPayment.objects.select_related('establishment', 'plan', 'recorded_by')
    if 'from' not in request.GET and 'to' not in request.GET:
        return JsonResponse({'payments': [_subscription_payment_payload(payment) for payment in payments[:100]]})

    try:
        start = _optional_date(request.GET.get('from'))
        end = _optional_date(request.GET.get('to'))
    except ValueError:
        return JsonResponse({'error': 'Dates de période invalides.'}, status=400)
    if start is None or end is None:
        return JsonResponse({'error': 'Indiquez le début et la fin de la période.'}, status=400)
    if start > end:
        return JsonResponse({'error': 'La date de début doit précéder la date de fin.'}, status=400)
    days = (end - start).days + 1
    if days > MAX_REPORT_DAYS:
        return JsonResponse({'error': 'Période trop longue (10 ans maximum).'}, status=400)
    group = request.GET.get('group') or ('day' if days <= 31 else 'week' if days <= 120 else 'month')
    if group not in ('day', 'week', 'month'):
        return JsonResponse({'error': 'Regroupement inconnu.'}, status=400)
    if group == 'day' and days > 400:
        group = 'month'

    selected = list(payments.filter(paid_at__gte=start, paid_at__lte=end))

    def summarize(rows):
        return {'count': len(rows), 'amounts': _amounts_by_currency((row.currency, row.amount) for row in rows)}

    by_method = []
    for method in SubscriptionPayment.Method.values:
        rows = [payment for payment in selected if payment.method == method]
        if rows:
            by_method.append({'method': method, 'label': PAYMENT_METHOD_LABELS.get(method, method), **summarize(rows)})
    plan_names = sorted({payment.plan.name if payment.plan else '' for payment in selected})
    by_plan = [
        {'plan': name or None, **summarize([payment for payment in selected if (payment.plan.name if payment.plan else '') == name])}
        for name in plan_names
    ]
    series = [
        {
            'start': bucket_start.isoformat(),
            'end': bucket_end.isoformat(),
            **summarize([payment for payment in selected if bucket_start <= payment.paid_at <= bucket_end]),
        }
        for bucket_start, bucket_end in _report_buckets(start, end, group)
    ]
    return JsonResponse({
        'period': {'from': start.isoformat(), 'to': end.isoformat(), 'days': days, 'group': group},
        'summary': {
            **summarize(selected),
            'lifetime_count': sum(1 for payment in selected if payment.is_lifetime),
            'hotels': len({payment.establishment_id for payment in selected}),
            'by_method': by_method,
            'by_plan': by_plan,
            'series': series,
        },
        'payments': [_subscription_payment_payload(payment) for payment in selected[:500]],
    })


# --- Outils de support ----------------------------------------------------------------------

TEMPORARY_PASSWORD_ALPHABET = 'abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789'


def _temporary_password(length=10):
    return ''.join(secrets.choice(TEMPORARY_PASSWORD_ALPHABET) for _ in range(length))


@csrf_exempt
@require_http_methods(['POST'])
def platform_reset_manager_password(request, slug, staff_id):
    """Nouveau mot de passe provisoire pour un Manager de l'hotel. Ferme toutes ses sessions
    ouvertes. Le mot de passe n'est renvoye qu'une fois (jamais stocke en clair ni journalise)."""
    user = _platform_user(request)
    if user is None:
        return JsonResponse({'error': PLATFORM_SESSION_EXPIRED}, status=401)
    establishment = get_object_or_404(Establishment, slug=slug)
    staff = get_object_or_404(
        StaffMember.objects.select_related('user'),
        id=staff_id,
        establishment=establishment,
        role=StaffMember.Role.MANAGER,
    )
    data = _payload(request)
    password = (data.get('password') or '').strip() or _temporary_password()
    if len(password) < 8:
        return JsonResponse({'error': 'Le mot de passe doit contenir au moins 8 caractères.'}, status=400)
    staff.user.set_password(password)
    staff.user.save(update_fields=['password'])
    staff.must_change_password = True
    staff.save(update_fields=['must_change_password'])
    # Le changement de mot de passe invalide deja les sessions Django (cookie) ; on supprime en plus
    # les jetons d'onglet X-Staff-Token du Manager.
    closed_sessions, _ = StaffSessionToken.objects.filter(staff=staff).delete()
    _write_audit(
        establishment,
        user,
        AuditLog.Action.UPDATE,
        'StaffMember',
        f'Mot de passe de {staff.user.get_full_name() or staff.user.email} réinitialisé par le support Digit.Hotels',
        staff.id,
        request=request,
    )
    return JsonResponse({
        'manager': {
            'id': staff.id,
            'name': staff.user.get_full_name() or staff.user.username,
            'email': staff.user.email,
        },
        'password': password,
        'login_path': f'/{establishment.slug}/admin',
        'sessions_closed': closed_sessions,
    })


@require_http_methods(['GET'])
def platform_establishment_logins(request, slug):
    """Historique des connexions et deconnexions du personnel de l'hotel (aucune donnee metier)."""
    user = _platform_user(request)
    if user is None:
        return JsonResponse({'error': PLATFORM_SESSION_EXPIRED}, status=401)
    establishment = get_object_or_404(Establishment, slug=slug)
    logs = (
        establishment.audit_logs.filter(
            action__in=[AuditLog.Action.LOGIN, AuditLog.Action.LOGOUT],
            user__hotel_staff__establishment=establishment,
        )
        .select_related('user', 'user__hotel_staff')[:80]
    )
    entries = []
    for log in logs:
        staff = log.user.hotel_staff
        entries.append({
            'id': log.id,
            'at': log.created_at.isoformat(),
            'action': log.action,
            'action_label': 'Connexion' if log.action == AuditLog.Action.LOGIN else 'Déconnexion',
            'name': log.user.get_full_name() or log.user.username,
            'email': log.user.email,
            'role_label': staff.get_role_display(),
            'ip_address': log.ip_address,
        })
    return JsonResponse({'logins': entries})
