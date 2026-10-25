from django.apps import AppConfig


class HotelConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'hotel'

    def ready(self):
        # Temps reel : diffusion WebSocket a chaque changement de donnees d'un hotel.
        from .signals import connect_realtime_signals

        connect_realtime_signals()
