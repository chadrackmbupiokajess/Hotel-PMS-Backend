from django.db import models
from django.contrib.auth.models import User


class Establishment(models.Model):
    class SubscriptionStatus(models.TextChoices):
        TRIAL = 'trial', 'Essai'
        ACTIVE = 'active', 'Actif'
        SUSPENDED = 'suspended', 'Suspendu'

    name = models.CharField(max_length=160)
    slug = models.SlugField(max_length=180, unique=True)
    city = models.CharField(max_length=120, blank=True)
    province = models.CharField(max_length=120, blank=True)
    address = models.CharField(max_length=240, blank=True)
    hotel_classification = models.CharField(max_length=80, blank=True)
    bed_capacity = models.PositiveIntegerField(null=True, blank=True)
    fiscal_identifier = models.CharField(max_length=80, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    email = models.EmailField(blank=True)
    is_public = models.BooleanField(default=False)
    default_currency = models.CharField(max_length=3, default='USD')
    local_currency = models.CharField(max_length=3, default='CDF')
    exchange_rate = models.DecimalField(max_digits=12, decimal_places=2, default=2800)
    tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=16)
    other_tax_rate = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    subscription_status = models.CharField(
        max_length=20,
        choices=SubscriptionStatus.choices,
        default=SubscriptionStatus.ACTIVE,
    )
    # Super-utilisateur de la plateforme qui a cree l'hotel depuis la console (/plateforme).
    # Vide pour un hotel inscrit librement depuis la page d'accueil.
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_establishments',
    )
    # Facturation de l'abonnement au SaaS (geree depuis la console de la plateforme).
    plan = models.ForeignKey(
        'SubscriptionPlan',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='establishments',
    )
    # Dernier jour de la periode d'essai (statut Essai).
    trial_ends_at = models.DateField(null=True, blank=True)
    # Dernier jour couvert par les paiements (statut Actif). Vide = aucune echeance suivie.
    paid_until = models.DateField(null=True, blank=True)
    # Licence a vie : l'hotel a paye une fois pour toutes, plus aucune echeance ni suspension automatique.
    lifetime_license = models.BooleanField(default=False)
    # Vrai quand la suspension a ete declenchee automatiquement faute de paiement : un paiement
    # enregistre ensuite reactive l'hotel. Une suspension manuelle, elle, reste en place.
    suspended_for_nonpayment = models.BooleanField(default=False)
    # En-tete et pied des documents imprimes par l'hotel (facture, recu, fiche client, ticket POS),
    # modifiables par le Manager dans Parametres. Cles : title, tagline, address, phone, email,
    # website, legal_ids, footer. Une cle vide reprend l'identite de l'hotel (nom, adresse...).
    receipt_header = models.JSONField(default=dict, blank=True)
    # Contenu du site public (textes FR/EN, images, sections visibles, couleurs...), gere par le
    # Manager dans Parametres > Site public. Seules les valeurs modifiees sont stockees : le reste
    # reprend le contenu par defaut defini cote serveur (hotel/public_site.py).
    public_site = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class RoomCategory(models.Model):
    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='room_categories',
    )
    name = models.CharField(max_length=80)
    nightly_rate = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3, default='USD')
    # Fiche publique de la categorie (description, surface, capacite, literie, equipements, photos,
    # ordre d'affichage, masquee ou non) editee par le Manager dans Parametres > Site public.
    public_profile = models.JSONField(default=dict, blank=True)

    class Meta:
        unique_together = ('establishment', 'name')
        ordering = ('nightly_rate', 'name')

    def __str__(self):
        return f'{self.establishment.name} - {self.name}'


class Room(models.Model):
    class RoomStatus(models.TextChoices):
        AVAILABLE = 'available', 'Libre'
        OCCUPIED = 'occupied', 'Occupée'
        CLEANING = 'cleaning', 'En nettoyage'
        OUT_OF_SERVICE = 'out_of_service', 'Hors service'

    class HousekeepingStatus(models.TextChoices):
        DIRTY = 'dirty', 'Sale'
        IN_PROGRESS = 'in_progress', 'En cours'
        CLEAN = 'clean', 'Propre'
        INSPECTED = 'inspected', 'Inspectée'

    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='rooms',
    )
    category = models.ForeignKey(
        RoomCategory,
        on_delete=models.PROTECT,
        related_name='rooms',
    )
    number = models.CharField(max_length=12)
    status = models.CharField(
        max_length=24,
        choices=RoomStatus.choices,
        default=RoomStatus.AVAILABLE,
    )
    housekeeping_status = models.CharField(
        max_length=24,
        choices=HousekeepingStatus.choices,
        default=HousekeepingStatus.INSPECTED,
    )

    class Meta:
        unique_together = ('establishment', 'number')
        ordering = ('number',)

    def __str__(self):
        return f'{self.establishment.name} - Chambre {self.number}'


class Guest(models.Model):
    class Sex(models.TextChoices):
        FEMALE = 'female', 'Femme'
        MALE = 'male', 'Homme'
        OTHER = 'other', 'Autre'
        UNSPECIFIED = 'unspecified', 'Non précisé'

    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='guests',
    )
    full_name = models.CharField(max_length=160)
    phone = models.CharField(max_length=40, blank=True)
    email = models.EmailField(blank=True)
    company = models.CharField(max_length=160, blank=True)
    sex = models.CharField(max_length=16, choices=Sex.choices, blank=True)
    birth_date = models.DateField(null=True, blank=True)
    birth_place = models.CharField(max_length=160, blank=True)
    nationality = models.CharField(max_length=80, blank=True)
    profession = models.CharField(max_length=120, blank=True)
    origin_address = models.CharField(max_length=240, blank=True)
    origin_country = models.CharField(max_length=80, blank=True)
    origin_city = models.CharField(max_length=120, blank=True)
    residence_address = models.CharField(max_length=240, blank=True)
    planned_destination = models.CharField(max_length=240, blank=True)
    identity_type = models.CharField(max_length=40, blank=True)
    identity_number = models.CharField(max_length=100, blank=True)
    passport_number = models.CharField(max_length=100, blank=True)
    identity_issuing_country = models.CharField(max_length=80, blank=True)
    identity_expiry_date = models.DateField(null=True, blank=True)
    emergency_contact_name = models.CharField(max_length=160, blank=True)
    emergency_contact_phone = models.CharField(max_length=40, blank=True)
    emergency_contact_relationship = models.CharField(max_length=80, blank=True)
    fiscal_identifier = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('full_name',)

    def __str__(self):
        return self.full_name


class StaffMember(models.Model):
    class Role(models.TextChoices):
        MANAGER = 'manager', 'Manager / Directeur'
        RECEPTIONIST = 'receptionist', 'Receptionniste'
        SERVER = 'server', 'Serveur / Barman'
        HOUSEKEEPING = 'housekeeping', 'Gouvernante'
        ACCOUNTANT = 'accountant', 'Comptable'
        KITCHEN = 'kitchen', 'Cuisine'
        MAINTENANCE = 'maintenance_staff', 'Maintenance'

    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='staff_members',
    )
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='hotel_staff')
    role = models.CharField(max_length=24, choices=Role.choices)
    is_active = models.BooleanField(default=True)
    must_change_password = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('user__first_name', 'user__last_name', 'user__email')

    def __str__(self):
        return f'{self.user.get_full_name() or self.user.username} - {self.get_role_display()}'


class StaffSessionToken(models.Model):
    """Jeton d'identite propre a UN SEUL onglet de navigateur, en complement du cookie de session
    Django (partage par TOUS les onglets d'un meme navigateur). Sans ce jeton, ouvrir par exemple un
    onglet Reception (connecte en Receptionniste) et un onglet Finance (connecte en Comptable) dans le
    meme navigateur faisait que se connecter sur l'un ecrasait silencieusement l'identite utilisee par
    l'autre des son prochain appel API (meme cookie de session pour les deux onglets) - provoquant des
    erreurs "Acces reserve" cote Reception et un arret silencieux du rafraichissement AJAX cote Finance.
    Le frontend garde ce jeton dans `sessionStorage` (propre a chaque onglet, jamais partage - contrairement
    a un cookie ou a `localStorage`) et l'envoie via l'en-tete `X-Staff-Token` sur chaque appel ; voir
    `_current_staff()` cote backend, qui l'utilise en PRIORITE absolue sur le cookie de session des qu'il
    est present (jamais de repli silencieux sur le cookie partage dans ce cas)."""

    token = models.CharField(max_length=64, unique=True, db_index=True)
    staff = models.ForeignKey(StaffMember, on_delete=models.CASCADE, related_name='session_tokens')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at',)

    def __str__(self):
        return f'Jeton onglet - {self.staff}'


class Reservation(models.Model):
    class ReservationStatus(models.TextChoices):
        PENDING = 'pending', 'En attente'
        CONFIRMED = 'confirmed', 'Confirmée'
        CHECKED_IN = 'checked_in', 'Check-in'
        CHECKED_OUT = 'checked_out', 'Check-out'
        NO_SHOW = 'no_show', 'No-show'
        CANCELED = 'canceled', 'Annulée'

    class ReservationSource(models.TextChoices):
        WALK_IN = 'walk_in', 'Walk-in'
        PHONE = 'phone', 'Téléphone'
        EMAIL = 'email', 'Email'
        WEBSITE = 'website', 'Site web'
        OTA = 'ota', 'Agence en ligne'

    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='reservations',
    )
    guest = models.ForeignKey(Guest, on_delete=models.PROTECT, related_name='reservations')
    room = models.ForeignKey(Room, on_delete=models.PROTECT, related_name='reservations')
    arrival_date = models.DateField()
    expected_arrival_time = models.TimeField(null=True, blank=True)
    departure_date = models.DateField()
    guest_count = models.PositiveSmallIntegerField(default=1)
    adult_count = models.PositiveSmallIntegerField(default=1)
    child_count = models.PositiveSmallIntegerField(default=0)
    stay_purpose = models.CharField(max_length=160, blank=True)
    notes = models.CharField(max_length=240, blank=True)
    vat_enabled = models.BooleanField(default=True)
    nightly_rate = models.DecimalField(max_digits=10, decimal_places=2)
    negotiated_rate = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    discount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    deposit = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default='USD')
    source = models.CharField(
        max_length=20,
        choices=ReservationSource.choices,
        default=ReservationSource.WALK_IN,
    )
    group_booking = models.ForeignKey('GroupBooking', on_delete=models.SET_NULL, null=True, blank=True, related_name='reservations')
    actual_departure_date = models.DateField(null=True, blank=True)
    police_registered_at = models.DateTimeField(null=True, blank=True)
    police_registered_by = models.CharField(max_length=160, blank=True)
    no_show_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(
        max_length=20,
        choices=ReservationStatus.choices,
        default=ReservationStatus.PENDING,
    )
    guest_access_code = models.CharField(max_length=12, blank=True, db_index=True)
    invoice_number = models.CharField(max_length=40, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('arrival_date', 'room__number')

    def __str__(self):
        return f'{self.guest.full_name} - {self.room.number}'


class GroupBooking(models.Model):
    establishment = models.ForeignKey(Establishment, on_delete=models.CASCADE, related_name='group_bookings')
    group_name = models.CharField(max_length=160)
    contact_name = models.CharField(max_length=160)
    contact_phone = models.CharField(max_length=40, blank=True)
    contact_email = models.EmailField(blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_group_bookings')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at', '-id')

    def __str__(self):
        return f'{self.establishment.name} - {self.group_name}'


class WaitingListEntry(models.Model):
    class Status(models.TextChoices):
        WAITING = 'waiting', 'En attente'
        CONTACTED = 'contacted', 'Contacte'
        CONVERTED = 'converted', 'Convertie'
        CANCELED = 'canceled', 'Annulee'

    establishment = models.ForeignKey(Establishment, on_delete=models.CASCADE, related_name='waiting_list_entries')
    guest_name = models.CharField(max_length=160)
    guest_phone = models.CharField(max_length=40, blank=True)
    guest_email = models.EmailField(blank=True)
    company = models.CharField(max_length=160, blank=True)
    room_category = models.CharField(max_length=80, blank=True)
    arrival_date = models.DateField()
    departure_date = models.DateField()
    rooms_count = models.PositiveIntegerField(default=1)
    notes = models.CharField(max_length=240, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.WAITING)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_waiting_list_entries')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('status', 'arrival_date', '-created_at')

    def __str__(self):
        return f'{self.establishment.name} - {self.guest_name} - {self.get_status_display()}'


class FolioCharge(models.Model):
    class Service(models.TextChoices):
        ACCOMMODATION = 'accommodation', 'Hebergement'
        RESTAURANT = 'restaurant', 'Restaurant'
        BAR = 'bar', 'Bar'
        LAUNDRY = 'laundry', 'Blanchisserie'
        DEPOSIT = 'deposit', 'Acompte'
        PAYMENT = 'payment', 'Paiement'
        REFUND = 'refund', 'Remboursement'

    reservation = models.ForeignKey(
        Reservation,
        on_delete=models.CASCADE,
        related_name='folio_charges',
    )
    service = models.CharField(max_length=24, choices=Service.choices)
    description = models.CharField(max_length=180)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3, default='USD')
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='folio_charges_created',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('created_at', 'id')

    def __str__(self):
        return f'{self.reservation} - {self.description}'


class ReservationDocument(models.Model):
    reservation = models.ForeignKey(Reservation, on_delete=models.CASCADE, related_name='documents')
    document_type = models.CharField(max_length=80)
    file_name = models.CharField(max_length=180)
    storage_reference = models.TextField(blank=True)
    notes = models.CharField(max_length=240, blank=True)
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at', '-id')

    def __str__(self):
        return f'{self.reservation} - {self.file_name}'


class ReservationOccupant(models.Model):
    reservation = models.ForeignKey(Reservation, on_delete=models.CASCADE, related_name='occupants')
    full_name = models.CharField(max_length=160)
    relationship = models.CharField(max_length=80, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    id_reference = models.CharField(max_length=80, blank=True)
    is_primary = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-is_primary', 'full_name')

    def __str__(self):
        return f'{self.reservation} - {self.full_name}'


class GuestMessage(models.Model):
    class MessageType(models.TextChoices):
        CONFIRMATION = 'confirmation', 'Confirmation'
        ARRIVAL_REMINDER = 'arrival_reminder', 'Rappel arrivee'
        DEPARTURE_REMINDER = 'departure_reminder', 'Rappel depart'
        CUSTOM = 'custom', 'Message libre'

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Brouillon'
        SENT = 'sent', 'Envoye'

    reservation = models.ForeignKey(Reservation, on_delete=models.CASCADE, related_name='guest_messages')
    message_type = models.CharField(max_length=32, choices=MessageType.choices)
    channel = models.CharField(max_length=32, default='internal')
    recipient = models.CharField(max_length=160, blank=True)
    subject = models.CharField(max_length=140)
    body = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SENT)
    sent_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    sent_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-sent_at', '-id')

    def __str__(self):
        return f'{self.reservation} - {self.get_message_type_display()}'


class KeyCard(models.Model):
    class CardStatus(models.TextChoices):
        ACTIVE = 'active', 'Active'
        DISABLED = 'disabled', 'Desactivee'
        EXPIRED = 'expired', 'Expiree'

    reservation = models.ForeignKey(
        Reservation,
        on_delete=models.CASCADE,
        related_name='key_cards',
    )
    card_uid = models.CharField(max_length=64)
    valid_from = models.DateTimeField()
    valid_until = models.DateTimeField()
    card_type = models.CharField(max_length=40, default='Mifare 1K')
    master_flag = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=CardStatus.choices, default=CardStatus.ACTIVE)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at',)
        unique_together = ('reservation', 'card_uid')

    def __str__(self):
        return f'{self.card_uid} - Chambre {self.reservation.room.number}'


class ChannelSyncLog(models.Model):
    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='channel_sync_logs',
    )
    provider = models.CharField(max_length=80, default='Local Channel Manager')
    status = models.CharField(max_length=40, default='success')
    available_rooms = models.PositiveIntegerField(default=0)
    external_reservations = models.PositiveIntegerField(default=0)
    published_rates = models.PositiveIntegerField(default=0)
    message = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at',)

    def __str__(self):
        return f'{self.establishment.name} - {self.provider} - {self.status}'


class StockProduct(models.Model):
    class Zone(models.TextChoices):
        RESTAURANT = 'restaurant', 'Restaurant'
        BAR = 'bar', 'Bar'
        LAUNDRY = 'laundry', 'Blanchisserie'
        HOUSEKEEPING = 'housekeeping', 'Housekeeping'
        MAINTENANCE = 'maintenance', 'Maintenance'
        # Ingredients de la cuisine (riz, huile, poulet cru...) : jamais affiches au client.
        KITCHEN = 'kitchen', 'Cuisine (ingredients)'

    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='stock_products',
    )
    name = models.CharField(max_length=120)
    zone = models.CharField(max_length=24, choices=Zone.choices)
    unit = models.CharField(max_length=24, default='piece')
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    min_threshold = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    unit_cost = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default='USD')
    is_available = models.BooleanField(default=True)
    variants = models.CharField(max_length=240, blank=True)
    supplements = models.CharField(max_length=240, blank=True)
    # Plat cuisine (zone Restaurant) : pas de stock compte, c'est la Cuisine qui le dit
    # « Disponible » ou « Termine » (is_available). Les quantites ne s'appliquent pas.
    is_prepared_dish = models.BooleanField(default=False)
    # Nouvelle recette proposee par la Cuisine : invisible au client et a la caisse tant que le
    # Manager n'a pas fixe le prix (la Cuisine ne touche jamais aux prix).
    price_pending = models.BooleanField(default=False)
    description = models.CharField(max_length=240, blank=True)
    proposed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='proposed_dishes')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('establishment', 'name', 'zone')
        ordering = ('zone', 'name')

    def __str__(self):
        return f'{self.establishment.name} - {self.name}'


class StockMovement(models.Model):
    class MovementType(models.TextChoices):
        IN = 'in', 'Entree'
        OUT = 'out', 'Sortie'
        ADJUSTMENT = 'adjustment', 'Ajustement'

    product = models.ForeignKey(
        StockProduct,
        on_delete=models.CASCADE,
        related_name='movements',
    )
    movement_type = models.CharField(max_length=20, choices=MovementType.choices)
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    note = models.CharField(max_length=180, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at',)

    def __str__(self):
        return f'{self.product.name} - {self.get_movement_type_display()} {self.quantity}'


class PosTable(models.Model):
    class Status(models.TextChoices):
        FREE = 'free', 'Libre'
        OCCUPIED = 'occupied', 'Occupee'
        RESERVED = 'reserved', 'Reservee'

    establishment = models.ForeignKey(Establishment, on_delete=models.CASCADE, related_name='pos_tables')
    name = models.CharField(max_length=80)
    area = models.CharField(max_length=80, blank=True)
    seats = models.PositiveIntegerField(default=2)
    assigned_server = models.ForeignKey(StaffMember, on_delete=models.SET_NULL, null=True, blank=True, related_name='assigned_pos_tables')
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.FREE)
    position_x = models.PositiveIntegerField(default=0)
    position_y = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('establishment', 'name')
        ordering = ('area', 'name')

    def __str__(self):
        return f'{self.establishment.name} - Table {self.name}'


class PosOrder(models.Model):
    class Service(models.TextChoices):
        RESTAURANT = 'restaurant', 'Restaurant'
        BAR = 'bar', 'Bar'
        LAUNDRY = 'laundry', 'Blanchisserie'

    class CustomerType(models.TextChoices):
        EXTERNAL = 'external', 'Client externe'
        ROOM = 'room', 'Chambre'

    class PaymentMethod(models.TextChoices):
        CASH = 'cash', 'Especes'
        CARD = 'card', 'Carte bancaire'
        MPESA = 'mpesa', 'M-Pesa'
        ORANGE_MONEY = 'orange_money', 'Orange Money'
        AIRTEL_MONEY = 'airtel_money', 'Airtel Money'
        ROOM_CHARGE = 'room_charge', 'Room Charge'

    class Status(models.TextChoices):
        OPEN = 'open', 'Ouverte'
        HELD = 'held', 'En attente'
        # Etat initial d'une commande passee par un client depuis sa chambre (voir
        # public_room_service) : elle n'est pas encore "Recue" tant qu'aucun
        # Serveur/Barman ne l'a vue - le passage a RECEIVED se fait uniquement quand
        # l'un d'eux clique "Marquer comme lu" sur la notification correspondante
        # (voir notification_collection et Notification.related_order_ids), pas a la
        # creation. Les commandes creees par le personnel (POS salle) demarrent
        # directement a OPEN/HELD comme avant, sans jamais passer par SENT.
        SENT = 'sent', 'Envoyee'
        RECEIVED = 'received', 'Recue'
        PREPARING = 'preparing', 'En preparation'
        READY = 'ready', 'Prete'
        SERVED = 'served', 'Servie'
        GUEST_RECEIVED = 'guest_received', 'Recue par le client'
        PAID = 'paid', 'Paye'
        ROOM_CHARGED = 'room_charged', 'Transfere sur chambre'
        REFUNDED = 'refunded', 'Remboursee'
        VOID = 'void', 'Annule'

    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='pos_orders',
    )
    order_number = models.CharField(max_length=40)
    service = models.CharField(max_length=24, choices=Service.choices)
    customer_type = models.CharField(max_length=20, choices=CustomerType.choices)
    payment_method = models.CharField(max_length=24, choices=PaymentMethod.choices)
    status = models.CharField(max_length=24, choices=Status.choices)
    table = models.ForeignKey(PosTable, on_delete=models.SET_NULL, null=True, blank=True, related_name='orders')
    assigned_server = models.ForeignKey(StaffMember, on_delete=models.SET_NULL, null=True, blank=True, related_name='pos_orders_served')
    assigned_housekeeper = models.ForeignKey(StaffMember, on_delete=models.SET_NULL, null=True, blank=True, related_name='pos_orders_to_deliver')
    split_payments = models.JSONField(default=list, blank=True)
    discount_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    tip_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    refunded_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    duplicate_prints = models.PositiveIntegerField(default=0)
    kitchen_printed_at = models.DateTimeField(null=True, blank=True)
    # Heure a laquelle la Cuisine a marque la commande « Prete » (temps de preparation du rapport).
    kitchen_ready_at = models.DateTimeField(null=True, blank=True)
    manager_approval = models.ForeignKey('ManagerApproval', on_delete=models.SET_NULL, null=True, blank=True, related_name='pos_orders')
    reservation = models.ForeignKey(Reservation, on_delete=models.SET_NULL, null=True, blank=True, related_name='pos_orders')
    room = models.ForeignKey(Room, on_delete=models.SET_NULL, null=True, blank=True, related_name='pos_orders')
    total_amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3, default='USD')
    note = models.CharField(max_length=240, blank=True)
    placed_by_guest = models.BooleanField(default=False)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at', '-id')
        unique_together = ('establishment', 'order_number')

    def __str__(self):
        return f'{self.establishment.name} - {self.order_number}'


class PosOrderItem(models.Model):
    order = models.ForeignKey(PosOrder, on_delete=models.CASCADE, related_name='items')
    product = models.ForeignKey(StockProduct, on_delete=models.SET_NULL, null=True, blank=True, related_name='pos_items')
    product_name = models.CharField(max_length=140)
    service = models.CharField(max_length=24, choices=PosOrder.Service.choices)
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    preparation_note = models.CharField(max_length=180, blank=True)
    options = models.CharField(max_length=180, blank=True)
    supplement_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    line_total = models.DecimalField(max_digits=10, decimal_places=2)

    class Meta:
        ordering = ('id',)

    def __str__(self):
        return f'{self.order.order_number} - {self.product_name}'


class PosCashSession(models.Model):
    class Status(models.TextChoices):
        OPEN = 'open', 'Ouverte'
        CLOSED = 'closed', 'Fermee'

    establishment = models.ForeignKey(Establishment, on_delete=models.CASCADE, related_name='pos_cash_sessions')
    service = models.CharField(max_length=24, choices=PosOrder.Service.choices)
    station_name = models.CharField(max_length=120)
    server = models.ForeignKey(StaffMember, on_delete=models.SET_NULL, null=True, blank=True, related_name='pos_cash_sessions')
    opening_float = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    closing_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default='USD')
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)
    opened_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='opened_pos_cash_sessions')
    opened_at = models.DateTimeField(auto_now_add=True)
    closed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='closed_pos_cash_sessions')
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('status', '-opened_at', 'station_name')

    def __str__(self):
        return f'{self.establishment.name} - {self.station_name} - {self.get_status_display()}'


class CashClosure(models.Model):
    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='cash_closures',
    )
    period_label = models.CharField(max_length=80)
    theoretical_amount = models.DecimalField(max_digits=12, decimal_places=2)
    actual_amount = models.DecimalField(max_digits=12, decimal_places=2)
    difference_amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default='USD')
    journal = models.TextField(blank=True)
    validated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at', '-id')

    def __str__(self):
        return f'{self.establishment.name} - {self.period_label}'


class HotelExpense(models.Model):
    class PaymentMethod(models.TextChoices):
        CASH = 'cash', 'Especes'
        CARD = 'card', 'Carte'
        MOBILE_MONEY = 'mobile_money', 'Mobile Money'
        BANK_TRANSFER = 'bank_transfer', 'Virement bancaire'
        OTHER = 'other', 'Autre'

    establishment = models.ForeignKey(Establishment, on_delete=models.CASCADE, related_name='expenses')
    expense_date = models.DateField()
    description = models.CharField(max_length=180)
    category = models.CharField(max_length=80)
    beneficiary = models.CharField(max_length=160, blank=True)
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=1)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default='USD')
    payment_method = models.CharField(max_length=24, choices=PaymentMethod.choices, default=PaymentMethod.CASH)
    receipt_reference = models.CharField(max_length=120, blank=True)
    requested_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='hotel_expenses_requested')
    paid_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='hotel_expenses_paid')
    authorized_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='hotel_expenses_authorized')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-expense_date', '-id')

    def __str__(self):
        return f'{self.establishment.name} - {self.description} - {self.amount} {self.currency}'


class MaintenanceTicket(models.Model):
    class Priority(models.TextChoices):
        LOW = 'low', 'Basse'
        NORMAL = 'normal', 'Normale'
        HIGH = 'high', 'Haute'
        URGENT = 'urgent', 'Urgente'

    class Status(models.TextChoices):
        OPEN = 'open', 'Ouvert'
        IN_PROGRESS = 'in_progress', 'En cours'
        RESOLVED = 'resolved', 'Resolu'

    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='maintenance_tickets',
    )
    room = models.ForeignKey(Room, on_delete=models.SET_NULL, null=True, blank=True, related_name='maintenance_tickets')
    title = models.CharField(max_length=140)
    description = models.TextField(blank=True)
    priority = models.CharField(max_length=20, choices=Priority.choices, default=Priority.NORMAL)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)
    reported_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('status', '-created_at')

    def __str__(self):
        return f'{self.establishment.name} - {self.title}'


class HousekeepingLog(models.Model):
    class Action(models.TextChoices):
        MARK_DIRTY = 'mark_dirty', 'Marquee sale'
        START_CLEANING = 'start_cleaning', 'Nettoyage demarre'
        MARK_CLEAN = 'mark_clean', 'Marquee propre'
        INSPECT = 'inspect', 'Inspection validee'
        INCIDENT = 'incident', 'Incident signale'

    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='housekeeping_logs',
    )
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name='housekeeping_logs')
    action = models.CharField(max_length=24, choices=Action.choices)
    room_status = models.CharField(max_length=24)
    housekeeping_status = models.CharField(max_length=24)
    manual_status = models.CharField(max_length=120, blank=True)
    note = models.CharField(max_length=240, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at',)

    def __str__(self):
        return f'{self.establishment.name} - Chambre {self.room.number} - {self.get_action_display()}'


class GuestRequest(models.Model):
    """Demande de service non-marchande initiee par un client depuis sa chambre
    (serviettes, nettoyage, intervention technique, appel reception...), a
    distinguer d'une PosOrder qui porte toujours un montant facturable.
    """

    class RequestType(models.TextChoices):
        TOWELS = 'towels', 'Serviettes / linge'
        CLEANING = 'cleaning', 'Nettoyage de la chambre'
        MAINTENANCE = 'maintenance', 'Intervention technique'
        RECEPTION = 'reception', 'Appel reception'
        OTHER = 'other', 'Autre demande'

    class Status(models.TextChoices):
        NEW = 'new', 'Nouvelle'
        ACKNOWLEDGED = 'acknowledged', 'Prise en compte'
        IN_PROGRESS = 'in_progress', 'En cours'
        DONE = 'done', 'Terminee'
        CANCELLED = 'cancelled', 'Annulee'

    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='guest_requests',
    )
    reservation = models.ForeignKey(
        Reservation,
        on_delete=models.CASCADE,
        related_name='guest_requests',
    )
    room = models.ForeignKey(Room, on_delete=models.SET_NULL, null=True, blank=True, related_name='guest_requests')
    request_type = models.CharField(max_length=24, choices=RequestType.choices)
    message = models.CharField(max_length=280, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.NEW)
    handled_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    # Membre du personnel a qui cette demande est confiee (ex: la Gouvernante de
    # l'affectation de la chambre, ou tiree au sort parmi les gouvernantes actives
    # si la chambre n'a pas encore d'affectation) : chaque agent ne voit que ce qui
    # lui appartient, seul le Manager voit tout.
    assigned_to = models.ForeignKey(StaffMember, on_delete=models.SET_NULL, null=True, blank=True, related_name='guest_requests_assigned')
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        # Anciennement trie par statut (alphabetique) puis date : comme 'new' vient
        # apres 'in_progress', 'done' etc. dans l'ordre alphabetique, les demandes
        # fraichement recues finissaient tout en bas de la liste cote personnel au
        # lieu d'etre visibles en premier. Ordre purement chronologique decroissant
        # pour que la plus recente soit toujours en tete, quel que soit son statut.
        ordering = ('-created_at',)

    def __str__(self):
        return f'{self.establishment.name} - Chambre {self.room_id and self.room.number} - {self.get_request_type_display()}'


class AuditLog(models.Model):
    class Action(models.TextChoices):
        LOGIN = 'login', 'Connexion'
        LOGOUT = 'logout', 'Deconnexion'
        CREATE = 'create', 'Creation'
        UPDATE = 'update', 'Modification'
        CANCEL = 'cancel', 'Annulation'
        PAYMENT = 'payment', 'Paiement'
        CHECK_IN = 'check_in', 'Check-in'
        CHECK_OUT = 'check_out', 'Check-out'
        HOUSEKEEPING = 'housekeeping', 'Housekeeping'
        MAINTENANCE = 'maintenance', 'Maintenance'
        EXPORT = 'export', 'Export'

    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='audit_logs',
    )
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=32, choices=Action.choices)
    object_type = models.CharField(max_length=80)
    object_id = models.CharField(max_length=80, blank=True)
    summary = models.CharField(max_length=240)
    old_value = models.JSONField(null=True, blank=True)
    new_value = models.JSONField(null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at', '-id')

    def __str__(self):
        return f'{self.establishment.name} - {self.get_action_display()} - {self.object_type}'


class Notification(models.Model):
    class NotificationType(models.TextChoices):
        RESERVATION = 'reservation', 'Reservation'
        HOUSEKEEPING = 'housekeeping', 'Housekeeping'
        MAINTENANCE = 'maintenance', 'Maintenance'
        STOCK = 'stock', 'Stock'
        FINANCE = 'finance', 'Finance'
        SYSTEM = 'system', 'Systeme'

    class Priority(models.TextChoices):
        LOW = 'low', 'Basse'
        NORMAL = 'normal', 'Normale'
        HIGH = 'high', 'Haute'
        URGENT = 'urgent', 'Urgente'

    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='notifications',
    )
    recipient = models.ForeignKey(User, on_delete=models.CASCADE, related_name='hotel_notifications', null=True, blank=True)
    notification_type = models.CharField(max_length=32, choices=NotificationType.choices)
    priority = models.CharField(max_length=20, choices=Priority.choices, default=Priority.NORMAL)
    title = models.CharField(max_length=140)
    message = models.CharField(max_length=280)
    # is_read/read_at ne font foi que pour une notification adressee a une personne
    # precise (recipient non-nul) : elle n'a alors qu'un seul lecteur possible, donc un
    # champ unique suffit. Pour une diffusion generale (recipient=None, visible par
    # plusieurs personnes a la fois, voir _notifications_visible_to cote views.py), le
    # "lu" doit etre individuel a chacun - sinon des que l'une des personnes la marque
    # lue, elle disparaitrait des "non lues" de tous les autres alors qu'ils ne l'ont
    # jamais vue. C'est a ca que sert NotificationRead ci-dessous : une ligne par
    # personne qui a effectivement lu cette diffusion, is_read/read_at restant a leurs
    # valeurs par defaut (False/None) pour ce type de notification.
    is_read = models.BooleanField(default=False)
    # Commandes chambre (PosOrder) concernees par cette notification, quand il y en a
    # (ex: la notification "Nouvelle commande" envoyee au Serveur/Barman) : permet de
    # faire passer automatiquement ces commandes de SENT a RECEIVED des que cette
    # notification precise est marquee lue (voir notification_collection), et
    # d'afficher le detail de la commande depuis la notification cote frontend.
    # Vide pour toute notification qui ne concerne pas une commande.
    related_order_ids = models.JSONField(default=list, blank=True)
    # Lien d'action ouvert depuis la notification (ex : "kitchen_dish:12" -> Cuisine > Plats,
    # champ prix du plat 12). Vide pour une notification purement informative.
    action_link = models.CharField(max_length=60, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('is_read', '-created_at', '-id')

    def __str__(self):
        return f'{self.establishment.name} - {self.title}'


class NotificationRead(models.Model):
    """Accuse de lecture individuel d'une diffusion generale (Notification.recipient=
    None). Chaque personne qui la marque comme lue obtient sa propre ligne ici, sans
    affecter la vue des autres : Chadrack peut avoir tout lu pendant que Mbu n'a encore
    rien lu, meme s'ils voient exactement les memes diffusions (voir
    _notifications_visible_to cote views.py). Sans objet pour une notification adressee
    a une personne precise : celle-ci utilise directement Notification.is_read/read_at,
    puisqu'elle n'a qu'un seul lecteur possible.
    """
    notification = models.ForeignKey(Notification, on_delete=models.CASCADE, related_name='reads')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='hotel_notification_reads')
    read_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['notification', 'user'], name='unique_notification_read_per_user'),
        ]

    def __str__(self):
        return f'{self.user} - {self.notification_id}'


class RoomAssignment(models.Model):
    class Priority(models.TextChoices):
        LOW = 'low', 'Basse'
        NORMAL = 'normal', 'Normale'
        HIGH = 'high', 'Haute'
        URGENT = 'urgent', 'Urgente'

    class Status(models.TextChoices):
        TODO = 'todo', 'A faire'
        IN_PROGRESS = 'in_progress', 'En cours'
        DONE = 'done', 'Terminee'
        CANCELED = 'canceled', 'Annulee'

    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='room_assignments',
    )
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name='assignments')
    assigned_to = models.ForeignKey(StaffMember, on_delete=models.SET_NULL, null=True, blank=True, related_name='room_assignments')
    team_name = models.CharField(max_length=120, blank=True)
    priority = models.CharField(max_length=20, choices=Priority.choices, default=Priority.NORMAL)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.TODO)
    note = models.CharField(max_length=240, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    final_validated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='final_validated_room_assignments')
    final_validated_at = models.DateTimeField(null=True, blank=True)
    final_validation_note = models.CharField(max_length=240, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_room_assignments')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('status', '-priority', 'room__number')

    def __str__(self):
        return f'{self.establishment.name} - Chambre {self.room.number}'


class HousekeepingChecklist(models.Model):
    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='housekeeping_checklists',
    )
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name='housekeeping_checklists')
    assignment = models.ForeignKey(RoomAssignment, on_delete=models.SET_NULL, null=True, blank=True, related_name='checklists')
    linen_ok = models.BooleanField(default=False)
    bathroom_ok = models.BooleanField(default=False)
    minibar_ok = models.BooleanField(default=False)
    equipment_ok = models.BooleanField(default=False)
    security_ok = models.BooleanField(default=False)
    note = models.CharField(max_length=240, blank=True)
    validated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at', '-id')

    @property
    def score(self):
        checks = [self.linen_ok, self.bathroom_ok, self.minibar_ok, self.equipment_ok, self.security_ok]
        return sum(1 for check in checks if check)

    def __str__(self):
        return f'{self.establishment.name} - Checklist chambre {self.room.number}'


class HousekeepingChecklistTemplate(models.Model):
    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='housekeeping_checklist_templates',
    )
    room_category = models.ForeignKey(RoomCategory, on_delete=models.CASCADE, related_name='housekeeping_checklist_templates')
    linen_required = models.BooleanField(default=True)
    bathroom_required = models.BooleanField(default=True)
    minibar_required = models.BooleanField(default=True)
    equipment_required = models.BooleanField(default=True)
    security_required = models.BooleanField(default=True)
    extra_items = models.CharField(max_length=360, blank=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('room_category__name', '-created_at')

    def __str__(self):
        return f'{self.establishment.name} - Checklist {self.room_category.name}'


class HousekeepingPhoto(models.Model):
    class PhotoType(models.TextChoices):
        BEFORE = 'before', 'Avant'
        AFTER = 'after', 'Apres'
        INCIDENT = 'incident', 'Incident'

    establishment = models.ForeignKey(Establishment, on_delete=models.CASCADE, related_name='housekeeping_photos')
    room = models.ForeignKey(Room, on_delete=models.CASCADE, related_name='housekeeping_photos')
    assignment = models.ForeignKey(RoomAssignment, on_delete=models.SET_NULL, null=True, blank=True, related_name='photos')
    photo_type = models.CharField(max_length=20, choices=PhotoType.choices)
    file_name = models.CharField(max_length=180)
    storage_reference = models.TextField(blank=True)
    note = models.CharField(max_length=240, blank=True)
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at', '-id')

    def __str__(self):
        return f'{self.establishment.name} - Photo {self.room.number} - {self.get_photo_type_display()}'


class HousekeepingFieldReport(models.Model):
    class ReportType(models.TextChoices):
        LINEN = 'linen', 'Linge'
        LOST_ITEM = 'lost_item', 'Objet oublie'
        CONSUMABLE = 'consumable', 'Consommable'
        INCIDENT = 'incident', 'Incident'

    class Status(models.TextChoices):
        OPEN = 'open', 'Ouvert'
        IN_PROGRESS = 'in_progress', 'En cours'
        RESOLVED = 'resolved', 'Resolu'

    establishment = models.ForeignKey(Establishment, on_delete=models.CASCADE, related_name='housekeeping_field_reports')
    room = models.ForeignKey(Room, on_delete=models.SET_NULL, null=True, blank=True, related_name='housekeeping_field_reports')
    assignment = models.ForeignKey(RoomAssignment, on_delete=models.SET_NULL, null=True, blank=True, related_name='field_reports')
    report_type = models.CharField(max_length=24, choices=ReportType.choices)
    title = models.CharField(max_length=160)
    quantity = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    note = models.CharField(max_length=240, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='housekeeping_field_reports')
    created_at = models.DateTimeField(auto_now_add=True)
    resolved_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('status', '-created_at', '-id')

    def __str__(self):
        return f'{self.establishment.name} - {self.get_report_type_display()} - {self.title}'


class HousekeepingOfflineSync(models.Model):
    class Status(models.TextChoices):
        PENDING = 'pending', 'En attente'
        SYNCED = 'synced', 'Synchronise'
        FAILED = 'failed', 'Echec'

    establishment = models.ForeignKey(Establishment, on_delete=models.CASCADE, related_name='housekeeping_offline_syncs')
    device_label = models.CharField(max_length=120)
    payload = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SYNCED)
    error_message = models.CharField(max_length=240, blank=True)
    synced_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    synced_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at', '-id')

    def __str__(self):
        return f'{self.establishment.name} - Sync {self.device_label} - {self.get_status_display()}'


class ManagerApproval(models.Model):
    class ApprovalType(models.TextChoices):
        DISCOUNT = 'discount', 'Remise'
        REFUND = 'refund', 'Remboursement'
        CANCELLATION = 'cancellation', 'Annulation'
        FORCED_CHECKOUT = 'forced_checkout', 'Check-out force'

    class Status(models.TextChoices):
        PENDING = 'pending', 'En attente'
        APPROVED = 'approved', 'Validee'
        REJECTED = 'rejected', 'Refusee'

    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='manager_approvals',
    )
    reservation = models.ForeignKey(Reservation, on_delete=models.SET_NULL, null=True, blank=True, related_name='manager_approvals')
    approval_type = models.CharField(max_length=32, choices=ApprovalType.choices)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default='USD')
    reason = models.CharField(max_length=240)
    requested_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='requested_manager_approvals')
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='reviewed_manager_approvals')
    reviewed_note = models.CharField(max_length=240, blank=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    # Effet applique automatiquement a la validation (remise ajoutee a la note, remboursement
    # inscrit au folio, reservation annulee...) ou ce qu'il reste a faire a la Reception.
    applied_at = models.DateTimeField(null=True, blank=True)
    applied_summary = models.CharField(max_length=240, blank=True)

    class Meta:
        ordering = ('status', '-requested_at', '-id')

    def __str__(self):
        return f'{self.establishment.name} - {self.get_approval_type_display()} - {self.get_status_display()}'


class PurchaseRequest(models.Model):
    class Service(models.TextChoices):
        RECEPTION = 'reception', 'Reception'
        RESTAURANT = 'restaurant', 'Restaurant'
        BAR = 'bar', 'Bar'
        HOUSEKEEPING = 'housekeeping', 'Housekeeping'
        MAINTENANCE = 'maintenance', 'Maintenance'
        FINANCE = 'finance', 'Finance'

    class Status(models.TextChoices):
        PENDING = 'pending', 'En attente'
        APPROVED = 'approved', 'Approuvee'
        REJECTED = 'rejected', 'Refusee'

    establishment = models.ForeignKey(Establishment, on_delete=models.CASCADE, related_name='purchase_requests')
    service = models.CharField(max_length=24, choices=Service.choices)
    item_name = models.CharField(max_length=160)
    quantity = models.DecimalField(max_digits=10, decimal_places=2)
    estimated_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default='USD')
    reason = models.CharField(max_length=240)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    requested_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='purchase_requests')
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='reviewed_purchase_requests')
    reviewed_note = models.CharField(max_length=240, blank=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('status', '-requested_at', '-id')

    def __str__(self):
        return f'{self.establishment.name} - {self.item_name} - {self.get_status_display()}'


class ReceptionHandover(models.Model):
    establishment = models.ForeignKey(Establishment, on_delete=models.CASCADE, related_name='reception_handovers')
    shift_label = models.CharField(max_length=120)
    notes = models.TextField()
    open_alerts = models.CharField(max_length=240, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='reception_handovers')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at', '-id')

    def __str__(self):
        return f'{self.establishment.name} - {self.shift_label}'


class HousekeepingClosure(models.Model):
    """Cloture journaliere d'une Gouvernante : bilan strictement personnel
    (chambres et demandes clients qu'elle a elle-meme traitees depuis sa
    derniere cloture) genere depuis le menu dedie "Cloture", puis imprimable.
    Chaque Gouvernante ne voit que ses propres clotures ; seul le Manager
    peut consulter celles de toute l'equipe.
    """
    establishment = models.ForeignKey(Establishment, on_delete=models.CASCADE, related_name='housekeeping_closures')
    staff = models.ForeignKey(StaffMember, on_delete=models.SET_NULL, null=True, blank=True, related_name='housekeeping_closures')
    rooms_done = models.PositiveIntegerField(default=0)
    requests_done = models.PositiveIntegerField(default=0)
    notes = models.CharField(max_length=240, blank=True)
    period_start = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at', '-id')

    def __str__(self):
        return f'{self.establishment.name} - {self.staff} - {self.created_at:%Y-%m-%d}'


class ReceptionCashStation(models.Model):
    class Status(models.TextChoices):
        OPEN = 'open', 'Ouverte'
        CLOSED = 'closed', 'Fermee'

    establishment = models.ForeignKey(Establishment, on_delete=models.CASCADE, related_name='reception_cash_stations')
    name = models.CharField(max_length=120)
    opening_float = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default='USD')
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)
    opened_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='opened_reception_cash_stations')
    opened_at = models.DateTimeField(auto_now_add=True)
    closed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='closed_reception_cash_stations')
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('status', '-opened_at', 'name')

    def __str__(self):
        return f'{self.establishment.name} - {self.name} - {self.get_status_display()}'


class Supplier(models.Model):
    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='suppliers',
    )
    name = models.CharField(max_length=160)
    contact_name = models.CharField(max_length=120, blank=True)
    phone = models.CharField(max_length=40, blank=True)
    email = models.EmailField(blank=True)
    category = models.CharField(max_length=80, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('establishment', 'name')
        ordering = ('name',)

    def __str__(self):
        return f'{self.establishment.name} - {self.name}'


class PurchaseOrder(models.Model):
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Brouillon'
        SENT = 'sent', 'Envoye'
        PARTIALLY_RECEIVED = 'partially_received', 'Recu partiellement'
        RECEIVED = 'received', 'Recu'
        CANCELED = 'canceled', 'Annule'

    establishment = models.ForeignKey(
        Establishment,
        on_delete=models.CASCADE,
        related_name='purchase_orders',
    )
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name='purchase_orders')
    order_number = models.CharField(max_length=40)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    expected_date = models.DateField(null=True, blank=True)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    currency = models.CharField(max_length=3, default='USD')
    note = models.CharField(max_length=240, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    received_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ('establishment', 'order_number')
        ordering = ('-created_at', '-id')

    def __str__(self):
        return f'{self.establishment.name} - {self.order_number}'


class PurchaseOrderLine(models.Model):
    purchase_order = models.ForeignKey(PurchaseOrder, on_delete=models.CASCADE, related_name='lines')
    product = models.ForeignKey(StockProduct, on_delete=models.PROTECT, related_name='purchase_order_lines')
    ordered_quantity = models.DecimalField(max_digits=10, decimal_places=2)
    received_quantity = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    unit_cost = models.DecimalField(max_digits=10, decimal_places=2, default=0)

    class Meta:
        unique_together = ('purchase_order', 'product')
        ordering = ('product__name', 'id')

    def __str__(self):
        return f'{self.purchase_order.order_number} - {self.product.name}'


class SubscriptionPlan(models.Model):
    """Formule d'abonnement au SaaS (Basique, Pro...), geree depuis la console de la plateforme.

    Trois types : "par mois" (monthly_price = prix d'un mois, l'hotel paie le nombre de mois voulu),
    "forfait" (monthly_price = prix total du forfait, qui couvre duration_months mois) ou "a vie"
    (monthly_price = prix unique : l'hotel paie une fois et ne paie plus jamais)."""

    class BillingType(models.TextChoices):
        MONTHLY = 'monthly', 'Par mois'
        FIXED = 'fixed', 'Forfait'
        LIFETIME = 'lifetime', 'A vie'

    name = models.CharField(max_length=80)
    billing_type = models.CharField(max_length=10, choices=BillingType.choices, default=BillingType.MONTHLY)
    # Prix d'un mois (formule par mois) ou prix total du forfait (formule forfait).
    monthly_price = models.DecimalField(max_digits=10, decimal_places=2)
    # Nombre de mois couverts par un forfait (1 pour une formule par mois).
    duration_months = models.PositiveSmallIntegerField(default=1)
    currency = models.CharField(max_length=3, default='USD')
    description = models.CharField(max_length=240, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('monthly_price', 'name')

    def __str__(self):
        if self.billing_type == self.BillingType.LIFETIME:
            return f'{self.name} ({self.monthly_price} {self.currency}, a vie)'
        if self.billing_type == self.BillingType.FIXED:
            return f'{self.name} ({self.monthly_price} {self.currency} pour {self.duration_months} mois)'
        return f'{self.name} ({self.monthly_price} {self.currency}/mois)'


class SubscriptionPayment(models.Model):
    """Paiement d'abonnement recu d'un hotel. Chaque paiement prolonge `Establishment.paid_until`
    du nombre de mois payes et porte un numero de recu unique."""

    class Method(models.TextChoices):
        MOBILE_MONEY = 'mobile_money', 'Mobile Money'
        CASH = 'cash', 'Especes'
        BANK_TRANSFER = 'bank_transfer', 'Virement bancaire'
        CARD = 'card', 'Carte bancaire'
        OTHER = 'other', 'Autre'

    # PROTECT : un paiement est une piece comptable, il ne disparait jamais avec l'hotel.
    establishment = models.ForeignKey(Establishment, on_delete=models.PROTECT, related_name='subscription_payments')
    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.SET_NULL, null=True, blank=True, related_name='payments')
    receipt_number = models.CharField(max_length=32, unique=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3, default='USD')
    method = models.CharField(max_length=20, choices=Method.choices)
    reference = models.CharField(max_length=120, blank=True)
    months = models.PositiveSmallIntegerField(default=1)
    # Paiement unique d'une licence a vie : pas de fin de periode (period_end vide, months = 0).
    is_lifetime = models.BooleanField(default=False)
    period_start = models.DateField()
    period_end = models.DateField(null=True, blank=True)
    paid_at = models.DateField()
    note = models.CharField(max_length=240, blank=True)
    recorded_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='recorded_subscription_payments',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-paid_at', '-id')

    def __str__(self):
        return f'{self.receipt_number} - {self.establishment.name} - {self.amount} {self.currency}'


class PlatformSettings(models.Model):
    """Reglages de la plateforme Digit.Hotels, modifies par le super-utilisateur depuis la console
    (menu Parametres). Un seul enregistrement (id = 1) : l'en-tete et le pied des recus d'abonnement."""

    company_name = models.CharField(max_length=120, default='Digit.Hotels')
    tagline = models.CharField(max_length=160, blank=True, default='by Chrismaz · logiciel de gestion hôtelière')
    address = models.CharField(max_length=240, blank=True)
    phone = models.CharField(max_length=60, blank=True)
    email = models.CharField(max_length=120, blank=True)
    website = models.CharField(max_length=160, blank=True)
    # Identifiants legaux affiches sur le recu (RCCM, Id. Nat., NIF...).
    legal_ids = models.CharField(max_length=200, blank=True)
    receipt_footer = models.CharField(max_length=240, blank=True, default='Merci pour votre confiance.')
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    class Meta:
        verbose_name = 'Paramètres de la plateforme'
        verbose_name_plural = 'Paramètres de la plateforme'

    def __str__(self):
        return f'Paramètres de la plateforme ({self.company_name})'

    @classmethod
    def load(cls):
        settings, _ = cls.objects.get_or_create(pk=1)
        return settings


class SiteImage(models.Model):
    """Image du site public (photo de chambre, galerie, couverture, logo...) envoyee par le Manager.

    Le fichier est conserve dans la base de donnees elle-meme : aucune configuration de stockage
    (MEDIA_ROOT, serveur de fichiers) n'est necessaire, les images suivent les sauvegardes de la base
    et restent disponibles apres un redeploiement. Servie par /api/public/hotels/<slug>/images/<id>/.
    """

    establishment = models.ForeignKey(Establishment, on_delete=models.CASCADE, related_name='site_images')
    data = models.BinaryField()
    content_type = models.CharField(max_length=40)
    file_name = models.CharField(max_length=160, blank=True)
    size = models.PositiveIntegerField(default=0)
    width = models.PositiveIntegerField(null=True, blank=True)
    height = models.PositiveIntegerField(null=True, blank=True)
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at', '-id')

    def __str__(self):
        return f'{self.establishment.name} - Image {self.id}'
