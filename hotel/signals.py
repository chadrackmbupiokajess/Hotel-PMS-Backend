"""Branche la diffusion temps reel (hotel/realtime.py) sur les enregistrements et suppressions des
modeles de l'hotel : chaque modele correspond a un « sujet » (topic) que le navigateur utilise pour
savoir quoi recharger. Les modeles absents de TOPICS ne declenchent rien (journal d'audit, jetons
de session, lectures de notifications, abonnements de la plateforme...).

Limite connue : QuerySet.update() et bulk_create() ne declenchent pas de signal Django ; le
rafraichissement de secours du navigateur (AJAX lent) couvre ces cas.
"""
from django.apps import apps
from django.db.models.signals import post_delete, post_save

from .realtime import broadcast_guest_event, broadcast_hotel_event, broadcast_hotel_guests_event, broadcast_public_event

TOPICS = {
    'Establishment': 'settings',
    'RoomCategory': 'rooms',
    'Room': 'rooms',
    'HousekeepingLog': 'rooms',
    'Guest': 'reservations',
    'Reservation': 'reservations',
    'GroupBooking': 'reservations',
    'WaitingListEntry': 'reservations',
    'FolioCharge': 'reservations',
    'ReservationDocument': 'reservations',
    'ReservationOccupant': 'reservations',
    'GuestMessage': 'reservations',
    'KeyCard': 'reservations',
    'ChannelSyncLog': 'reservations',
    'StaffMember': 'staff',
    'PosTable': 'pos',
    'PosOrder': 'pos',
    'PosOrderItem': 'pos',
    'PosCashSession': 'pos',
    'CashClosure': 'finance',
    'ReceptionHandover': 'reception',
    'ReceptionCashStation': 'reception',
    'MaintenanceTicket': 'maintenance',
    'GuestRequest': 'guest_requests',
    'Notification': 'notifications',
    'RoomAssignment': 'housekeeping',
    'HousekeepingChecklist': 'housekeeping',
    'HousekeepingChecklistTemplate': 'housekeeping',
    'HousekeepingPhoto': 'housekeeping',
    'HousekeepingFieldReport': 'housekeeping',
    'HousekeepingClosure': 'housekeeping',
    'HousekeepingOfflineSync': 'housekeeping',
    'StockProduct': 'stock',
    'StockMovement': 'stock',
    'Supplier': 'stock',
    'PurchaseOrder': 'stock',
    'PurchaseOrderLine': 'stock',
    'PurchaseRequest': 'stock',
    'ManagerApproval': 'approvals',
    'SiteImage': 'settings',
}

# Ce que voit le client depuis sa chambre (page « commande en chambre ») : sujet envoye aux
# onglets de CE sejour uniquement (groupe guest-<reservation>).
GUEST_TOPICS = {
    'Reservation': 'stay',
    'FolioCharge': 'stay',
    'PosOrder': 'orders',
    'PosOrderItem': 'orders',
    'GuestRequest': 'requests',
}

# Le menu (produits disponibles) est commun a tous les clients connectes de l'hotel.
GUEST_HOTEL_TOPICS = {
    'StockProduct': 'menu',
}

# Site public (visiteurs sans compte) : contenu et photos geres par le Manager ("site"), et tout ce
# qui change le nombre de chambres libres affiche ("rooms"). Groupe public-<hotel>.
PUBLIC_TOPICS = {
    'Establishment': 'site',
    'SiteImage': 'site',
    'RoomCategory': 'rooms',
    'Room': 'rooms',
    'Reservation': 'rooms',
}

# Modeles sans lien direct vers l'hotel : on remonte par leur parent.
PARENT_FIELDS = ('reservation', 'order', 'product', 'purchase_order')


def establishment_id_for(instance):
    if instance._meta.model_name == 'establishment':
        return instance.pk
    establishment_id = getattr(instance, 'establishment_id', None)
    if establishment_id:
        return establishment_id
    for field in PARENT_FIELDS:
        if getattr(instance, f'{field}_id', None):
            try:
                parent = getattr(instance, field)
            except Exception:  # noqa: BLE001 - parent deja supprime (suppression en cascade)
                return None
            return getattr(parent, 'establishment_id', None)
    return None


def reservation_id_for(instance):
    if instance._meta.model_name == 'reservation':
        return instance.pk
    reservation_id = getattr(instance, 'reservation_id', None)
    if reservation_id:
        return reservation_id
    if getattr(instance, 'order_id', None):
        try:
            return instance.order.reservation_id
        except Exception:  # noqa: BLE001 - commande deja supprimee (suppression en cascade)
            return None
    return None


def _on_change(sender, instance, **kwargs):
    if kwargs.get('raw'):  # chargement de fixtures (loaddata)
        return
    topic = TOPICS.get(sender.__name__)
    if not topic:
        return
    try:
        establishment_id = establishment_id_for(instance)
    except Exception:  # noqa: BLE001 - ne jamais casser un enregistrement pour le temps reel
        return
    broadcast_hotel_event(establishment_id, topic)

    guest_topic = GUEST_TOPICS.get(sender.__name__)
    if guest_topic:
        try:
            broadcast_guest_event(reservation_id_for(instance), guest_topic)
        except Exception:  # noqa: BLE001
            pass
    guest_hotel_topic = GUEST_HOTEL_TOPICS.get(sender.__name__)
    if guest_hotel_topic:
        broadcast_hotel_guests_event(establishment_id, guest_hotel_topic)
    public_topic = PUBLIC_TOPICS.get(sender.__name__)
    if public_topic:
        broadcast_public_event(establishment_id, public_topic)


def connect_realtime_signals():
    for model in apps.get_app_config('hotel').get_models():
        if model.__name__ in TOPICS:
            post_save.connect(_on_change, sender=model, dispatch_uid=f'realtime-save-{model.__name__}')
            post_delete.connect(_on_change, sender=model, dispatch_uid=f'realtime-delete-{model.__name__}')
