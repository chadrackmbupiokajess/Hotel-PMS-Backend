"""Supprime les doublons de facturation des commandes passees depuis la chambre.

Avant le correctif du 06/10/2026, une commande room-service etait ajoutee a la note du client
a sa creation ("<numero> (chambre) - ...") PUIS une seconde fois quand le client confirmait la
reception ("<numero> - ..."). Cette commande retire la seconde ligne quand la premiere existe.

Utilisation :
    python manage.py corriger_doublons_room_service           (simulation, ne modifie rien)
    python manage.py corriger_doublons_room_service --appliquer
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from hotel.models import FolioCharge, PosOrder


class Command(BaseCommand):
    help = "Retire les lignes de note client facturees en double pour les commandes room-service."

    def add_arguments(self, parser):
        parser.add_argument('--appliquer', action='store_true', help='Supprime reellement les doublons (sinon simple simulation).')

    def handle(self, *args, **options):
        apply_changes = options['appliquer']
        orders = PosOrder.objects.filter(placed_by_guest=True, reservation__isnull=False)
        to_delete = []
        for order in orders.iterator():
            charges = FolioCharge.objects.filter(
                reservation_id=order.reservation_id,
                service=order.service,
                description__startswith=order.order_number,
                amount__gt=0,
            )
            creation = [charge for charge in charges if charge.description.startswith(f'{order.order_number} (chambre)')]
            ack = [charge for charge in charges if not charge.description.startswith(f'{order.order_number} (chambre)')]
            if creation and ack:
                for charge in ack:
                    to_delete.append(charge)
                    self.stdout.write(f'Doublon : {order.order_number} - {charge.amount} {charge.currency} (reservation #{order.reservation_id})')
        total = sum(charge.amount for charge in to_delete)
        if not to_delete:
            self.stdout.write(self.style.SUCCESS('Aucun doublon trouve.'))
            return
        if not apply_changes:
            self.stdout.write(self.style.WARNING(f'{len(to_delete)} doublon(s), total {total}. Relancez avec --appliquer pour les supprimer.'))
            return
        with transaction.atomic():
            FolioCharge.objects.filter(id__in=[charge.id for charge in to_delete]).delete()
        self.stdout.write(self.style.SUCCESS(f'{len(to_delete)} doublon(s) supprime(s), total {total}.'))
