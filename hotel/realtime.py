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


def broadcast_hotel_event(establishment_id, *topics):
    topics = sorted({topic for topic in topics if topic})
    if not establishment_id or not topics:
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
            async_to_sync(layer.group_send)(
                hotel_group_name(establishment_id),
                {'type': 'hotel.event', 'topics': topics},
            )
        except Exception:  # noqa: BLE001 - le temps reel ne doit jamais casser une requete
            logger.warning('Diffusion temps reel impossible (hotel %s, %s)', establishment_id, topics, exc_info=True)

    transaction.on_commit(send)
