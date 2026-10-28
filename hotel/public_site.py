"""Contenu du site public de chaque hotel, gere par le Manager (Parametres > Site public).

Tout le contenu affiche sur la page publique (textes FR/EN, images, sections visibles et leur
ordre, couleurs, reseaux sociaux, fiches des categories de chambres...) vient d'ici :

* ``DEFAULT_SITE`` est le contenu par defaut. Il sert aussi de schema : le type de chaque valeur
  par defaut dit ce qui est accepte (texte bilingue, texte simple, image, booleen, nombre, liste).
* ``clean_site`` valide ce que le Manager envoie et ``diff_from_defaults`` n'en garde que les
  valeurs modifiees : c'est ce qui est stocke dans ``Establishment.public_site``. Un hotel qui n'a
  rien modifie profite donc automatiquement des ameliorations du contenu par defaut.
* ``merged_site`` reconstruit le contenu complet (defauts + modifications) et ``resolve_images``
  remplace les references d'images (``img:<id>`` = image envoyee par l'hotel, ou lien https) par
  l'adresse a afficher.

Ce module n'importe rien de Django : il se teste seul.
"""

import copy
import re

LANGS = ('fr', 'en')

SECTION_KEYS = ('about', 'rooms', 'restaurant', 'services', 'gallery', 'why_us', 'reviews', 'faq', 'location', 'cta')

# Icones disponibles pour les services et les arguments (dessinees cote interface).
ICONS = (
    'wifi', 'parking', 'restaurant', 'bar', 'laundry', 'ac', 'security', 'reception', 'pool', 'gym', 'spa',
    'shuttle', 'breakfast', 'meeting', 'tv', 'roomservice', 'calendar', 'inbox', 'shield', 'chat', 'star',
    'key', 'leaf', 'family', 'card', 'clock', 'map', 'bed',
)

HEADING_STYLES = ('serif', 'sans')

SOCIAL_KEYS = ('facebook', 'instagram', 'tiktok', 'x', 'youtube', 'linkedin')

# Textes longs (paragraphes) : limite plus large que les titres et libelles.
LONG_TEXT_KEYS = {'text', 'subtitle', 'description', 'answer', 'disclaimer', 'short'}
SHORT_LIMIT = 240
LONG_LIMIT = 1500
MAX_LIST_ITEMS = 24
MAX_GALLERY_ITEMS = 40
MAX_CATEGORY_PHOTOS = 12

IMAGE_KEYS = {'image', 'logo'}
IMAGE_LIST_KEYS = {'photos'}

_HEX_COLOR = re.compile(r'^#[0-9a-fA-F]{6}$')
_IMAGE_REF = re.compile(r'^img:(\d+)$')
_HTTP_URL = re.compile(r'^https?://[^\s<>"\']{3,600}$', re.IGNORECASE)
_TIME = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')

UNSPLASH = 'https://images.unsplash.com/'


def L(fr='', en=''):
    """Texte bilingue."""
    return {'fr': fr, 'en': en}


def is_localized(value):
    return isinstance(value, dict) and set(value.keys()) == set(LANGS)


def _photo(path, width=1600):
    return f'{UNSPLASH}{path}?auto=format&fit=crop&w={width}&q=80'


DEFAULT_IMAGES = {
    'hero': _photo('photo-1566073771259-6a8506099945', 2000),
    'lobby': _photo('photo-1551882547-ff40c63fe5fa'),
    'room': _photo('photo-1595526114035-0d45ed16cfbf'),
    'restaurant': _photo('photo-1555396273-367ea4eb4db5'),
    'suite': _photo('photo-1578683010236-d716f9a3f461'),
    'terrace': _photo('photo-1571896349842-33c89424de2d'),
    'lounge': _photo('photo-1560448204-e02f11c3d0e2', 1200),
    'reception': _photo('photo-1564501049412-61c2a3083791', 1200),
    'bathroom': _photo('photo-1584622650111-993a426fbf0a', 1200),
}

# Gabarit des elements de chaque liste (chemin -> element type). Une liste absente d'ici n'accepte
# que des elements de la meme forme que ses valeurs par defaut.
LIST_TEMPLATES = {
    'hero.highlights': {'label': L(), 'value': L()},
    'booking.trust': {'title': L(), 'text': L()},
    'restaurant.highlights': {'title': L(), 'text': L()},
    'services.items': {'icon': 'star', 'title': L(), 'text': L()},
    'gallery.items': {'image': '', 'caption': L()},
    'why_us.items': {'icon': 'star', 'title': L(), 'text': L()},
    'reviews.items': {'name': '', 'origin': '', 'rating': 5, 'text': L()},
    'faq.items': {'question': L(), 'answer': L()},
    'policies.items': {'title': L(), 'text': L()},
    'order': '',
    # Fiche publique d'une categorie de chambre.
    'amenities': L(),
    'photos': '',
}

LIST_LIMITS = {'gallery.items': MAX_GALLERY_ITEMS, 'photos': MAX_CATEGORY_PHOTOS, 'order': len(SECTION_KEYS)}

# Bornes des nombres.
INT_BOUNDS = {
    'rating': (1, 5),
    'max_adults': (1, 12),
    'max_children': (0, 12),
    'max_rooms': (1, 12),
    'max_guests': (0, 20),
    'position': (0, 999),
}


DEFAULT_SITE = {
    'theme': {
        'primary': '#0F2A22',
        'accent': '#B8913F',
        'heading_style': 'serif',
    },
    'logo': '',
    'languages': {'en': True},
    'seo': {
        'title': L(),
        'description': L(
            'Réservez directement auprès de l’hôtel : chambres confortables, restaurant sur place et réception disponible 24h/24.',
            'Book directly with the hotel: comfortable rooms, an on-site restaurant and a front desk open 24/7.',
        ),
        'image': '',
    },
    'announcement': {
        'enabled': False,
        'text': L('Offre du moment : réservez en direct pour le meilleur tarif.', 'Current offer: book direct for the best rate.'),
        'link': '#chambres',
    },
    'order': list(SECTION_KEYS),
    'hero': {
        'image': DEFAULT_IMAGES['hero'],
        'kicker': L(),
        'title': L(),
        'subtitle': L(
            'Des chambres confortables, un restaurant sur place et une réception à votre écoute jour et nuit. Réservez directement auprès de l’hôtel, sans intermédiaire.',
            'Comfortable rooms, an on-site restaurant and a front desk at your service day and night. Book directly with the hotel, with no middleman.',
        ),
        'cta_primary': L('Réserver une chambre', 'Book a room'),
        'cta_secondary': L('Voir les chambres', 'See the rooms'),
        'show_availability': True,
        'highlights': [
            {'label': L('Réception', 'Front desk'), 'value': L('24h/24', '24/7')},
            {'label': L('Réservation', 'Booking'), 'value': L('Directe, sans commission', 'Direct, no commission')},
        ],
    },
    'booking': {
        'enabled': True,
        'max_adults': 4,
        'max_children': 3,
        'max_rooms': 4,
        'trust': [
            {'title': L('Aucun prépaiement en ligne', 'No online prepayment'), 'text': L('Le paiement se règle avec la réception.', 'Payment is settled with the front desk.')},
            {'title': L('Réponse rapide', 'Fast reply'), 'text': L('La réception confirme votre chambre directement.', 'The front desk confirms your room directly.')},
            {'title': L('Disponibilités en direct', 'Live availability'), 'text': L('Les chambres libres sont mises à jour par l’hôtel.', 'Free rooms are updated by the hotel.')},
        ],
    },
    'about': {
        'enabled': True,
        'nav_label': L('L’hôtel', 'The hotel'),
        'kicker': L('Bienvenue', 'Welcome'),
        'title': L(),
        'text': L(
            'Des chambres pensées pour les séjours d’affaires comme de loisirs, un restaurant et un bar sur place, une blanchisserie et une réception disponible jour et nuit : tout est prévu pour que votre séjour se passe simplement.',
            'Rooms designed for business and leisure stays, an on-site restaurant and bar, laundry service and a front desk available day and night: everything is in place for an easy stay.',
        ),
        'image': DEFAULT_IMAGES['lobby'],
        'show_stats': True,
    },
    'rooms': {
        'enabled': True,
        'nav_label': L('Chambres', 'Rooms'),
        'kicker': L('Chambres & suites', 'Rooms & suites'),
        'title': L('Choisissez votre chambre', 'Choose your room'),
        'subtitle': L(
            'Choisissez une catégorie : la réception vous attribue la meilleure chambre disponible et confirme votre demande.',
            'Pick a category: the front desk assigns the best available room and confirms your request.',
        ),
        'disclaimer': L(
            'Votre demande est confirmée par la réception. Aucun paiement n’est pris en ligne.',
            'Your request is confirmed by the front desk. No payment is taken online.',
        ),
    },
    'restaurant': {
        'enabled': True,
        'nav_label': L('Restaurant', 'Restaurant'),
        'kicker': L('Restaurant & bar', 'Restaurant & bar'),
        'title': L('À table, sur place ou en chambre', 'Dine in, or in your room'),
        'text': L(
            'Une cuisine locale et internationale pour chaque moment du séjour, et un bar pour un verre en journée comme en soirée. Servi au restaurant ou directement en chambre.',
            'Local and international cuisine for every part of your stay, and a bar for a drink day or night. Served in the restaurant or straight to your room.',
        ),
        'image': DEFAULT_IMAGES['restaurant'],
        'hours': L(),
        'highlights': [
            {'title': L('Cuisine locale & internationale', 'Local & international cuisine'), 'text': L('Une carte pour tous les goûts.', 'A menu for every taste.')},
            {'title': L('Bar', 'Bar'), 'text': L('Boissons et cocktails, avant ou après le repas.', 'Drinks and cocktails, before or after your meal.')},
            {'title': L('Service en chambre', 'Room service'), 'text': L('Commandez depuis votre chambre, suivi jusqu’à la livraison.', 'Order from your room, tracked until delivery.')},
        ],
    },
    'services': {
        'enabled': True,
        'nav_label': L('Services', 'Services'),
        'kicker': L('Services', 'Services'),
        'title': L('Tout ce qu’il faut pendant votre séjour', 'Everything you need during your stay'),
        'subtitle': L(),
        'items': [
            {'icon': 'wifi', 'title': L('Wi-Fi', 'Wi-Fi'), 'text': L('Dans les chambres et les espaces communs.', 'In rooms and common areas.')},
            {'icon': 'restaurant', 'title': L('Restaurant', 'Restaurant'), 'text': L('Cuisine locale et internationale.', 'Local and international cuisine.')},
            {'icon': 'bar', 'title': L('Bar', 'Bar'), 'text': L('Ouvert en journée et en soirée.', 'Open day and evening.')},
            {'icon': 'laundry', 'title': L('Blanchisserie', 'Laundry'), 'text': L('Lavage et repassage, rendus en chambre.', 'Washing and ironing, returned to your room.')},
            {'icon': 'parking', 'title': L('Parking', 'Parking'), 'text': L('Stationnement sur place.', 'On-site parking.')},
            {'icon': 'ac', 'title': L('Climatisation', 'Air conditioning'), 'text': L('Dans toutes les chambres.', 'In every room.')},
            {'icon': 'security', 'title': L('Sécurité', 'Security'), 'text': L('Accès contrôlé jour et nuit.', 'Controlled access day and night.')},
            {'icon': 'reception', 'title': L('Réception 24h/24', '24/7 front desk'), 'text': L('Une équipe disponible à toute heure.', 'A team available at any hour.')},
        ],
    },
    'gallery': {
        'enabled': True,
        'nav_label': L('Galerie', 'Gallery'),
        'kicker': L('Galerie', 'Gallery'),
        'title': L('Découvrez l’hôtel en images', 'See the hotel'),
        'subtitle': L(),
        'items': [
            {'image': DEFAULT_IMAGES['lobby'], 'caption': L('Hall d’accueil', 'Lobby')},
            {'image': DEFAULT_IMAGES['room'], 'caption': L('Chambre', 'Room')},
            {'image': DEFAULT_IMAGES['restaurant'], 'caption': L('Restaurant', 'Restaurant')},
            {'image': DEFAULT_IMAGES['suite'], 'caption': L('Suite', 'Suite')},
            {'image': DEFAULT_IMAGES['terrace'], 'caption': L('Terrasse', 'Terrace')},
        ],
    },
    'why_us': {
        'enabled': True,
        'nav_label': L(),
        'kicker': L('Pourquoi réserver en direct', 'Why book direct'),
        'title': L('Un séjour suivi de près', 'A stay we look after'),
        'items': [
            {'icon': 'calendar', 'title': L('Disponibilité réelle', 'Real availability'), 'text': L('Votre demande porte sur les chambres réellement libres.', 'Your request is matched to rooms that are actually free.')},
            {'icon': 'inbox', 'title': L('Suivi par la réception', 'Handled by the front desk'), 'text': L('La réception reçoit votre demande immédiatement et vous recontacte.', 'The front desk receives your request at once and gets back to you.')},
            {'icon': 'shield', 'title': L('Sans intermédiaire', 'No middleman'), 'text': L('Vous réservez auprès de l’hôtel, sans commission.', 'You book with the hotel, with no commission.')},
            {'icon': 'chat', 'title': L('Contact direct', 'Direct contact'), 'text': L('Joignez l’hôtel avant ou après votre demande.', 'Reach the hotel before or after your request.')},
        ],
    },
    'reviews': {
        'enabled': False,
        'nav_label': L(),
        'kicker': L('Avis de nos clients', 'Guest reviews'),
        'title': L('Ils ont séjourné chez nous', 'They stayed with us'),
        'items': [],
    },
    'faq': {
        'enabled': True,
        'nav_label': L(),
        'kicker': L('Questions fréquentes', 'Questions'),
        'title': L('Avant de réserver', 'Before you book'),
        'subtitle': L(),
        'items': [
            {'question': L('Comment réserver ?', 'How do I book?'), 'answer': L('Choisissez une catégorie, vos dates et laissez vos coordonnées. La réception confirme ensuite la disponibilité.', 'Pick a category and your dates, and leave your contact details. The front desk then confirms availability.')},
            {'question': L('Ma chambre est-elle confirmée tout de suite ?', 'Is my room confirmed right away?'), 'answer': L('Votre demande arrive d’abord « en attente », puis l’hôtel la confirme.', 'Your request first arrives as “pending”, then the hotel confirms it.')},
            {'question': L('Dois-je payer en ligne ?', 'Do I pay online?'), 'answer': L('Non. Le paiement se règle avec la réception.', 'No. Payment is settled with the front desk.')},
            {'question': L('Les prix sont-ils par nuit ?', 'Are prices per night?'), 'answer': L('Oui, les tarifs affichés sont par nuit, dans la devise de l’hôtel.', 'Yes, rates are per night, in the hotel’s currency.')},
        ],
    },
    'location': {
        'enabled': True,
        'nav_label': L('Accès', 'Location'),
        'kicker': L('Accès & contact', 'Getting here'),
        'title': L('Nous trouver', 'Find us'),
        'text': L(),
    },
    'policies': {
        'check_in': '14:00',
        'check_out': '12:00',
        'items': [
            {'title': L('Paiement', 'Payment'), 'text': L('Le mode de paiement est convenu avec la réception.', 'The payment method is agreed with the front desk.')},
        ],
    },
    'contact': {
        'whatsapp': '',
        'reception_hours': L('Réception ouverte 24h/24', 'Front desk open 24/7'),
    },
    'cta': {
        'enabled': True,
        'nav_label': L(),
        'kicker': L('Réservation', 'Booking'),
        'title': L('Prêt à réserver votre séjour ?', 'Ready to book your stay?'),
        'text': L(
            'Indiquez vos dates et vos coordonnées en quelques minutes. La réception confirme votre chambre et les modalités de paiement.',
            'Enter your dates and contact details in a few minutes. The front desk confirms your room and payment terms.',
        ),
        'button': L('Réserver maintenant', 'Book now'),
        'image': DEFAULT_IMAGES['terrace'],
    },
    'footer': {
        'tagline': L(
            'Un accueil chaleureux, des chambres confortables et une réservation directe auprès de l’hôtel.',
            'A warm welcome, comfortable rooms and direct booking with the hotel.',
        ),
        'socials': {key: '' for key in SOCIAL_KEYS},
    },
}


def default_site():
    return copy.deepcopy(DEFAULT_SITE)


# ---------------------------------------------------------------------------
# Fiche publique d'une categorie de chambre
# ---------------------------------------------------------------------------

def default_category_profile(name):
    """Fiche par defaut d'une categorie, a partir de son nom (VIP, Luxe, Suite...).

    Aucune surface n'est inventee : elle reste vide tant que le Manager ne l'a pas renseignee.
    """
    lower = (name or '').lower()
    is_vip = 'vip' in lower
    is_luxury = any(word in lower for word in ('luxe', 'luxury', 'deluxe', 'executive'))
    is_premium = is_vip or is_luxury or any(word in lower for word in ('suite', 'premium'))
    if is_premium:
        description = L(
            'Une catégorie plus spacieuse pour un séjour confortable, avec un coin détente et le service en chambre.',
            'A more spacious category for a comfortable stay, with a lounge corner and room service.',
        )
        amenities = [L('Wi-Fi', 'Wi-Fi'), L('Climatisation', 'Air conditioning'), L('Salle de bain privée', 'Private bathroom'), L('Coin salon', 'Lounge corner'), L('Service en chambre', 'Room service'), L('Télévision', 'TV')]
        photos = [DEFAULT_IMAGES['suite'], DEFAULT_IMAGES['bathroom'], DEFAULT_IMAGES['lounge']]
    else:
        description = L(
            'Une chambre pratique et soignée, idéale pour un séjour court ou professionnel, avec tout le nécessaire pour bien se reposer.',
            'A practical, well-kept room, ideal for a short or business stay, with everything you need to rest well.',
        )
        amenities = [L('Wi-Fi', 'Wi-Fi'), L('Climatisation', 'Air conditioning'), L('Salle de bain privée', 'Private bathroom'), L('Bureau', 'Desk'), L('Télévision', 'TV')]
        photos = [DEFAULT_IMAGES['room'], DEFAULT_IMAGES['bathroom'], DEFAULT_IMAGES['reception']]
    if is_vip:
        capacity, bed, badge = L('2 adultes + 2 enfants', '2 adults + 2 children'), L('Lit king size', 'King-size bed'), L('VIP', 'VIP')
    elif is_premium:
        capacity, bed, badge = L('2 adultes + 1 enfant', '2 adults + 1 child'), L('Grand lit ou deux lits', 'Large bed or twin beds'), L('Luxe' if is_luxury else 'Premium', 'Luxury' if is_luxury else 'Premium')
    else:
        capacity, bed, badge = L('1 à 2 personnes', '1 to 2 guests'), L('Lit double ou deux lits', 'Double or twin beds'), L()
    return {
        'short': L(),
        'description': description,
        'badge': badge,
        'surface': '',
        'capacity': capacity,
        'bed': bed,
        'max_guests': 0,
        'amenities': amenities,
        'photos': photos,
        'hidden': False,
        'position': 0,
    }


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def _text(value, limit):
    if value is None:
        return ''
    text = str(value).replace('\r\n', '\n').strip()
    return text[:limit]


def clean_image_ref(value, image_ids):
    ref = _text(value, 620)
    if not ref:
        return ''
    match = _IMAGE_REF.match(ref)
    if match:
        return ref if int(match.group(1)) in image_ids else ''
    return ref if _HTTP_URL.match(ref) else ''


def _clean_url(value):
    url = _text(value, 600)
    if not url:
        return ''
    if not re.match(r'^https?://', url, re.IGNORECASE) and re.match(r'^[\w.-]+\.[a-z]{2,}(/.*)?$', url, re.IGNORECASE):
        url = 'https://' + url
    return url if _HTTP_URL.match(url) else ''


def _clean_leaf(key, value, default, image_ids):
    """Valeur simple (texte, image, couleur, booleen, nombre) selon la valeur par defaut."""
    if is_localized(default):
        limit = LONG_LIMIT if key in LONG_TEXT_KEYS else SHORT_LIMIT
        source = value if isinstance(value, dict) else {'fr': value, 'en': ''}
        return {lang: _text(source.get(lang), limit) for lang in LANGS}
    if isinstance(default, bool):
        return bool(value)
    if isinstance(default, int):
        try:
            number = int(value)
        except (TypeError, ValueError):
            return default
        low, high = INT_BOUNDS.get(key, (0, 100000))
        return max(low, min(high, number))
    # Textes simples.
    if key in IMAGE_KEYS or key in IMAGE_LIST_KEYS:
        return clean_image_ref(value, image_ids)
    if key in ('primary', 'accent'):
        color = _text(value, 7)
        return color.upper() if _HEX_COLOR.match(color) else default
    if key == 'heading_style':
        return value if value in HEADING_STYLES else default
    if key == 'icon':
        return value if value in ICONS else default
    if key in SOCIAL_KEYS:
        return _clean_url(value)
    if key == 'link':
        link = _text(value, 600)
        if link.startswith('#') and re.match(r'^#[\w-]{1,60}$', link):
            return link
        return _clean_url(link)
    if key in ('check_in', 'check_out'):
        time = _text(value, 5)
        return time if (not time or _TIME.match(time)) else default
    if key == 'whatsapp':
        return re.sub(r'[^\d+ ]', '', _text(value, 40)).strip()
    if key == 'surface':
        return _text(value, 40)
    if key in ('name', 'origin'):
        return _text(value, 80)
    return _text(value, SHORT_LIMIT)


def _clean_list(path, key, value, default, image_ids):
    template = LIST_TEMPLATES.get(path, LIST_TEMPLATES.get(key))
    if template is None:
        template = default[0] if default else ''
    limit = LIST_LIMITS.get(path, LIST_LIMITS.get(key, MAX_LIST_ITEMS))
    items = []
    for item in value[: limit * 2]:
        if isinstance(template, dict) and not is_localized(template):
            if not isinstance(item, dict):
                continue
            cleaned = {
                field: _clean_value(f'{path}[]', field, item.get(field, field_default), field_default, image_ids)
                for field, field_default in template.items()
            }
            if not _has_content(cleaned):
                continue
            if path == 'gallery.items' and not cleaned['image']:
                continue
            items.append(cleaned)
        else:
            cleaned = _clean_leaf(key, item, template, image_ids)
            if cleaned in ('', L()):
                continue
            items.append(cleaned)
        if len(items) >= limit:
            break
    return items


def _has_content(item):
    for field, value in item.items():
        if field in ('icon', 'rating'):
            continue
        if is_localized(value) and any(value.values()):
            return True
        if isinstance(value, str) and value:
            return True
    return False


def _clean_value(path, key, value, default, image_ids):
    if isinstance(default, dict) and not is_localized(default):
        source = value if isinstance(value, dict) else {}
        return {
            child: _clean_value(f'{path}.{child}' if path else child, child, source.get(child, child_default), child_default, image_ids)
            for child, child_default in default.items()
        }
    if isinstance(default, list):
        if not isinstance(value, list):
            return copy.deepcopy(default)
        return _clean_list(path, key, value, default, image_ids)
    return _clean_leaf(key, value, default, image_ids)


def _clean_order(order):
    result = [key for key in dict.fromkeys(order or []) if key in SECTION_KEYS]
    return result + [key for key in SECTION_KEYS if key not in result]


def clean_site(incoming, image_ids):
    """Contenu complet et valide a partir de ce que le Manager envoie (cles inconnues ignorees)."""
    source = incoming if isinstance(incoming, dict) else {}
    site = _clean_value('', '', source, DEFAULT_SITE, image_ids)
    site['order'] = _clean_order(source.get('order') if isinstance(source.get('order'), list) else DEFAULT_SITE['order'])
    return site


def clean_category_profile(incoming, default, image_ids):
    source = incoming if isinstance(incoming, dict) else {}
    return _clean_value('', '', source, default, image_ids)


# ---------------------------------------------------------------------------
# Stockage : uniquement ce qui differe des valeurs par defaut
# ---------------------------------------------------------------------------

def diff_from_defaults(value, default):
    if isinstance(value, dict) and isinstance(default, dict) and not is_localized(default):
        result = {}
        for key, child in value.items():
            if key not in default:
                continue
            changed = diff_from_defaults(child, default[key])
            if changed is not _SAME:
                result[key] = changed
        return result if result else _SAME
    return _SAME if value == default else value


class _Same:
    def __repr__(self):
        return '<same>'


_SAME = _Same()


def stored_diff(value, default):
    changed = diff_from_defaults(value, default)
    return {} if changed is _SAME else changed


def merge(default, stored):
    """Valeurs par defaut + modifications stockees (les listes stockees remplacent les defauts)."""
    if isinstance(default, dict) and not is_localized(default):
        result = copy.deepcopy(default)
        if isinstance(stored, dict):
            for key, value in stored.items():
                if key in default:
                    result[key] = merge(default[key], value)
        return result
    if stored is None:
        return copy.deepcopy(default)
    if is_localized(default):
        if isinstance(stored, dict):
            return {lang: str(stored.get(lang) or '') for lang in LANGS}
        return copy.deepcopy(default)
    if isinstance(default, list):
        return copy.deepcopy(stored) if isinstance(stored, list) else copy.deepcopy(default)
    if isinstance(default, bool):
        return bool(stored)
    if isinstance(default, int) and not isinstance(stored, int):
        return default
    if isinstance(default, str) and not isinstance(stored, str):
        return default
    return copy.deepcopy(stored)


def merged_site(stored):
    site = merge(DEFAULT_SITE, stored or {})
    site['order'] = _clean_order(site.get('order'))
    return site


def merged_category_profile(name, stored):
    return merge(default_category_profile(name), stored or {})


# ---------------------------------------------------------------------------
# Images : references -> adresses
# ---------------------------------------------------------------------------

def resolve_images(value, resolve, key=''):
    """Remplace chaque reference d'image par son adresse (``resolve(ref)`` -> url ou '')."""
    if isinstance(value, dict) and not is_localized(value):
        resolved = {child_key: resolve_images(child, resolve, child_key) for child_key, child in value.items()}
        return resolved
    if isinstance(value, list):
        if key in IMAGE_LIST_KEYS:
            return [url for url in (resolve(ref) for ref in value) if url]
        items = [resolve_images(item, resolve, key) for item in value]
        if key == 'items':
            # Galerie : une photo supprimee de la mediatheque disparait de la page.
            items = [item for item in items if not (isinstance(item, dict) and 'image' in item and 'caption' in item and not item['image'])]
        return items
    if key in IMAGE_KEYS and isinstance(value, str):
        return resolve(value)
    return value


def image_ids_in(value, key=''):
    """Identifiants des images envoyees par l'hotel utilisees dans un contenu (pour la mediatheque)."""
    found = set()
    if isinstance(value, dict) and not is_localized(value):
        for child_key, child in value.items():
            found |= image_ids_in(child, child_key)
    elif isinstance(value, list):
        for item in value:
            found |= image_ids_in(item, key)
    elif isinstance(value, str) and (key in IMAGE_KEYS or key in IMAGE_LIST_KEYS):
        match = _IMAGE_REF.match(value)
        if match:
            found.add(int(match.group(1)))
    return found
