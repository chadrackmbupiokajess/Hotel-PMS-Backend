"""
ASGI config for hotel_pms project.

HTTP : l'application Django habituelle. WebSocket : temps reel de l'espace de gestion des hotels
(hotel/consumers.py), accepte uniquement depuis les adresses du frontend (FRONTEND_ORIGINS).

En developpement, « python manage.py runserver » utilise ce fichier automatiquement grace a
l'application « daphne » placee en tete de INSTALLED_APPS. En production : daphne hotel_pms.asgi:application
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'hotel_pms.settings')

# Doit etre cree AVANT d'importer le code qui utilise les modeles (consumers).
django_asgi_app = get_asgi_application()

from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402
from channels.security.websocket import OriginValidator  # noqa: E402
from django.conf import settings  # noqa: E402

from hotel.routing import websocket_urlpatterns  # noqa: E402

application = ProtocolTypeRouter({
    'http': django_asgi_app,
    'websocket': OriginValidator(URLRouter(websocket_urlpatterns), settings.FRONTEND_ORIGINS),
})
