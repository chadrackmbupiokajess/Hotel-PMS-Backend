from django.urls import path

from .consumers import GuestRoomConsumer, HotelConsumer

websocket_urlpatterns = [
    path('ws/hotel/<slug:slug>/', HotelConsumer.as_asgi()),
    # Page client « commande en chambre » (numero de chambre + code d'acces, voir GuestRoomConsumer).
    path('ws/guest/<slug:slug>/', GuestRoomConsumer.as_asgi()),
]
