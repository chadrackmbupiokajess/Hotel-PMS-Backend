"""Temps reel : diffusion d'evenements aux onglets ouverts d'un hotel via WebSocket (Django Channels).

Principe (la « sonnette ») : quand une donnee d'un hotel change (reservation, commande, chambre...),
le serveur envoie un tout petit message {"type": "event", "topics": ["pos"]} a tous les onglets
connectes de CET hotel uniquement. Le navigateur recharge alors ses donnees avec les memes appels
AJAX qu'avant : l'API ne change pas, aucune donnee n'est envoyee par le WebSocket.

La diffusion part apres la validation de la transaction (transaction.on_commit) pour que le
navigateur relise des donnees deja enregistrees, et une panne du canal (Redis arrete...) est
seulement journalisee : elle ne fait JAMAIS echouer la requete qui a modifie les donnees.
"""
import logging

from asgiref.sync import async_to_sync
from django.db import transaction

logger = logging.getLogger(__name__)


def hotel_group_name(establishment_id):
    return f'hotel-{establishment_id}'


def guest_group_name(reservation_id):
    """Onglets ouverts par le client d'UN sejour (page « commande en chambre »)."""
    return f'guest-{reservation_id}'


def hotel_guests_group_name(establishment_id):
    """Tous les clients connectes d'un hotel : seulement pour le menu (produits disponibles)."""
    return f'guests-{establishment_id}'


def public_group_name(establishment_id):
    """Visiteurs du site public de l'hotel (sans compte) : seulement « site » et « rooms »."""
    return f'public-{establishment_id}'


def _broadcast(group_name, topics, log_label):
    topics = sorted({topic for topic in topics if topic})
    if not topics:
        return

    def send():
        try:
            from channels.layers import get_channel_layer
        except ImportError:
            return  # Channels non installe : temps reel desactive, l'AJAX de secours continue.
        try:
            layer = get_channel_layer()
            if layer is None:
                return
            async_to_sync(layer.group_send)(group_name, {'type': 'hotel.event', 'topics': topics})
        except Exception:  # noqa: BLE001 - le temps reel ne doit jamais casser une requete
            logger.warning('Diffusion temps reel impossible (%s, %s)', log_label, topics, exc_info=True)

    transaction.on_commit(send)


def broadcast_hotel_event(establishment_id, *topics):
    if not establishment_id:
        return
    _broadcast(hotel_group_name(establishment_id), topics, f'hotel {establishment_id}')


def broadcast_guest_event(reservation_id, *topics):
    """Previent le client d'un sejour (ex : sa commande passe « Prete »). Comme pour le personnel,
    seul un sujet est envoye ("orders", "requests", "stay") : la page relit ses donnees par l'API
    habituelle, protegee par le numero de chambre et le code d'acces."""
    if not reservation_id:
        return
    _broadcast(guest_group_name(reservation_id), topics, f'sejour {reservation_id}')


def broadcast_hotel_guests_event(establishment_id, *topics):
    if not establishment_id:
        return
    _broadcast(hotel_guests_group_name(establishment_id), topics, f'clients hotel {establishment_id}')


def broadcast_public_event(establishment_id, *topics):
    """Previent les visiteurs du site public : contenu modifie par le Manager ("site") ou
    disponibilite des chambres changee ("rooms"). La page relit l'API publique habituelle."""
    if not establishment_id:
        return
    _broadcast(public_group_name(establishment_id), topics, f'site public {establishment_id}')
