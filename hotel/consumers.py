"""Point de connexion WebSocket de l'espace de gestion d'un hotel : ws(s)://<serveur>/ws/hotel/<slug>/

Securite :
- Le navigateur ne peut pas envoyer d'en-tete X-Staff-Token dans une connexion WebSocket. Le jeton
  d'onglet n'est PAS mis dans l'adresse (il finirait dans les journaux du serveur) : il est envoye
  dans le premier message {"type": "auth", "token": "..."}. Sans authentification valide dans les
  AUTH_TIMEOUT_SECONDS secondes, la connexion est fermee.
- Le jeton doit appartenir a un compte actif de CET hotel (slug de l'adresse), hotel non suspendu.
- L'origine de la page est verifiee dans hotel_pms/asgi.py (OriginValidator, FRONTEND_ORIGINS).

Aucune donnee metier ne transite ici : seulement des « sujets » (ex : "pos", "reservations") qui
indiquent au navigateur quoi recharger avec l'API habituelle.
"""
import asyncio
import json

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer

from .realtime import guest_group_name, hotel_group_name, hotel_guests_group_name, public_group_name

AUTH_TIMEOUT_SECONDS = 10
CLOSE_UNAUTHORIZED = 4401
CLOSE_AUTH_TIMEOUT = 4408
CLOSE_NOT_FOUND = 4404


class HotelConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self.slug = self.scope['url_route']['kwargs']['slug']
        self.group_name = None
        await self.accept()
        self.auth_timer = asyncio.ensure_future(self._close_if_not_authenticated())

    async def _close_if_not_authenticated(self):
        await asyncio.sleep(AUTH_TIMEOUT_SECONDS)
        if self.group_name is None:
            await self.close(code=CLOSE_AUTH_TIMEOUT)

    def _stop_auth_timer(self):
        timer = getattr(self, 'auth_timer', None)
        if timer is not None and not timer.done():
            timer.cancel()

    async def disconnect(self, code):
        self._stop_auth_timer()
        if self.group_name:
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive(self, text_data=None, bytes_data=None, **kwargs):
        # Seuls les messages texte (JSON) sont attendus ; un message binaire est ignore.
        if text_data is None:
            return
        await super().receive(text_data=text_data, **kwargs)

    @classmethod
    async def decode_json(cls, text_data):
        # Un message illisible (pas du JSON) est ignore au lieu de faire tomber la connexion.
        try:
            return json.loads(text_data)
        except ValueError:
            return None

    async def receive_json(self, content, **kwargs):
        kind = content.get('type') if isinstance(content, dict) else None
        if kind == 'auth':
            if self.group_name is not None:
                await self.send_json({'type': 'ready'})
                return
            establishment_id = await self._authenticate(str(content.get('token') or ''))
            self._stop_auth_timer()
            if establishment_id is None:
                await self.close(code=CLOSE_UNAUTHORIZED)
                return
            self.group_name = hotel_group_name(establishment_id)
            await self.channel_layer.group_add(self.group_name, self.channel_name)
            await self.send_json({'type': 'ready'})
        elif kind == 'ping':
            await self.send_json({'type': 'pong'})

    @database_sync_to_async
    def _authenticate(self, token):
        if not token or len(token) > 128:
            return None
        from .models import Establishment, StaffSessionToken

        session = StaffSessionToken.objects.select_related('staff__establishment').filter(token=token).first()
        if session is None or not session.staff.is_active:
            return None
        establishment = session.staff.establishment
        if establishment.slug != self.slug:
            return None
        if establishment.subscription_status == Establishment.SubscriptionStatus.SUSPENDED:
            return None
        return establishment.id

    async def hotel_event(self, event):
        # Appele par group_send({"type": "hotel.event", ...}) depuis hotel/realtime.py.
        await self.send_json({'type': 'event', 'topics': event.get('topics', [])})


class GuestRoomConsumer(AsyncJsonWebsocketConsumer):
    """Temps reel de la page client « commande en chambre » : ws(s)://<serveur>/ws/guest/<slug>/

    Le client n'a pas de compte : il s'authentifie comme sur la page (numero de chambre + code
    d'acces remis au check-in), dans le premier message {"type": "auth", "room": "102", "code": "..."}
    - jamais dans l'adresse. Seul un sejour EN COURS (check-in) de CET hotel est accepte. Le client
    ne recoit que les sujets de SON sejour ("orders", "requests", "stay") et le menu de l'hotel
    ("menu") : aucune donnee, la page relit ses informations avec l'API habituelle.
    Une seule tentative par connexion : un code faux ferme la connexion (4401).
    """

    async def connect(self):
        self.slug = self.scope['url_route']['kwargs']['slug']
        self.group_names = []
        await self.accept()
        self.auth_timer = asyncio.ensure_future(self._close_if_not_authenticated())

    async def _close_if_not_authenticated(self):
        await asyncio.sleep(AUTH_TIMEOUT_SECONDS)
        if not self.group_names:
            await self.close(code=CLOSE_AUTH_TIMEOUT)

    def _stop_auth_timer(self):
        timer = getattr(self, 'auth_timer', None)
        if timer is not None and not timer.done():
            timer.cancel()

    async def disconnect(self, code):
        self._stop_auth_timer()
        for group_name in self.group_names:
            await self.channel_layer.group_discard(group_name, self.channel_name)

    async def receive(self, text_data=None, bytes_data=None, **kwargs):
        if text_data is None:
            return
        await super().receive(text_data=text_data, **kwargs)

    @classmethod
    async def decode_json(cls, text_data):
        try:
            return json.loads(text_data)
        except ValueError:
            return None

    async def receive_json(self, content, **kwargs):
        kind = content.get('type') if isinstance(content, dict) else None
        if kind == 'auth':
            if self.group_names:
                await self.send_json({'type': 'ready'})
                return
            ids = await self._authenticate(str(content.get('room') or ''), str(content.get('code') or ''))
            self._stop_auth_timer()
            if ids is None:
                await self.close(code=CLOSE_UNAUTHORIZED)
                return
            establishment_id, reservation_id = ids
            self.group_names = [guest_group_name(reservation_id), hotel_guests_group_name(establishment_id)]
            for group_name in self.group_names:
                await self.channel_layer.group_add(group_name, self.channel_name)
            await self.send_json({'type': 'ready'})
        elif kind == 'ping':
            await self.send_json({'type': 'pong'})

    @database_sync_to_async
    def _authenticate(self, room_number, access_code):
        room_number = room_number.strip()
        access_code = access_code.strip().upper()
        if not room_number or not access_code or len(room_number) > 20 or len(access_code) > 12:
            return None
        from .models import Establishment, Reservation

        reservation = (
            Reservation.objects.select_related('establishment')
            .filter(
                establishment__slug=self.slug,
                room__number=room_number,
                guest_access_code=access_code,
                status=Reservation.ReservationStatus.CHECKED_IN,
            )
            .first()
        )
        if reservation is None:
            return None
        if reservation.establishment.subscription_status == Establishment.SubscriptionStatus.SUSPENDED:
            return None
        return reservation.establishment_id, reservation.id

    async def hotel_event(self, event):
        await self.send_json({'type': 'event', 'topics': event.get('topics', [])})


class PublicSiteConsumer(AsyncJsonWebsocketConsumer):
    """Temps reel du site public de l'hotel : ws(s)://<serveur>/ws/public/<slug>/

    Les visiteurs n'ont pas de compte : aucune authentification, mais seul le site d'un hotel
    PUBLIE et non suspendu est accepte (sinon fermeture 4404, le navigateur n'insiste pas).
    Comme partout, aucune donnee ne transite : seulement les sujets "site" (contenu, photos,
    couleurs modifies par le Manager) et "rooms" (chambres libres), apres quoi la page relit
    l'API publique /api/public/hotels/<slug>/ - celle que tout visiteur peut deja lire.
    Les messages du visiteur sont ignores, sauf le ping.
    """

    async def connect(self):
        self.slug = self.scope['url_route']['kwargs']['slug']
        self.group_name = None
        await self.accept()
        establishment_id = await self._public_establishment_id()
        if establishment_id is None:
            await self.close(code=CLOSE_NOT_FOUND)
            return
        self.group_name = public_group_name(establishment_id)
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.send_json({'type': 'ready'})

    async def disconnect(self, code):
        if self.group_name:
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def receive(self, text_data=None, bytes_data=None, **kwargs):
        if text_data is None or len(text_data) > 200:
            return
        await super().receive(text_data=text_data, **kwargs)

    @classmethod
    async def decode_json(cls, text_data):
        try:
            return json.loads(text_data)
        except ValueError:
            return None

    async def receive_json(self, content, **kwargs):
        if isinstance(content, dict) and content.get('type') == 'ping':
            await self.send_json({'type': 'pong'})

    @database_sync_to_async
    def _public_establishment_id(self):
        from .models import Establishment

        establishment = Establishment.objects.filter(slug=self.slug).only('id', 'is_public', 'subscription_status').first()
        if establishment is None or not establishment.is_public:
            return None
        if establishment.subscription_status == Establishment.SubscriptionStatus.SUSPENDED:
            return None
        return establishment.id

    async def hotel_event(self, event):
        await self.send_json({'type': 'event', 'topics': event.get('topics', [])})
