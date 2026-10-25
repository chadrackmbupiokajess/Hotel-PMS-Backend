from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.http import HttpResponse

# Meme liste que l'origine autorisee des WebSocket (settings.FRONTEND_ORIGINS) : par defaut
# http://localhost:3000 et http://127.0.0.1:3000, comme avant.
DEFAULT_FRONTEND_ORIGINS = ('http://localhost:3000', 'http://127.0.0.1:3000')


class LocalCorsMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == 'OPTIONS':
            response = HttpResponse(status=204)
        else:
            response = self.get_response(request)

        origin = request.headers.get('Origin', '')
        if origin in set(getattr(settings, 'FRONTEND_ORIGINS', DEFAULT_FRONTEND_ORIGINS)):
            response['Access-Control-Allow-Origin'] = origin
            response['Access-Control-Allow-Methods'] = 'GET, POST, PATCH, DELETE, OPTIONS'
            # X-Staff-Token ajoute ici (voir StaffTokenAuthMiddleware plus bas) : sans cette entree, le
            # navigateur bloque silencieusement cet en-tete personnalise a la preflight CORS (OPTIONS)
            # des que frontend et backend ne sont pas sur la meme origine - aucun appel API du frontend
            # n'aurait alors pu envoyer ce jeton, et le bug qu'il corrige (voir plus bas) serait reste entier.
            response['Access-Control-Allow-Headers'] = 'Content-Type, X-Requested-With, X-Staff-Token, X-Platform-Token'
            response['Access-Control-Allow-Credentials'] = 'true'
        return response


class StaffTokenAuthMiddleware:
    """Authentifie la requete via l'en-tete `X-Staff-Token` quand il est present, EN PRIORITE absolue
    sur le cookie de session Django - qui, lui, est PARTAGE par tous les onglets d'un meme navigateur.

    Bug corrige (signale par l'utilisateur) : sans ce jeton, ouvrir par exemple un onglet Reception
    (connecte en Receptionniste) et un onglet Finance (connecte en Comptable) dans le meme navigateur
    faisait que se connecter sur l'un ecrasait silencieusement l'identite utilisee par l'AUTRE onglet
    des son prochain appel API (meme cookie de session pour les deux onglets) - provoquant des erreurs
    "Acces reserve a la Reception ou a la Direction" cote Reception, et un arret silencieux du
    rafraichissement AJAX cote Finance (ses propres requetes de fond echouaient alors en 403 sans
    jamais le signaler - `loadManagement()` cote frontend ignore silencieusement une reponse non-OK).

    Doit tourner APRES `django.contrib.auth.middleware.AuthenticationMiddleware` dans
    `settings.MIDDLEWARE`, pour pouvoir remplacer le `request.user` que celui-ci vient de deduire du
    cookie de session - remplacement necessaire ici (plutot que de se contenter d'adapter uniquement
    `_current_staff()` cote views.py) car de nombreuses vues utilisent directement `request.user`
    (ex. `created_by=request.user`, `_write_audit(..., request.user, ...)`) : les laisser lire le
    cookie partage aurait reintroduit exactement le meme bug de contamination entre onglets pour ces
    champs-la, meme apres avoir corrige `_current_staff()`.

    Quand le jeton est present mais invalide/expire (ex. apres une deconnexion sur cet onglet), la
    requete devient explicitement anonyme (`AnonymousUser`) - jamais de repli silencieux sur le cookie
    de session partage, pour ne jamais laisser un onglet emprunter par erreur l'identite d'un autre
    onglet connecte en parallele avec un autre compte."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = request.headers.get('X-Staff-Token')
        if token:
            from .models import StaffSessionToken
            session_token = StaffSessionToken.objects.select_related('staff__user').filter(token=token).first()
            request.user = session_token.staff.user if session_token else AnonymousUser()
        return self.get_response(request)
