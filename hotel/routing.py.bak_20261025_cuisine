from django.urls import path

from .consumers import HotelConsumer

websocket_urlpatterns = [
    path('ws/hotel/<slug:slug>/', HotelConsumer.as_asgi()),
]
