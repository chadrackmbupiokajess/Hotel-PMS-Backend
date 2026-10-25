"""Branche la diffusion temps reel (hotel/realtime.py) sur les enregistrements et suppressions des
modeles de l'hotel : chaque modele correspond a un « sujet » (topic) que le navigateur utilise pour
savoir quoi recharger. Les modeles absents de TOPICS ne declenchent rien (journal d'audit, jetons
de session, lectures de notifications, abonnements de la plateforme...).

Limite connue : QuerySet.update() et bulk_create() ne declenchent pas de signal Django ; le
rafraichissement de secours du navigateur (AJAX lent) couvre ces cas.
"""
from django.apps import apps
from django.db.models.signals import post_delete, post_save

from .realtime import broadcast_hotel_event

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


def connect_realtime_signals():
    for model in apps.get_app_config('hotel').get_models():
        if model.__name__ in TOPICS:
            post_save.connect(_on_change, sender=model, dispatch_uid=f'realtime-save-{model.__name__}')
            post_delete.connect(_on_change, sender=model, dispatch_uid=f'realtime-delete-{model.__name__}')
