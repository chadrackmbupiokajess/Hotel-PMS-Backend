import json

from django.test import TestCase
from django.urls import reverse

from .models import CashClosure, Establishment, FolioCharge, HousekeepingLog, KeyCard, MaintenanceTicket, PosOrder, PosTable, Room, RoomCategory, StaffMember, StockProduct


class EstablishmentOnboardingTests(TestCase):
    def register_hotel(self, name, email='manager@hotel.test', is_public=False):
        return self.client.post(
            reverse('register_establishment'),
            data=json.dumps({
                'name': name,
                'city': 'Kinshasa',
                'manager_name': 'Alice Manager',
                'manager_email': email,
                'password': 'password123',
                'is_public': is_public,
            }),
            content_type='application/json',
        )

    def test_local_cors_preflight_is_allowed_for_next_frontend(self):
        response = self.client.options(
            reverse('register_establishment'),
            HTTP_ORIGIN='http://localhost:3000',
        )

        self.assertEqual(response.status_code, 204)
        self.assertEqual(response['Access-Control-Allow-Origin'], 'http://localhost:3000')
        self.assertIn('PATCH', response['Access-Control-Allow-Methods'])
        self.assertIn('DELETE', response['Access-Control-Allow-Methods'])

    def test_register_establishment_requires_manager_before_creating_hotel(self):
        response = self.client.post(
            reverse('register_establishment'),
            data=json.dumps({'name': 'Jessna Flat'}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Establishment.objects.count(), 0)

    def test_register_establishment_creates_hotel_manager_and_compact_url(self):
        response = self.register_hotel('Jessna Flat', 'manager@jessna.test')

        self.assertEqual(response.status_code, 201)
        payload = response.json()
        self.assertEqual(payload['slug'], 'jessnaflat')
        self.assertTrue(payload['manager_configured'])
        self.assertEqual(payload['room_stats']['total'], 0)
        self.assertEqual(payload['staff']['role'], StaffMember.Role.MANAGER)
        self.assertEqual(Establishment.objects.count(), 1)
        self.assertEqual(StaffMember.objects.count(), 1)
        self.assertEqual(Room.objects.filter(establishment__slug='jessnaflat').count(), 0)

    def test_register_establishment_generates_compact_unique_slug(self):
        self.register_hotel('Mbu Palace', 'manager1@mbu.test')
        response = self.register_hotel('Mbu Palace', 'manager2@mbu.test')

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['slug'], 'mbupalace2')

    def test_same_manager_email_can_exist_in_different_hotels(self):
        first = self.register_hotel('Hotel One', 'same-manager@hotel.test')
        self.client = self.client_class()
        second = self.register_hotel('Hotel Two', 'same-manager@hotel.test')

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        self.assertEqual(StaffMember.objects.filter(user__email='same-manager@hotel.test').count(), 2)

        self.client = self.client_class()
        login_response = self.client.post(
            reverse('login_staff'),
            data=json.dumps({
                'identifier': 'same-manager@hotel.test',
                'hotel_slug': 'hoteltwo',
                'password': 'password123',
            }),
            content_type='application/json',
        )

        self.assertEqual(login_response.status_code, 200)
        self.assertEqual(login_response.json()['staff']['establishment']['slug'], 'hoteltwo')

    def test_manager_can_login_and_receives_rbac_modules(self):
        self.register_hotel('Hotel Login', 'alice@login.test')
        self.client = self.client_class()

        response = self.client.post(
            reverse('login_staff'),
            data=json.dumps({'email': 'alice@login.test', 'password': 'password123'}),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['staff']['role'], StaffMember.Role.MANAGER)
        self.assertEqual(payload['staff']['establishment']['slug'], 'hotellogin')
        self.assertIn('Finance', payload['staff']['modules'])

    def test_manager_can_login_with_name_inside_hotel_admin_url(self):
        self.register_hotel('Hotel Name Login', 'alice-name@login.test')
        self.client = self.client_class()

        response = self.client.post(
            reverse('login_staff'),
            data=json.dumps({
                'identifier': 'Alice Manager',
                'hotel_slug': 'hotelnamelogin',
                'password': 'password123',
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['staff']['role'], StaffMember.Role.MANAGER)

    def test_staff_can_login_with_name_inside_hotel_admin_url(self):
        self.register_hotel('Hotel Staff Login', 'manager@staff-login.test')
        self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Rebecca Front',
                'email': 'rebecca@staff-login.test',
                'password': 'password123',
                'role': StaffMember.Role.RECEPTIONIST,
            }),
            content_type='application/json',
        )
        self.client = self.client_class()

        response = self.client.post(
            reverse('login_staff'),
            data=json.dumps({
                'identifier': 'Rebecca Front',
                'hotel_slug': 'hotelstafflogin',
                'password': 'password123',
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['staff']['role'], StaffMember.Role.RECEPTIONIST)
        self.assertIn('Reception', payload['staff']['modules'])
        self.assertNotIn('Administration', payload['staff']['modules'])

    def test_login_rejects_wrong_password(self):
        self.register_hotel('Hotel Bad Login', 'manager@bad-login.test')
        self.client = self.client_class()

        response = self.client.post(
            reverse('login_staff'),
            data=json.dumps({
                'identifier': 'manager@bad-login.test',
                'hotel_slug': 'hotelbadlogin',
                'password': 'bad-password',
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()['error'], "Nom d'utilisateur ou mot de passe incorrect.")

    def test_login_reports_unknown_user_for_hotel(self):
        self.register_hotel('Hotel Unknown Manager', 'manager@known.test')
        self.client = self.client_class()

        response = self.client.post(
            reverse('login_staff'),
            data=json.dumps({
                'identifier': 'nobody@known.test',
                'hotel_slug': 'hotelunknownmanager',
                'password': 'password123',
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()['error'], "Nom d'utilisateur ou mot de passe incorrect.")

    def test_overview_returns_selected_establishment_rooms(self):
        self.register_hotel('Hotel A', 'manager@a.test')
        self.client = self.client_class()
        self.register_hotel('Hotel B', 'manager@b.test')

        response = self.client.get(reverse('establishment_overview', kwargs={'slug': 'hotela'}))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['name'], 'Hotel A')
        self.assertTrue(response.json()['manager_configured'])
        self.assertEqual(len(response.json()['rooms']), 0)

    def test_overview_returns_404_for_unknown_hotel_slug(self):
        response = self.client.get(reverse('establishment_overview', kwargs={'slug': 'unknownhotel'}))

        self.assertEqual(response.status_code, 404)

    def test_manager_can_create_staff_member_for_own_establishment(self):
        self.register_hotel('Hotel Team', 'manager@team.test')

        response = self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Rebecca Front',
                'email': 'rebecca@team.test',
                'password': 'password123',
                'role': StaffMember.Role.RECEPTIONIST,
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201)
        payload = response.json()
        self.assertEqual(payload['staff']['role'], StaffMember.Role.RECEPTIONIST)
        self.assertEqual(payload['staff']['establishment']['slug'], 'hotelteam')
        self.assertIn('Reservations', payload['staff']['modules'])
        self.assertNotIn('Administration', payload['staff']['modules'])

    def test_same_staff_email_is_allowed_in_different_hotels_but_not_same_hotel(self):
        self.register_hotel('Hotel Staff One', 'manager@staff-one.test')
        first_staff = self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Josue Reception',
                'email': 'josue@hotel.test',
                'password': 'password123',
                'role': StaffMember.Role.RECEPTIONIST,
            }),
            content_type='application/json',
        )
        duplicate_same_hotel = self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Josue Duplicate',
                'email': 'josue@hotel.test',
                'password': 'password123',
                'role': StaffMember.Role.RECEPTIONIST,
            }),
            content_type='application/json',
        )

        self.client = self.client_class()
        self.register_hotel('Hotel Staff Two', 'manager@staff-two.test')
        second_staff = self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Josue Reception',
                'email': 'josue@hotel.test',
                'password': 'password123',
                'role': StaffMember.Role.RECEPTIONIST,
            }),
            content_type='application/json',
        )

        self.assertEqual(first_staff.status_code, 201)
        self.assertEqual(duplicate_same_hotel.status_code, 409)
        self.assertEqual(second_staff.status_code, 201)
        self.assertEqual(StaffMember.objects.filter(user__email='josue@hotel.test').count(), 2)

    def test_staff_list_is_limited_to_logged_in_establishment(self):
        self.register_hotel('Hotel Alpha', 'manager@alpha.test')
        self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Alpha Reception',
                'email': 'reception@alpha.test',
                'password': 'password123',
                'role': StaffMember.Role.RECEPTIONIST,
            }),
            content_type='application/json',
        )

        self.client = self.client_class()
        self.register_hotel('Hotel Beta', 'manager@beta.test')

        response = self.client.get(reverse('staff_collection'))

        self.assertEqual(response.status_code, 200)
        emails = [staff['email'] for staff in response.json()['staff']]
        self.assertIn('manager@beta.test', emails)
        self.assertNotIn('reception@alpha.test', emails)

    def test_non_manager_cannot_create_staff_member(self):
        self.register_hotel('Hotel Roles', 'manager@roles.test')
        self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Service Bar',
                'email': 'bar@roles.test',
                'password': 'password123',
                'role': StaffMember.Role.SERVER,
            }),
            content_type='application/json',
        )

        self.client.post(
            reverse('login_staff'),
            data=json.dumps({'email': 'bar@roles.test', 'password': 'password123'}),
            content_type='application/json',
        )
        response = self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Unauthorized',
                'email': 'nope@roles.test',
                'password': 'password123',
                'role': StaffMember.Role.ACCOUNTANT,
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 403)

    def test_manager_can_create_room_for_own_establishment(self):
        self.register_hotel('Hotel Rooms', 'manager@rooms.test')

        response = self.client.post(
            reverse('room_collection'),
            data=json.dumps({
                'number': '101',
                'category': 'Standard',
                'nightly_rate': '90',
                'currency': 'USD',
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['room']['number'], '101')
        self.assertEqual(Room.objects.filter(establishment__slug='hotelrooms').count(), 1)

    def test_non_manager_cannot_create_room(self):
        self.register_hotel('Hotel Room Roles', 'manager@room-roles.test')
        self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Reception Room',
                'email': 'reception@room-roles.test',
                'password': 'password123',
                'role': StaffMember.Role.RECEPTIONIST,
            }),
            content_type='application/json',
        )
        self.client.post(
            reverse('login_staff'),
            data=json.dumps({'email': 'reception@room-roles.test', 'password': 'password123'}),
            content_type='application/json',
        )

        response = self.client.post(
            reverse('room_collection'),
            data=json.dumps({
                'number': '102',
                'category': 'Standard',
                'nightly_rate': '90',
                'currency': 'USD',
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 403)

    def test_manager_can_update_finance_settings(self):
        self.register_hotel('Hotel Finance Settings', 'manager@finance-settings.test')

        response = self.client.patch(
            reverse('establishment_settings'),
            data=json.dumps({
                'tax_rate': '18',
                'exchange_rate': '2850',
                'default_currency': 'USD',
                'local_currency': 'CDF',
                'is_public': True,
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        establishment = Establishment.objects.get(slug='hotelfinancesettings')
        self.assertEqual(float(establishment.tax_rate), 18.0)
        self.assertEqual(float(establishment.exchange_rate), 2850.0)
        self.assertTrue(establishment.is_public)

    def test_manager_can_update_public_location(self):
        self.register_hotel('Hotel Location', 'manager@location.test', is_public=True)

        response = self.client.patch(
            reverse('establishment_settings'),
            data=json.dumps({
                'city': 'Kinshasa',
                'address': 'Avenue Test 12, Gombe',
                'latitude': '-4.325000',
                'longitude': '15.322200',
            }),
            content_type='application/json',
        )
        public_response = self.client.get(reverse('public_establishment_site', kwargs={'slug': 'hotellocation'}))

        establishment = Establishment.objects.get(slug='hotellocation')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(establishment.address, 'Avenue Test 12, Gombe')
        self.assertEqual(float(establishment.latitude), -4.325)
        self.assertEqual(public_response.json()['address'], 'Avenue Test 12, Gombe')
        self.assertEqual(public_response.json()['latitude'], -4.325)

    def test_accountant_can_update_tax_exchange_rate_and_close_cash(self):
        self.register_hotel('Hotel Accountant', 'manager@accountant.test')
        self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Finance Control',
                'email': 'finance@accountant.test',
                'password': 'password123',
                'role': StaffMember.Role.ACCOUNTANT,
            }),
            content_type='application/json',
        )
        self.client = self.client_class()
        self.client.post(
            reverse('login_staff'),
            data=json.dumps({
                'identifier': 'finance@accountant.test',
                'hotel_slug': 'hotelaccountant',
                'password': 'password123',
            }),
            content_type='application/json',
        )

        settings_response = self.client.patch(
            reverse('establishment_settings'),
            data=json.dumps({
                'tax_rate': '18',
                'exchange_rate': '2850',
                'is_public': True,
            }),
            content_type='application/json',
        )
        closure_response = self.client.post(
            reverse('cash_closure_collection'),
            data=json.dumps({
                'period_label': '2026-08-20',
                'theoretical_amount': '100',
                'actual_amount': '97',
                'currency': 'USD',
                'journal': 'Ecart caisse du soir',
            }),
            content_type='application/json',
        )

        establishment = Establishment.objects.get(slug='hotelaccountant')
        self.assertEqual(settings_response.status_code, 200)
        self.assertEqual(float(establishment.tax_rate), 18.0)
        self.assertEqual(float(establishment.exchange_rate), 2850.0)
        self.assertFalse(establishment.is_public)
        self.assertEqual(closure_response.status_code, 201)
        self.assertEqual(CashClosure.objects.get(establishment=establishment).difference_amount, -3)

    def test_manager_can_manage_stock_products_and_movements(self):
        self.register_hotel('Hotel Stock Manager', 'manager@stock-manager.test')
        product_response = self.client.post(
            reverse('stock_product_collection'),
            data=json.dumps({
                'name': 'Eau minerale',
                'zone': 'restaurant',
                'unit': 'bouteille',
                'quantity': '10',
                'min_threshold': '5',
                'unit_cost': '1.50',
                'currency': 'USD',
            }),
            content_type='application/json',
        )

        self.assertEqual(product_response.status_code, 201)
        product_id = product_response.json()['product']['id']

        movement_response = self.client.post(
            reverse('stock_movement_collection'),
            data=json.dumps({
                'product_id': product_id,
                'movement_type': 'out',
                'quantity': '6',
                'note': 'Service restaurant',
            }),
            content_type='application/json',
        )

        self.assertEqual(movement_response.status_code, 201)
        self.assertEqual(StockProduct.objects.get(id=product_id).quantity, 4)
        dashboard = self.client.get(reverse('management_dashboard'))
        self.assertEqual(dashboard.status_code, 200)
        self.assertEqual(dashboard.json()['summary']['stock']['critical'], 1)

    def test_manager_can_create_urgent_maintenance_ticket_and_block_room(self):
        self.register_hotel('Hotel Maintenance Manager', 'manager@maintenance-manager.test')
        room_id = self.client.post(
            reverse('room_collection'),
            data=json.dumps({'number': '701', 'category': 'Standard', 'nightly_rate': '100', 'currency': 'USD'}),
            content_type='application/json',
        ).json()['room']['id']

        response = self.client.post(
            reverse('maintenance_ticket_collection'),
            data=json.dumps({
                'room_id': room_id,
                'title': 'Climatiseur en panne',
                'description': 'Intervention urgente demandee.',
                'priority': 'urgent',
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(MaintenanceTicket.objects.count(), 1)
        self.assertEqual(Room.objects.get(id=room_id).status, 'out_of_service')

        close_response = self.client.patch(
            reverse('maintenance_ticket_collection'),
            data=json.dumps({'ticket_id': response.json()['ticket']['id'], 'status': 'resolved'}),
            content_type='application/json',
        )

        self.assertEqual(close_response.status_code, 200)
        self.assertEqual(close_response.json()['ticket']['status'], 'resolved')

    def test_housekeeping_can_run_room_cleaning_workflow_and_report_incident(self):
        self.register_hotel('Hotel Housekeeping Flow', 'manager@hk-flow.test')
        room_id = self.client.post(
            reverse('room_collection'),
            data=json.dumps({'number': '801', 'category': 'Standard', 'nightly_rate': '100', 'currency': 'USD'}),
            content_type='application/json',
        ).json()['room']['id']
        self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Grace Housekeeping',
                'email': 'grace@hk-flow.test',
                'password': 'password123',
                'role': StaffMember.Role.HOUSEKEEPING,
            }),
            content_type='application/json',
        )
        self.client = self.client_class()
        self.client.post(
            reverse('login_staff'),
            data=json.dumps({
                'identifier': 'grace@hk-flow.test',
                'hotel_slug': 'hotelhousekeepingflow',
                'password': 'password123',
            }),
            content_type='application/json',
        )

        mark_dirty = self.client.patch(
            reverse('room_housekeeping_status', kwargs={'room_id': room_id}),
            data=json.dumps({'action': 'mark_dirty', 'manual_status': 'Rideau tache', 'note': 'A reprendre avant inspection'}),
            content_type='application/json',
        )
        start = self.client.patch(
            reverse('room_housekeeping_status', kwargs={'room_id': room_id}),
            data=json.dumps({'action': 'start_cleaning'}),
            content_type='application/json',
        )
        clean = self.client.patch(
            reverse('room_housekeeping_status', kwargs={'room_id': room_id}),
            data=json.dumps({'action': 'mark_clean'}),
            content_type='application/json',
        )
        inspect = self.client.patch(
            reverse('room_housekeeping_status', kwargs={'room_id': room_id}),
            data=json.dumps({'action': 'inspect'}),
            content_type='application/json',
        )
        incident = self.client.post(
            reverse('maintenance_ticket_collection'),
            data=json.dumps({
                'room_id': room_id,
                'title': 'Ampoule salle de bain',
                'priority': 'normal',
            }),
            content_type='application/json',
        )

        self.assertEqual(mark_dirty.status_code, 200)
        self.assertEqual(start.json()['room']['housekeeping_status'], 'in_progress')
        self.assertEqual(clean.json()['room']['housekeeping_status'], 'clean')
        self.assertEqual(inspect.json()['room']['status'], 'available')
        self.assertEqual(inspect.json()['room']['housekeeping_status'], 'inspected')
        self.assertEqual(incident.status_code, 201)
        self.assertEqual(HousekeepingLog.objects.filter(room_id=room_id).count(), 5)
        self.assertTrue(HousekeepingLog.objects.filter(room_id=room_id, action='incident').exists())

    def test_housekeeping_role_can_manage_templates_photos_reports_and_sync(self):
        self.register_hotel('Hotel Housekeeping Extras', 'manager@hk-extra.test')
        room_id = self.client.post(
            reverse('room_collection'),
            data=json.dumps({'number': '811', 'category': 'Standard', 'nightly_rate': '100', 'currency': 'USD'}),
            content_type='application/json',
        ).json()['room']['id']
        self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Lina Cleaning',
                'email': 'lina@hk-extra.test',
                'password': 'password123',
                'role': StaffMember.Role.HOUSEKEEPING,
            }),
            content_type='application/json',
        )
        self.client = self.client_class()
        self.client.post(
            reverse('login_staff'),
            data=json.dumps({
                'identifier': 'lina@hk-extra.test',
                'hotel_slug': 'hotelhousekeepingextras',
                'password': 'password123',
            }),
            content_type='application/json',
        )

        template_response = self.client.post(
            reverse('housekeeping_template_collection'),
            data=json.dumps({
                'room_category_id': self.client.get(reverse('room_collection')).json()['rooms'][0]['category']['id'],
                'linen_required': True,
                'bathroom_required': True,
                'minibar_required': True,
                'equipment_required': True,
                'security_required': True,
                'extra_items': 'rideau, savon',
            }),
            content_type='application/json',
        )
        assignment_response = self.client.post(
            reverse('housekeeping_assignment_collection'),
            data=json.dumps({'room_id': room_id, 'priority': 'high', 'note': 'Nettoyage prioritaire'}),
            content_type='application/json',
        )
        photo_response = self.client.post(
            reverse('housekeeping_photo_collection'),
            data=json.dumps({
                'room_id': room_id,
                'assignment_id': assignment_response.json()['assignment']['id'],
                'photo_type': 'before',
                'file_name': 'before-811.jpg',
                'note': 'Avant nettoyage',
            }),
            content_type='application/json',
        )
        report_response = self.client.post(
            reverse('housekeeping_report_collection'),
            data=json.dumps({
                'room_id': room_id,
                'assignment_id': assignment_response.json()['assignment']['id'],
                'report_type': 'linen',
                'title': 'Linge manquant',
                'quantity': '2',
                'note': '2 draps manquants',
            }),
            content_type='application/json',
        )
        sync_response = self.client.post(
            reverse('housekeeping_offline_sync_collection'),
            data=json.dumps({
                'device_label': 'tablet-01',
                'payload': {'room_id': room_id, 'status': 'done'},
            }),
            content_type='application/json',
        )

        self.assertEqual(template_response.status_code, 201)
        self.assertEqual(photo_response.status_code, 201)
        self.assertEqual(report_response.status_code, 201)
        self.assertEqual(sync_response.status_code, 201)
        self.assertEqual(template_response.json()['template']['extra_items'], 'rideau, savon')
        self.assertEqual(photo_response.json()['photo']['photo_type'], 'before')
        self.assertEqual(report_response.json()['report']['report_type'], 'linen')
        self.assertEqual(sync_response.json()['sync']['device_label'], 'tablet-01')

    def test_housekeeping_photo_accepts_data_url_payloads(self):
        self.register_hotel('Hotel Photo Data URL', 'manager@photo-url.test')
        room_id = self.client.post(
            reverse('room_collection'),
            data=json.dumps({'number': '812', 'category': 'Standard', 'nightly_rate': '100', 'currency': 'USD'}),
            content_type='application/json',
        ).json()['room']['id']
        self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Lina Cleaning',
                'email': 'lina@photo-url.test',
                'password': 'password123',
                'role': StaffMember.Role.HOUSEKEEPING,
            }),
            content_type='application/json',
        )
        self.client = self.client_class()
        self.client.post(
            reverse('login_staff'),
            data=json.dumps({
                'identifier': 'lina@photo-url.test',
                'hotel_slug': 'hotelphotodataurl',
                'password': 'password123',
            }),
            content_type='application/json',
        )

        assignment_response = self.client.post(
            reverse('housekeeping_assignment_collection'),
            data=json.dumps({'room_id': room_id, 'priority': 'high', 'note': 'Nettoyage avant photo'}),
            content_type='application/json',
        )
        big_data_url = 'data:image/png;base64,' + ('A' * 5000)
        response = self.client.post(
            reverse('housekeeping_photo_collection'),
            data=json.dumps({
                'room_id': room_id,
                'assignment_id': assignment_response.json()['assignment']['id'],
                'photo_type': 'before',
                'file_name': 'before-812.png',
                'storage_reference': big_data_url,
                'note': 'Avant nettoyage',
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertIn('data:image/png;base64,', response.json()['photo']['storage_reference'])

    def test_management_dashboard_includes_housekeeping_productivity_summary(self):
        self.register_hotel('Hotel HK Dashboard', 'manager@hk-dashboard.test')
        room_id = self.client.post(
            reverse('room_collection'),
            data=json.dumps({'number': '901', 'category': 'Standard', 'nightly_rate': '120', 'currency': 'USD'}),
            content_type='application/json',
        ).json()['room']['id']
        assignment_response = self.client.post(
            reverse('housekeeping_assignment_collection'),
            data=json.dumps({'room_id': room_id, 'priority': 'normal', 'note': 'Nettoyage de routine'}),
            content_type='application/json',
        )
        assignment_id = assignment_response.json()['assignment']['id']
        assignment = self.client.patch(
            reverse('housekeeping_assignment_collection'),
            data=json.dumps({'assignment_id': assignment_id, 'status': 'in_progress'}),
            content_type='application/json',
        )
        self.assertEqual(assignment.status_code, 200)

        dashboard = self.client.get(reverse('management_dashboard'))
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn('housekeeping_productivity', dashboard.json())

    def test_reception_can_create_reservation_and_run_check_in_out(self):
        self.register_hotel('Hotel Stay', 'manager@stay.test')
        room_response = self.client.post(
            reverse('room_collection'),
            data=json.dumps({
                'number': '201',
                'category': 'Deluxe',
                'nightly_rate': '140',
                'currency': 'USD',
            }),
            content_type='application/json',
        )
        room_id = room_response.json()['room']['id']

        response = self.client.post(
            reverse('reservation_collection'),
            data=json.dumps({
                'guest_name': 'Client Test',
                'guest_phone': '+243000000',
                'guest_email': 'client@test.com',
                'room_id': room_id,
                'arrival_date': '2026-08-20',
                'departure_date': '2026-08-22',
                'deposit': '50',
                'source': 'walk_in',
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201)
        reservation_id = response.json()['reservation']['id']
        self.assertEqual(response.json()['reservation']['status'], 'confirmed')

        check_in = self.client.post(
            reverse('reservation_status', kwargs={'reservation_id': reservation_id}),
            data=json.dumps({'action': 'check_in'}),
            content_type='application/json',
        )

        self.assertEqual(check_in.status_code, 200)
        self.assertEqual(check_in.json()['reservation']['status'], 'checked_in')
        self.assertEqual(Room.objects.get(id=room_id).status, 'occupied')

        check_out = self.client.post(
            reverse('reservation_status', kwargs={'reservation_id': reservation_id}),
            data=json.dumps({'action': 'check_out'}),
            content_type='application/json',
        )

        self.assertEqual(check_out.status_code, 200)
        self.assertEqual(check_out.json()['reservation']['status'], 'checked_out')
        room = Room.objects.get(id=room_id)
        self.assertEqual(room.status, 'cleaning')
        self.assertEqual(room.housekeeping_status, 'dirty')

    def test_reception_can_manage_folio_and_rfid_card(self):
        self.register_hotel('Hotel Folio', 'manager@folio.test')
        room_response = self.client.post(
            reverse('room_collection'),
            data=json.dumps({
                'number': '301',
                'category': 'Suite',
                'nightly_rate': '200',
                'currency': 'USD',
            }),
            content_type='application/json',
        )
        reservation_response = self.client.post(
            reverse('reservation_collection'),
            data=json.dumps({
                'guest_name': 'Folio Client',
                'room_id': room_response.json()['room']['id'],
                'arrival_date': '2026-08-20',
                'departure_date': '2026-08-22',
                'deposit': '100',
            }),
            content_type='application/json',
        )
        reservation_id = reservation_response.json()['reservation']['id']

        folio_response = self.client.post(
            reverse('folio_charge_collection', kwargs={'reservation_id': reservation_id}),
            data=json.dumps({
                'service': 'restaurant',
                'description': 'Diner',
                'amount': '35',
            }),
            content_type='application/json',
        )

        self.assertEqual(folio_response.status_code, 201)
        self.assertEqual(folio_response.json()['reservation']['folio']['gross_total'], 504.6)
        self.assertEqual(folio_response.json()['reservation']['folio']['balance'], 404.6)

        self.client.post(
            reverse('reservation_status', kwargs={'reservation_id': reservation_id}),
            data=json.dumps({'action': 'check_in'}),
            content_type='application/json',
        )
        card_response = self.client.post(
            reverse('key_card_collection', kwargs={'reservation_id': reservation_id}),
            data=json.dumps({'card_uid': 'CARD-301'}),
            content_type='application/json',
        )

        self.assertEqual(card_response.status_code, 201)
        card_id = card_response.json()['card_id']
        self.assertEqual(KeyCard.objects.get(id=card_id).status, 'active')

        disable_response = self.client.post(reverse('key_card_disable', kwargs={'card_id': card_id}))

        self.assertEqual(disable_response.status_code, 200)
        self.assertEqual(KeyCard.objects.get(id=card_id).status, 'disabled')

    def test_server_cannot_create_reservation(self):
        self.register_hotel('Hotel POS Role', 'manager@pos-role.test')
        self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Server Role',
                'email': 'server@pos-role.test',
                'password': 'password123',
                'role': StaffMember.Role.SERVER,
            }),
            content_type='application/json',
        )
        self.client.post(
            reverse('login_staff'),
            data=json.dumps({'email': 'server@pos-role.test', 'password': 'password123'}),
            content_type='application/json',
        )

        response = self.client.get(reverse('reservation_collection'))

        self.assertEqual(response.status_code, 403)

    def test_manager_creates_pos_table_and_server_cannot_create_it(self):
        self.register_hotel('Hotel POS Table RBAC', 'manager@pos-table-rbac.test')
        self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Table Manager',
                'email': 'manager-table@pos-table-rbac.test',
                'password': 'password123',
                'role': StaffMember.Role.MANAGER,
            }),
            content_type='application/json',
        )
        self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Table Server',
                'email': 'server-table@pos-table-rbac.test',
                'password': 'password123',
                'role': StaffMember.Role.SERVER,
            }),
            content_type='application/json',
        )

        self.client = self.client_class()
        self.client.post(
            reverse('login_staff'),
            data=json.dumps({
                'identifier': 'manager-table@pos-table-rbac.test',
                'hotel_slug': 'hotelpostablerbac',
                'password': 'password123',
            }),
            content_type='application/json',
        )
        manager_response = self.client.post(
            reverse('pos_table_collection'),
            data=json.dumps({
                'name': 'Table 12',
                'area': 'Restaurant',
                'seats': '4',
            }),
            content_type='application/json',
        )
        self.assertEqual(manager_response.status_code, 201)
        self.assertEqual(PosTable.objects.filter(name='Table 12').count(), 1)

        self.client = self.client_class()
        self.client.post(
            reverse('login_staff'),
            data=json.dumps({
                'identifier': 'server-table@pos-table-rbac.test',
                'hotel_slug': 'hotelpostablerbac',
                'password': 'password123',
            }),
            content_type='application/json',
        )
        server_response = self.client.post(
            reverse('pos_table_collection'),
            data=json.dumps({
                'name': 'Table 13',
                'area': 'Restaurant',
                'seats': '2',
            }),
            content_type='application/json',
        )
        self.assertEqual(server_response.status_code, 403)
        self.assertEqual(PosTable.objects.filter(name='Table 13').count(), 0)

    def test_server_can_create_paid_pos_order_and_stock_is_decremented(self):
        self.register_hotel('Hotel POS Paid', 'manager@pos-paid.test')
        product_id = self.client.post(
            reverse('stock_product_collection'),
            data=json.dumps({
                'name': 'Eau minerale',
                'zone': 'bar',
                'unit': 'bouteille',
                'quantity': '10',
                'min_threshold': '2',
                'unit_cost': '2.50',
                'currency': 'USD',
            }),
            content_type='application/json',
        ).json()['product']['id']
        self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Bar Cashier',
                'email': 'bar@pos-paid.test',
                'password': 'password123',
                'role': StaffMember.Role.SERVER,
            }),
            content_type='application/json',
        )
        self.client = self.client_class()
        self.client.post(
            reverse('login_staff'),
            data=json.dumps({
                'identifier': 'bar@pos-paid.test',
                'hotel_slug': 'hotelpospaid',
                'password': 'password123',
            }),
            content_type='application/json',
        )

        response = self.client.post(
            reverse('pos_order_collection'),
            data=json.dumps({
                'service': 'bar',
                'customer_type': 'external',
                'payment_method': 'cash',
                'items': [{'product_id': product_id, 'quantity': '2'}],
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['order']['status'], 'paid')
        self.assertEqual(response.json()['order']['total_amount'], 5.0)
        self.assertEqual(StockProduct.objects.get(id=product_id).quantity, 8)
        self.assertEqual(PosOrder.objects.count(), 1)

    def test_server_can_transfer_pos_order_to_checked_in_room_folio(self):
        self.register_hotel('Hotel POS Room', 'manager@pos-room.test')
        product_id = self.client.post(
            reverse('stock_product_collection'),
            data=json.dumps({
                'name': 'Bouteille de vin',
                'zone': 'bar',
                'unit': 'bouteille',
                'quantity': '5',
                'min_threshold': '1',
                'unit_cost': '20',
                'currency': 'USD',
            }),
            content_type='application/json',
        ).json()['product']['id']
        room_id = self.client.post(
            reverse('room_collection'),
            data=json.dumps({'number': '901', 'category': 'Standard', 'nightly_rate': '100', 'currency': 'USD'}),
            content_type='application/json',
        ).json()['room']['id']
        reservation_id = self.client.post(
            reverse('reservation_collection'),
            data=json.dumps({
                'guest_name': 'Client Room Charge',
                'room_id': room_id,
                'arrival_date': '2026-08-20',
                'departure_date': '2026-08-22',
            }),
            content_type='application/json',
        ).json()['reservation']['id']
        self.client.post(
            reverse('reservation_status', kwargs={'reservation_id': reservation_id}),
            data=json.dumps({'action': 'check_in'}),
            content_type='application/json',
        )
        self.client.post(
            reverse('staff_collection'),
            data=json.dumps({
                'name': 'Server Room',
                'email': 'server@pos-room.test',
                'password': 'password123',
                'role': StaffMember.Role.SERVER,
            }),
            content_type='application/json',
        )
        self.client = self.client_class()
        self.client.post(
            reverse('login_staff'),
            data=json.dumps({
                'identifier': 'server@pos-room.test',
                'hotel_slug': 'hotelposroom',
                'password': 'password123',
            }),
            content_type='application/json',
        )

        response = self.client.post(
            reverse('pos_order_collection'),
            data=json.dumps({
                'service': 'bar',
                'payment_method': 'room_charge',
                'reservation_id': reservation_id,
                'items': [{'product_id': product_id, 'quantity': '1'}],
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['order']['status'], 'room_charged')
        self.assertEqual(response.json()['order']['room']['number'], '901')
        self.assertEqual(FolioCharge.objects.filter(reservation_id=reservation_id, service='bar').count(), 1)
        self.assertEqual(StockProduct.objects.get(id=product_id).quantity, 4)

    def test_server_never_sees_nor_creates_restaurant_orders(self):
        self.register_hotel('Hotel Bar Only', 'manager@bar-only.test')
        for name, zone in [('Poulet mayo', 'restaurant'), ('Primus', 'bar')]:
            self.client.post(
                reverse('stock_product_collection'),
                data=json.dumps({'name': name, 'zone': zone, 'unit': 'piece', 'quantity': '5', 'min_threshold': '1', 'unit_cost': '5', 'currency': 'USD'}),
                content_type='application/json',
            )
        restaurant_product = StockProduct.objects.get(name='Poulet mayo')
        manager_order = self.client.post(
            reverse('pos_order_collection'),
            data=json.dumps({'service': 'restaurant', 'items': [{'product_id': restaurant_product.id, 'quantity': '1'}]}),
            content_type='application/json',
        )
        self.assertEqual(manager_order.status_code, 201)
        self.client.post(
            reverse('staff_collection'),
            data=json.dumps({'name': 'Barman', 'email': 'barman@bar-only.test', 'password': 'password123', 'role': StaffMember.Role.SERVER}),
            content_type='application/json',
        )
        self.client = self.client_class()
        self.client.post(
            reverse('login_staff'),
            data=json.dumps({'identifier': 'barman@bar-only.test', 'hotel_slug': 'hotelbaronly', 'password': 'password123'}),
            content_type='application/json',
        )
        listing = self.client.get(reverse('pos_order_collection')).json()
        self.assertFalse([order for order in listing['orders'] if order['service'] == 'restaurant'])
        self.assertEqual({product['zone'] for product in listing['products']}, {'bar'})
        refused = self.client.post(
            reverse('pos_order_collection'),
            data=json.dumps({'service': 'restaurant', 'items': [{'product_id': restaurant_product.id, 'quantity': '1'}]}),
            content_type='application/json',
        )
        self.assertEqual(refused.status_code, 403)
        detail = self.client.patch(
            reverse('pos_order_detail', args=[manager_order.json()['order']['id']]),
            data=json.dumps({'action': 'status', 'status': 'ready'}),
            content_type='application/json',
        )
        self.assertEqual(detail.status_code, 403)

    def test_reception_can_update_reservation_and_prevent_overlap(self):
        self.register_hotel('Hotel Edit Stay', 'manager@edit-stay.test')
        room_one = self.client.post(
            reverse('room_collection'),
            data=json.dumps({'number': '401', 'category': 'Standard', 'nightly_rate': '100', 'currency': 'USD'}),
            content_type='application/json',
        ).json()['room']['id']
        room_two = self.client.post(
            reverse('room_collection'),
            data=json.dumps({'number': '402', 'category': 'Standard', 'nightly_rate': '100', 'currency': 'USD'}),
            content_type='application/json',
        ).json()['room']['id']
        first = self.client.post(
            reverse('reservation_collection'),
            data=json.dumps({
                'guest_name': 'First Client',
                'room_id': room_one,
                'arrival_date': '2026-08-20',
                'departure_date': '2026-08-22',
            }),
            content_type='application/json',
        ).json()['reservation']['id']

        update = self.client.patch(
            reverse('reservation_detail', kwargs={'reservation_id': first}),
            data=json.dumps({
                'guest_name': 'First Client Updated',
                'room_id': room_two,
                'arrival_date': '2026-08-21',
                'departure_date': '2026-08-24',
                'negotiated_rate': '90',
                'discount': '10',
                'deposit': '50',
                'source': 'phone',
            }),
            content_type='application/json',
        )

        self.assertEqual(update.status_code, 200)
        self.assertEqual(update.json()['reservation']['guest']['name'], 'First Client Updated')
        self.assertEqual(update.json()['reservation']['room']['number'], '402')
        self.assertEqual(update.json()['reservation']['nights'], 3)
        self.assertEqual(update.json()['reservation']['deposit'], 50.0)

        overlap = self.client.post(
            reverse('reservation_collection'),
            data=json.dumps({
                'guest_name': 'Overlap Client',
                'room_id': room_two,
                'arrival_date': '2026-08-22',
                'departure_date': '2026-08-23',
            }),
            content_type='application/json',
        )

        self.assertEqual(overlap.status_code, 409)

    def test_changing_checked_in_room_updates_room_planning_statuses(self):
        self.register_hotel('Hotel Room Move', 'manager@room-move.test')
        room_one = self.client.post(
            reverse('room_collection'),
            data=json.dumps({'number': '601', 'category': 'Standard', 'nightly_rate': '100', 'currency': 'USD'}),
            content_type='application/json',
        ).json()['room']['id']
        room_two = self.client.post(
            reverse('room_collection'),
            data=json.dumps({'number': '602', 'category': 'Standard', 'nightly_rate': '100', 'currency': 'USD'}),
            content_type='application/json',
        ).json()['room']['id']
        reservation_id = self.client.post(
            reverse('reservation_collection'),
            data=json.dumps({
                'guest_name': 'Moving Client',
                'room_id': room_one,
                'arrival_date': '2026-08-20',
                'departure_date': '2026-08-22',
            }),
            content_type='application/json',
        ).json()['reservation']['id']
        self.client.post(
            reverse('reservation_status', kwargs={'reservation_id': reservation_id}),
            data=json.dumps({'action': 'check_in'}),
            content_type='application/json',
        )

        response = self.client.patch(
            reverse('reservation_detail', kwargs={'reservation_id': reservation_id}),
            data=json.dumps({
                'guest_name': 'Moving Client',
                'room_id': room_two,
                'arrival_date': '2026-08-20',
                'departure_date': '2026-08-22',
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(Room.objects.get(id=room_one).status, 'cleaning')
        self.assertEqual(Room.objects.get(id=room_one).housekeeping_status, 'dirty')
        self.assertEqual(Room.objects.get(id=room_two).status, 'occupied')

    def test_channel_manager_sync_creates_local_log(self):
        self.register_hotel('Hotel Channel', 'manager@channel.test')
        self.client.post(
            reverse('room_collection'),
            data=json.dumps({'number': '501', 'category': 'Standard', 'nightly_rate': '100', 'currency': 'USD'}),
            content_type='application/json',
        )

        response = self.client.post(reverse('channel_manager_sync'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['sync']['available_rooms'], 1)
        self.assertEqual(response.json()['sync']['published_rates'], 1)
        self.assertIsNotNone(response.json()['sync']['last_sync'])

    def test_public_site_requires_public_checkbox(self):
        self.register_hotel('Private Hotel', 'manager@private.test')
        response = self.client.get(reverse('public_establishment_site', kwargs={'slug': 'privatehotel'}))

        self.assertEqual(response.status_code, 404)

    def test_public_site_returns_hotel_data_when_enabled(self):
        self.register_hotel('Public Hotel', 'manager@public.test', is_public=True)
        response = self.client.get(reverse('public_establishment_site', kwargs={'slug': 'publichotel'}))

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['name'], 'Public Hotel')
        self.assertEqual(payload['room_stats']['total'], 0)
        self.assertEqual(len(payload['categories']), 0)

    def test_public_client_can_send_reservation_request(self):
        self.register_hotel('Public Request Hotel', 'manager@public-request.test', is_public=True)
        self.client.post(
            reverse('room_collection'),
            data=json.dumps({'number': '101', 'category': 'Standard', 'nightly_rate': '90', 'currency': 'USD'}),
            content_type='application/json',
        )
        category_id = Establishment.objects.get(slug='publicrequesthotel').room_categories.get(name='Standard').id
        self.client = self.client_class()

        response = self.client.post(
            reverse('public_establishment_site', kwargs={'slug': 'publicrequesthotel'}),
            data=json.dumps({
                'guest_name': 'Client Public',
                'guest_phone': '+243000001',
                'guest_email': 'client-public@test.com',
                'category_id': category_id,
                'arrival_date': '2026-08-21',
                'departure_date': '2026-08-23',
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 201)
        reservation = Establishment.objects.get(slug='publicrequesthotel').reservations.get()
        self.assertEqual(reservation.status, 'pending')
        self.assertEqual(reservation.source, 'website')
        self.assertEqual(reservation.room.number, '101')


class PlatformConsoleTests(TestCase):
    """Console du super-administrateur de la plateforme (/plateforme cote frontend)."""

    def setUp(self):
        from django.contrib.auth.models import User
        User.objects.create_superuser('plateforme', 'admin@digit.test', 'motdepasse123')
        self.client.post(
            reverse('register_establishment'),
            data=json.dumps({
                'name': 'Hotel Console',
                'city': 'Goma',
                'manager_name': 'Bea Manager',
                'manager_email': 'bea@hotel.test',
                'password': 'password123',
            }),
            content_type='application/json',
        )
        self.client.logout()

    def platform_token(self):
        response = self.client.post(
            reverse('platform_login'),
            data=json.dumps({'identifier': 'plateforme', 'password': 'motdepasse123'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 200)
        return response.json()['token']

    def test_platform_requires_superuser_token(self):
        self.assertEqual(self.client.get(reverse('platform_overview')).status_code, 401)
        refused = self.client.post(
            reverse('platform_login'),
            data=json.dumps({'identifier': 'bea@hotel.test', 'password': 'password123'}),
            content_type='application/json',
        )
        self.assertIn(refused.status_code, {401, 403})

    def test_platform_never_receives_hotel_business_data(self):
        """La console du SaaS ne voit ni chiffre d'affaires, ni clients, ni reservations, ni occupation."""
        establishment = Establishment.objects.get(slug='hotelconsole')
        category = RoomCategory.objects.create(establishment=establishment, name='Standard', nightly_rate=50)
        Room.objects.create(establishment=establishment, category=category, number='101')
        login = self.client_class().post(
            reverse('login_staff'),
            data=json.dumps({'identifier': 'bea@hotel.test', 'password': 'password123', 'hotel_slug': 'hotelconsole'}),
            content_type='application/json',
        )
        self.assertEqual(login.status_code, 200)

        token = self.platform_token()
        data = self.client.get(reverse('platform_overview'), HTTP_X_PLATFORM_TOKEN=token).json()
        for key in ['revenue_by_currency', 'in_house', 'arrivals_today', 'occupancy_rate', 'occupied_rooms']:
            self.assertNotIn(key, data['totals'])
        hotel = data['establishments'][0]
        for key in ['revenue', 'reservations']:
            self.assertNotIn(key, hotel)
        self.assertEqual(hotel['rooms'], {'total': 1})

        # Indicateurs utiles au SaaS : utilisation recente et mise en route.
        self.assertTrue(hotel['active_recently'])
        self.assertGreaterEqual(hotel['active_users'], 1)
        self.assertTrue(hotel['setup']['manager'])
        self.assertTrue(hotel['setup']['rooms'])
        self.assertFalse(hotel['setup']['team'])
        self.assertFalse(hotel['setup_complete'])
        self.assertEqual(data['totals']['active_recently'], 1)
        self.assertEqual(data['totals']['setup_incomplete'], 1)

    # --- Facturation des abonnements -------------------------------------------------------

    def create_plan(self, token, name='Pro', price='49'):
        response = self.client.post(
            reverse('platform_plan_collection'),
            data=json.dumps({'name': name, 'monthly_price': price, 'currency': 'usd'}),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        )
        self.assertEqual(response.status_code, 201)
        return response.json()['plan']

    def record_payment(self, token, slug, **extra):
        body = {'amount': '49', 'method': 'mobile_money', 'months': 1, 'reference': 'MP-123'}
        body.update(extra)
        return self.client.post(
            reverse('platform_establishment_payments', args=[slug]),
            data=json.dumps(body),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        )

    def staff_login(self):
        return self.client_class().post(
            reverse('login_staff'),
            data=json.dumps({'identifier': 'bea@hotel.test', 'password': 'password123', 'hotel_slug': 'hotelconsole'}),
            content_type='application/json',
        )

    def test_payment_extends_due_date_and_issues_receipt(self):
        from datetime import timedelta
        from django.utils import timezone
        from .views import _add_months

        token = self.platform_token()
        plan = self.create_plan(token)
        self.assertEqual(plan['currency'], 'USD')
        patched = self.client.patch(
            reverse('platform_establishment_detail', args=['hotelconsole']),
            data=json.dumps({'plan_id': plan['id']}),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        )
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(patched.json()['establishment']['billing']['plan']['name'], 'Pro')

        today = timezone.localdate()
        response = self.record_payment(token, 'hotelconsole', months=2)
        self.assertEqual(response.status_code, 201)
        payment = response.json()['payment']
        self.assertTrue(payment['receipt_number'].startswith(f'DH-{today.year}-'))
        self.assertEqual(payment['period_start'], today.isoformat())
        expected_end = _add_months(today, 2) - timedelta(days=1)
        self.assertEqual(payment['period_end'], expected_end.isoformat())
        self.assertEqual(response.json()['establishment']['billing']['paid_until'], expected_end.isoformat())

        # Un second paiement continue a la suite du premier.
        second = self.record_payment(token, 'hotelconsole').json()['payment']
        self.assertEqual(second['period_start'], (expected_end + timedelta(days=1)).isoformat())

        listing = self.client.get(reverse('platform_establishment_payments', args=['hotelconsole']), HTTP_X_PLATFORM_TOKEN=token)
        self.assertEqual(len(listing.json()['payments']), 2)
        overview = self.client.get(reverse('platform_overview'), HTTP_X_PLATFORM_TOKEN=token).json()
        self.assertEqual(overview['billing']['collected_this_month'], {'USD': 98.0})
        self.assertEqual(overview['billing']['mrr'], {'USD': 49.0})

        for body in [{'amount': '0'}, {'method': 'cheque'}, {'months': 0}]:
            self.assertEqual(self.record_payment(token, 'hotelconsole', **body).status_code, 400, body)

    def test_fixed_price_plan_and_custom_amount_payment(self):
        from datetime import timedelta
        from django.utils import timezone
        from .views import _add_months

        token = self.platform_token()
        response = self.client.post(
            reverse('platform_plan_collection'),
            data=json.dumps({'name': 'Annuel', 'billing_type': 'fixed', 'price': '200', 'duration_months': 12, 'currency': 'USD'}),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        )
        self.assertEqual(response.status_code, 201)
        plan = response.json()['plan']
        self.assertEqual(plan['billing_type'], 'fixed')
        self.assertEqual(plan['price'], 200.0)
        self.assertEqual(plan['duration_months'], 12)
        self.assertEqual(plan['monthly_price'], 16.67)

        self.client.patch(
            reverse('platform_establishment_detail', args=['hotelconsole']),
            data=json.dumps({'plan_id': plan['id']}),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        )
        today = timezone.localdate()
        payment = self.record_payment(token, 'hotelconsole', amount='200', months=12).json()['payment']
        self.assertEqual(payment['period_end'], (_add_months(today, 12) - timedelta(days=1)).isoformat())
        overview = self.client.get(reverse('platform_overview'), HTTP_X_PLATFORM_TOKEN=token).json()
        self.assertEqual(overview['billing']['mrr'], {'USD': 16.67})

        # Montant fixe negocie, independant du prix de la formule.
        custom = self.record_payment(token, 'hotelconsole', amount='150', months=6).json()['payment']
        self.assertEqual(custom['amount'], 150.0)
        self.assertEqual(custom['months'], 6)

        invalid = self.client.post(
            reverse('platform_plan_collection'),
            data=json.dumps({'name': 'X', 'billing_type': 'abonnement', 'price': '10'}),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        )
        self.assertEqual(invalid.status_code, 400)

    def test_lifetime_license_is_paid_once_and_never_expires(self):
        from datetime import timedelta
        from django.utils import timezone

        token = self.platform_token()
        plan = self.client.post(
            reverse('platform_plan_collection'),
            data=json.dumps({'name': 'Licence', 'billing_type': 'lifetime', 'price': '900', 'currency': 'USD'}),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        ).json()['plan']
        self.assertEqual(plan['billing_type'], 'lifetime')
        self.assertEqual(plan['monthly_price'], 0.0)
        self.client.patch(
            reverse('platform_establishment_detail', args=['hotelconsole']),
            data=json.dumps({'plan_id': plan['id']}),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        )
        response = self.record_payment(token, 'hotelconsole', amount='900', months=None, lifetime=True)
        self.assertEqual(response.status_code, 201)
        payment = response.json()['payment']
        self.assertTrue(payment['is_lifetime'])
        self.assertIsNone(payment['period_end'])
        billing = response.json()['establishment']['billing']
        self.assertTrue(billing['lifetime'])
        self.assertEqual(billing['state'], 'lifetime')
        self.assertIsNone(billing['due_date'])

        # Meme avec une ancienne echeance, une licence a vie n'est jamais suspendue ni avertie.
        establishment = Establishment.objects.get(slug='hotelconsole')
        establishment.paid_until = timezone.localdate() - timedelta(days=60)
        establishment.save()
        login = self.staff_login()
        self.assertEqual(login.status_code, 200)
        self.assertIsNone(login.json()['billing_notice'])
        overview = self.client.get(reverse('platform_overview'), HTTP_X_PLATFORM_TOKEN=token).json()
        self.assertEqual(overview['billing']['lifetime'], 1)
        self.assertEqual(overview['billing']['mrr'], {})

        # Montant fixe « a vie » sans formule.
        other = self.client.patch(
            reverse('platform_establishment_detail', args=['hotelconsole']),
            data=json.dumps({'plan_id': None, 'lifetime_license': False, 'paid_until': None}),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        )
        self.assertEqual(other.status_code, 200)
        self.assertFalse(other.json()['establishment']['billing']['lifetime'])
        custom = self.record_payment(token, 'hotelconsole', amount='700', lifetime=True)
        self.assertEqual(custom.status_code, 201)
        self.assertTrue(custom.json()['establishment']['billing']['lifetime'])

    def test_lifetime_hotel_is_never_suspended_nor_paid_twice(self):
        token = self.platform_token()
        detail = reverse('platform_establishment_detail', args=['hotelconsole'])
        first = self.record_payment(token, 'hotelconsole', amount='700', lifetime=True)
        self.assertEqual(first.status_code, 201)
        receipt = first.json()['payment']['receipt_number']

        # Plus de second paiement : la licence a vie est deja reglee.
        again = self.record_payment(token, 'hotelconsole', amount='49', months=1)
        self.assertEqual(again.status_code, 409)
        self.assertIn(receipt, again.json()['error'])
        from .models import SubscriptionPayment
        self.assertEqual(SubscriptionPayment.objects.filter(establishment__slug='hotelconsole').count(), 1)

        # Jamais de suspension manuelle.
        refused = self.client.patch(
            detail,
            data=json.dumps({'subscription_status': 'suspended'}),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        )
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(Establishment.objects.get(slug='hotelconsole').subscription_status, 'active')

        # Une licence a vie accordee a un hotel suspendu le reactive d'office.
        Establishment.objects.filter(slug='hotelconsole').update(lifetime_license=False, subscription_status='suspended')
        granted = self.client.patch(
            detail,
            data=json.dumps({'lifetime_license': True}),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        )
        self.assertEqual(granted.status_code, 200, granted.content)
        self.assertEqual(granted.json()['establishment']['subscription_status'], 'active')
        self.assertIsNone(granted.json()['establishment']['billing']['next_period_start'])

    def test_monthly_billing_exposes_next_period_start(self):
        from datetime import date, timedelta
        from django.utils import timezone

        token = self.platform_token()
        paid = self.record_payment(token, 'hotelconsole', amount='49', months=1).json()
        period_end = paid['payment']['period_end']
        self.assertEqual(
            paid['establishment']['billing']['next_period_start'],
            (date.fromisoformat(period_end) + timedelta(days=1)).isoformat(),
        )
        self.assertLessEqual(timezone.localdate(), date.fromisoformat(period_end))

    def test_platform_settings_edit_receipt_header(self):
        token = self.platform_token()
        url = reverse('platform_settings')
        self.assertEqual(self.client.get(url).status_code, 401)
        initial = self.client.get(url, HTTP_X_PLATFORM_TOKEN=token).json()['settings']
        self.assertEqual(initial['company_name'], 'Digit.Hotels')
        saved = self.client.patch(
            url,
            data=json.dumps({'company_name': 'Chrismaz SARL', 'phone': '+243 900 000 000', 'legal_ids': 'RCCM CD/GOM/123', 'receipt_footer': 'Merci !'}),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        )
        self.assertEqual(saved.status_code, 200, saved.content)
        self.assertEqual(saved.json()['settings']['company_name'], 'Chrismaz SARL')
        self.assertEqual(saved.json()['settings']['updated_by'], 'plateforme')
        overview = self.client.get(reverse('platform_overview'), HTTP_X_PLATFORM_TOKEN=token).json()
        self.assertEqual(overview['receipt_settings']['legal_ids'], 'RCCM CD/GOM/123')
        empty_name = self.client.patch(
            url, data=json.dumps({'company_name': '  '}), content_type='application/json', HTTP_X_PLATFORM_TOKEN=token,
        )
        self.assertEqual(empty_name.status_code, 400)
        bad_mail = self.client.patch(
            url, data=json.dumps({'email': 'pas-un-mail'}), content_type='application/json', HTTP_X_PLATFORM_TOKEN=token,
        )
        self.assertEqual(bad_mail.status_code, 400)

    def test_plan_amount_is_computed_by_server_and_period_report_is_exact(self):
        from datetime import timedelta
        from django.utils import timezone

        token = self.platform_token()
        plan = self.create_plan(token, name='Essentiel', price='19.99')
        self.client.patch(
            reverse('platform_establishment_detail', args=['hotelconsole']),
            data=json.dumps({'plan_id': plan['id']}),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        )
        # Mode « selon la formule » : le montant envoye par le navigateur est ignore.
        paid = self.record_payment(token, 'hotelconsole', pricing='plan', months=3, amount='1').json()['payment']
        self.assertEqual(paid['amount'], 59.97)
        self.assertEqual(paid['currency'], 'USD')
        # Montant fixe dans une autre devise.
        self.record_payment(token, 'hotelconsole', pricing='custom', amount='10000', currency='CDF', months=1)
        # 0,1 + 0,2 : aucune erreur d'arrondi sur les totaux.
        self.record_payment(token, 'hotelconsole', pricing='custom', amount='0.10', months=1)
        self.record_payment(token, 'hotelconsole', pricing='custom', amount='0.20', months=1)

        today = timezone.localdate()
        url = reverse('platform_payment_collection')
        report = self.client.get(
            url,
            {'from': (today - timedelta(days=6)).isoformat(), 'to': today.isoformat(), 'group': 'day'},
            HTTP_X_PLATFORM_TOKEN=token,
        ).json()
        self.assertEqual(report['summary']['count'], 4)
        self.assertEqual(report['summary']['amounts'], {'CDF': 10000.0, 'USD': 60.27})
        self.assertEqual(len(report['summary']['series']), 7)
        self.assertEqual(report['summary']['series'][-1]['count'], 4)
        self.assertEqual(report['summary']['by_method'][0]['label'], 'Mobile Money')

        past = self.client.get(url, {'from': '2020-01-01', 'to': '2020-12-31', 'group': 'month'}, HTTP_X_PLATFORM_TOKEN=token).json()
        self.assertEqual(past['summary']['count'], 0)
        self.assertEqual(len(past['summary']['series']), 12)
        self.assertEqual(self.client.get(url, {'from': '2026-02-01', 'to': '2026-01-01'}, HTTP_X_PLATFORM_TOKEN=token).status_code, 400)

    def test_trial_payment_starts_after_trial_and_activates_hotel(self):
        from datetime import timedelta
        from django.utils import timezone

        token = self.platform_token()
        created = self.client.post(
            reverse('platform_establishment_collection'),
            data=json.dumps({
                'name': 'Hotel Essai',
                'subscription_status': 'trial',
                'trial_days': 14,
                'manager_name': 'Eva Essai',
                'manager_email': 'eva@essai.test',
                'password': 'password123',
            }),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        ).json()['establishment']
        trial_end = timezone.localdate() + timedelta(days=13)
        self.assertEqual(created['billing']['trial_ends_at'], trial_end.isoformat())

        response = self.record_payment(token, created['slug'])
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['payment']['period_start'], (trial_end + timedelta(days=1)).isoformat())
        self.assertEqual(response.json()['establishment']['subscription_status'], 'active')

    def test_overdue_hotel_is_suspended_then_reactivated_by_payment(self):
        from datetime import timedelta
        from django.utils import timezone

        establishment = Establishment.objects.get(slug='hotelconsole')
        today = timezone.localdate()

        # Dans le delai de grace : acces maintenu, le Manager est averti.
        establishment.paid_until = today - timedelta(days=2)
        establishment.save()
        login = self.staff_login()
        self.assertEqual(login.status_code, 200)
        self.assertEqual(login.json()['billing_notice']['level'], 'danger')

        # Echeance a venir : simple avertissement.
        establishment.paid_until = today + timedelta(days=3)
        establishment.save()
        self.assertEqual(self.staff_login().json()['billing_notice']['level'], 'warning')
        establishment.paid_until = today + timedelta(days=30)
        establishment.save()
        self.assertIsNone(self.staff_login().json()['billing_notice'])

        # Delai de grace depasse : suspension automatique.
        establishment.paid_until = today - timedelta(days=8)
        establishment.save()
        self.assertEqual(self.staff_login().status_code, 403)
        establishment.refresh_from_db()
        self.assertEqual(establishment.subscription_status, 'suspended')
        self.assertTrue(establishment.suspended_for_nonpayment)

        # La reactivation manuelle sans paiement est refusee (l'hotel serait resuspendu aussitot).
        token = self.platform_token()
        refused = self.client.patch(
            reverse('platform_establishment_detail', args=['hotelconsole']),
            data=json.dumps({'subscription_status': 'active'}),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        )
        self.assertEqual(refused.status_code, 400)

        # Un paiement reactive l'hotel suspendu faute de paiement.
        response = self.record_payment(token, 'hotelconsole')
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['payment']['period_start'], today.isoformat())
        establishment.refresh_from_db()
        self.assertEqual(establishment.subscription_status, 'active')
        self.assertFalse(establishment.suspended_for_nonpayment)
        self.assertEqual(self.staff_login().status_code, 200)

    def test_payment_does_not_lift_a_manual_suspension_unless_asked(self):
        token = self.platform_token()
        self.client.patch(
            reverse('platform_establishment_detail', args=['hotelconsole']),
            data=json.dumps({'subscription_status': 'suspended'}),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        )
        self.record_payment(token, 'hotelconsole')
        self.assertEqual(Establishment.objects.get(slug='hotelconsole').subscription_status, 'suspended')
        self.record_payment(token, 'hotelconsole', reactivate=True)
        self.assertEqual(Establishment.objects.get(slug='hotelconsole').subscription_status, 'active')

    # --- Outils de support -------------------------------------------------------------------

    def test_support_resets_manager_password_and_lists_logins(self):
        from .models import AuditLog, StaffSessionToken

        self.assertEqual(self.staff_login().status_code, 200)
        manager = StaffMember.objects.get(user__email='bea@hotel.test')
        self.assertTrue(StaffSessionToken.objects.filter(staff=manager).exists())

        token = self.platform_token()
        hotel = self.client.get(reverse('platform_overview'), HTTP_X_PLATFORM_TOKEN=token).json()['establishments'][0]
        self.assertEqual(hotel['managers'][0]['id'], manager.id)

        url = reverse('platform_reset_manager_password', args=['hotelconsole', manager.id])
        self.assertEqual(self.client.post(url, content_type='application/json').status_code, 401)
        response = self.client.post(url, data=json.dumps({}), content_type='application/json', HTTP_X_PLATFORM_TOKEN=token)
        self.assertEqual(response.status_code, 200)
        new_password = response.json()['password']
        self.assertGreaterEqual(len(new_password), 8)
        self.assertEqual(response.json()['login_path'], '/hotelconsole/admin')
        self.assertFalse(StaffSessionToken.objects.filter(staff=manager).exists())
        # Le mot de passe n'apparait jamais dans le journal.
        self.assertFalse(AuditLog.objects.filter(summary__contains=new_password).exists())

        self.assertEqual(self.staff_login().status_code, 401)
        login = self.client_class().post(
            reverse('login_staff'),
            data=json.dumps({'identifier': 'bea@hotel.test', 'password': new_password, 'hotel_slug': 'hotelconsole'}),
            content_type='application/json',
        )
        self.assertEqual(login.status_code, 200)

        logins = self.client.get(reverse('platform_establishment_logins', args=['hotelconsole']), HTTP_X_PLATFORM_TOKEN=token)
        self.assertEqual(logins.status_code, 200)
        entries = logins.json()['logins']
        self.assertGreaterEqual(len(entries), 2)
        self.assertEqual(entries[0]['action_label'], 'Connexion')
        self.assertEqual(entries[0]['email'], 'bea@hotel.test')

    def test_platform_lists_hotels_and_updates_location_and_status(self):
        token = self.platform_token()
        overview = self.client.get(reverse('platform_overview'), HTTP_X_PLATFORM_TOKEN=token)
        self.assertEqual(overview.status_code, 200)
        data = overview.json()
        self.assertEqual(data['totals']['hotels'], 1)
        hotel = data['establishments'][0]
        self.assertEqual(hotel['city'], 'Goma')
        self.assertEqual(hotel['manager']['email'], 'bea@hotel.test')

        updated = self.client.patch(
            reverse('platform_establishment_detail', args=[hotel['slug']]),
            data=json.dumps({'latitude': -1.6792, 'longitude': 29.2228, 'subscription_status': 'suspended'}),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        )
        self.assertEqual(updated.status_code, 200)
        self.assertAlmostEqual(updated.json()['establishment']['latitude'], -1.6792, places=4)

        login = self.client.post(
            reverse('login_staff'),
            data=json.dumps({'email': 'bea@hotel.test', 'password': 'password123', 'hotel_slug': hotel['slug']}),
            content_type='application/json',
        )
        self.assertEqual(login.status_code, 403)

    def test_superuser_creates_hotel_with_manager_and_sees_it_as_his(self):
        token = self.platform_token()
        response = self.client.post(
            reverse('platform_establishment_collection'),
            data=json.dumps({
                'name': 'Hotel Cree Console',
                'city': 'Kinshasa',
                'address': 'Avenue du Commerce 12',
                'subscription_status': 'trial',
                'default_currency': 'usd',
                'is_public': True,
                'manager_name': 'Carl Directeur',
                'manager_email': 'Carl@Hotel.test',
                'password': 'password123',
            }),
            content_type='application/json',
            HTTP_X_PLATFORM_TOKEN=token,
        )
        self.assertEqual(response.status_code, 201)
        payload = response.json()
        hotel = payload['establishment']
        self.assertEqual(hotel['slug'], 'hotelcreeconsole')
        self.assertEqual(hotel['subscription_status'], 'trial')
        self.assertEqual(hotel['created_by']['name'], 'plateforme')
        self.assertEqual(hotel['manager']['email'], 'carl@hotel.test')
        self.assertTrue(hotel['is_public'])

        # Le super-utilisateur n'est jamais connecte comme Manager de l'hotel cree.
        self.assertEqual(self.client.get(reverse('staff_collection')).status_code, 401)

        # Le Manager cree peut se connecter a son espace.
        login = self.client_class().post(
            reverse('login_staff'),
            data=json.dumps({'identifier': 'carl@hotel.test', 'password': 'password123', 'hotel_slug': 'hotelcreeconsole'}),
            content_type='application/json',
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(login.json()['staff']['role'], StaffMember.Role.MANAGER)

        overview = self.client.get(reverse('platform_overview'), HTTP_X_PLATFORM_TOKEN=token).json()
        self.assertEqual(overview['totals']['hotels'], 2)
        self.assertEqual(overview['totals']['created_by_me'], 1)
        by_slug = {item['slug']: item for item in overview['establishments']}
        self.assertIsNone(by_slug['hotelconsole']['created_by'])
        self.assertEqual(by_slug['hotelcreeconsole']['created_by']['id'], overview['user']['id'])

    def test_superuser_hotel_creation_validates_input_and_token(self):
        refused = self.client.post(
            reverse('platform_establishment_collection'),
            data=json.dumps({'name': 'Sans jeton', 'manager_name': 'X Y', 'manager_email': 'x@y.test', 'password': 'password123'}),
            content_type='application/json',
        )
        self.assertEqual(refused.status_code, 401)
        token = self.platform_token()
        for body in [
            {'name': '', 'manager_name': 'X Y', 'manager_email': 'x@y.test', 'password': 'password123'},
            {'name': 'Hotel', 'manager_name': 'X Y', 'manager_email': 'pas-un-email', 'password': 'password123'},
            {'name': 'Hotel', 'manager_name': 'X Y', 'manager_email': 'x@y.test', 'password': 'court'},
            {'name': 'Hotel', 'manager_name': 'X Y', 'manager_email': 'x@y.test', 'password': 'password123', 'subscription_status': 'gratuit'},
        ]:
            response = self.client.post(
                reverse('platform_establishment_collection'),
                data=json.dumps(body),
                content_type='application/json',
                HTTP_X_PLATFORM_TOKEN=token,
            )
            self.assertEqual(response.status_code, 400, body)
        self.assertEqual(Establishment.objects.count(), 1)


class RoleCompletionTests(TestCase):
    """Droits des roles : Reception, Serveur, Comptable et creation d'un second Manager."""

    def setUp(self):
        response = self.client.post(
            reverse('register_establishment'),
            data=json.dumps({
                'name': 'Hotel Roles',
                'manager_name': 'Dina Manager',
                'manager_email': 'dina@roles.test',
                'password': 'password123',
            }),
            content_type='application/json',
        )
        self.manager_token = response.json()['token']
        establishment = Establishment.objects.get(slug='hotelroles')
        category = RoomCategory.objects.create(establishment=establishment, name='Standard', nightly_rate=50)
        self.room = Room.objects.create(establishment=establishment, category=category, number='101')

    def create_staff(self, role, email):
        response = self.client.post(
            reverse('staff_collection'),
            data=json.dumps({'name': f'{role} test', 'email': email, 'password': 'password123', 'role': role}),
            content_type='application/json',
            HTTP_X_STAFF_TOKEN=self.manager_token,
        )
        self.assertEqual(response.status_code, 201)
        login = self.client_class().post(
            reverse('login_staff'),
            data=json.dumps({'identifier': email, 'password': 'password123', 'hotel_slug': 'hotelroles'}),
            content_type='application/json',
        )
        self.assertEqual(login.status_code, 200)
        return login.json()['staff'], login.json()['token']

    def get(self, name, token, *args):
        return self.client_class().get(reverse(name, args=args), HTTP_X_STAFF_TOKEN=token)

    def test_receptionist_modules_match_menu(self):
        staff, token = self.create_staff(StaffMember.Role.RECEPTIONIST, 'rec@roles.test')
        self.assertEqual(
            staff['modules'],
            ['Reception', 'CheckInOut', 'Reservations', 'Caisse', 'POS', 'Clients', 'Housekeeping', 'Validations'],
        )
        self.assertEqual(self.get('pos_order_collection', token).status_code, 200)
        self.assertEqual(self.get('manager_approval_collection', token).status_code, 200)
        self.assertEqual(self.get('housekeeping_assignment_collection', token).status_code, 200)

    def test_receptionist_housekeeping_is_read_only(self):
        _, token = self.create_staff(StaffMember.Role.RECEPTIONIST, 'rec2@roles.test')
        response = self.client_class().patch(
            reverse('room_housekeeping_status', args=[self.room.id]),
            data=json.dumps({'action': 'mark_clean'}),
            content_type='application/json',
            HTTP_X_STAFF_TOKEN=token,
        )
        self.assertEqual(response.status_code, 403)
        self.room.refresh_from_db()
        self.assertNotEqual(self.room.housekeeping_status, Room.HousekeepingStatus.CLEAN)

    def test_server_only_has_pos_and_no_client_files(self):
        staff, token = self.create_staff(StaffMember.Role.SERVER, 'server@roles.test')
        self.assertEqual(staff['modules'], ['POS'])
        self.assertEqual(self.get('pos_order_collection', token).status_code, 200)
        self.assertEqual(self.get('reservation_collection', token).status_code, 403)

    def test_accountant_has_purchases_validations_and_report_counters(self):
        staff, token = self.create_staff(StaffMember.Role.ACCOUNTANT, 'compta@roles.test')
        self.assertEqual(staff['modules'], ['Finance', 'Rapports', 'Stocks', 'Achats', 'Validations'])
        self.assertEqual(self.get('purchase_collection', token).status_code, 200)
        self.assertEqual(self.get('manager_approval_collection', token).status_code, 200)
        self.assertEqual(self.get('reservation_collection', token).status_code, 200)
        summary = self.get('management_dashboard', token).json()['summary']['reservations']
        self.assertIn('arrivals_today', summary)
        self.assertIn('departures_today', summary)

    def test_manager_can_create_another_manager(self):
        staff, token = self.create_staff(StaffMember.Role.MANAGER, 'adjoint@roles.test')
        self.assertEqual(staff['role'], StaffMember.Role.MANAGER)
        self.assertIn('Administration', staff['modules'])
        self.assertEqual(self.get('staff_collection', token).status_code, 200)
        self.assertEqual(StaffMember.objects.filter(role=StaffMember.Role.MANAGER).count(), 2)


class CommonLoginPageTests(TestCase):
    """Page de connexion commune "/" : connexion sans adresse d'hotel, puis reprise de session."""

    def register(self, name, email, password='password123'):
        return self.client_class().post(
            reverse('register_establishment'),
            data=json.dumps({'name': name, 'manager_name': 'Eve Manager', 'manager_email': email, 'password': password}),
            content_type='application/json',
        )

    def login(self, **body):
        return self.client_class().post(reverse('login_staff'), data=json.dumps(body), content_type='application/json')

    def test_login_without_hotel_finds_the_hotel_and_session_can_be_resumed(self):
        self.register('Hotel Unique', 'eve@unique.test')
        response = self.login(identifier='eve@unique.test', password='password123')
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload['staff']['establishment']['slug'], 'hotelunique')

        me = self.client_class().get(reverse('current_staff_session'), HTTP_X_STAFF_TOKEN=payload['token'])
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()['staff']['email'], 'eve@unique.test')
        self.assertEqual(self.client_class().get(reverse('current_staff_session')).status_code, 401)
        self.assertEqual(self.client_class().get(reverse('current_staff_session'), HTTP_X_STAFF_TOKEN='inconnu').status_code, 401)

    def test_same_account_in_two_hotels_asks_which_hotel(self):
        self.register('Hotel Nord', 'multi@hotel.test')
        self.register('Hotel Sud', 'multi@hotel.test')
        response = self.login(identifier='multi@hotel.test', password='password123')
        self.assertEqual(response.status_code, 409)
        self.assertEqual({hotel['slug'] for hotel in response.json()['hotels']}, {'hotelnord', 'hotelsud'})

        chosen = self.login(identifier='multi@hotel.test', password='password123', hotel_slug='hotelsud')
        self.assertEqual(chosen.status_code, 200)
        self.assertEqual(chosen.json()['staff']['establishment']['slug'], 'hotelsud')

    def test_wrong_password_is_refused(self):
        self.register('Hotel Mdp', 'mdp@hotel.test')
        self.assertEqual(self.login(identifier='mdp@hotel.test', password='mauvais123').status_code, 401)

    def test_unknown_user_and_wrong_password_give_the_same_message(self):
        self.register('Hotel Message', 'msg@hotel.test')
        wrong_password = self.login(identifier='msg@hotel.test', password='mauvais123', hotel_slug='hotelmessage')
        unknown_user = self.login(identifier='personne@hotel.test', password='password123', hotel_slug='hotelmessage')
        self.assertEqual(wrong_password.status_code, 401)
        self.assertEqual(unknown_user.status_code, 401)
        self.assertEqual(wrong_password.json()['error'], "Nom d'utilisateur ou mot de passe incorrect.")
        self.assertEqual(unknown_user.json()['error'], wrong_password.json()['error'])


# ---------------------------------------------------------------------------
# Temps reel (WebSocket) : hotel/consumers.py, hotel/realtime.py, hotel/signals.py
# ---------------------------------------------------------------------------
# TransactionTestCase (et non TestCase) : la diffusion part apres la validation de la transaction
# (transaction.on_commit), et le consommateur WebSocket lit la base depuis un autre fil d'execution.
from django.test import TransactionTestCase  # noqa: E402


from django.conf import settings  # noqa: E402
from unittest import skipUnless  # noqa: E402


@skipUnless(settings.REALTIME_AVAILABLE, 'Channels/Daphne non installes : pip install -r requirements.txt')
class RealtimeWebSocketTests(TransactionTestCase):
    ORIGIN = b'http://localhost:3000'

    def register(self, name, email):
        response = self.client.post(
            reverse('register_establishment'),
            data=json.dumps({'name': name, 'manager_name': 'Temps Reel', 'manager_email': email, 'password': 'password123'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 201)
        self.client.logout()
        return response.json()

    def setUp(self):
        hotel_a = self.register('Hotel Direct', 'a@direct.test')
        hotel_b = self.register('Hotel Voisin', 'b@voisin.test')
        self.slug_a, self.token_a = hotel_a['slug'], hotel_a['token']
        self.slug_b, self.token_b = hotel_b['slug'], hotel_b['token']
        self.hotel_a = Establishment.objects.get(slug=self.slug_a)
        self.hotel_b = Establishment.objects.get(slug=self.slug_b)

    def communicator(self, slug, origin=ORIGIN):
        from channels.testing import WebsocketCommunicator

        from hotel_pms.asgi import application

        headers = [(b'origin', origin)] if origin else []
        return WebsocketCommunicator(application, f'/ws/hotel/{slug}/', headers=headers)

    def run_async(self, scenario):
        from asgiref.sync import async_to_sync

        async_to_sync(scenario)()

    def test_valid_token_receives_events_of_its_hotel_only(self):
        from channels.db import database_sync_to_async

        async def scenario():
            socket = self.communicator(self.slug_a)
            connected, _ = await socket.connect()
            self.assertTrue(connected)
            await socket.send_json_to({'type': 'auth', 'token': self.token_a})
            self.assertEqual(await socket.receive_json_from(timeout=3), {'type': 'ready'})

            # Un ticket de maintenance cree dans l'hotel A declenche un evenement « maintenance ».
            await database_sync_to_async(MaintenanceTicket.objects.create)(establishment=self.hotel_a, title='Fuite douche 101')
            self.assertEqual(await socket.receive_json_from(timeout=3), {'type': 'event', 'topics': ['maintenance']})

            # Une modification dans l'hotel B n'est jamais envoyee aux onglets de l'hotel A.
            await database_sync_to_async(MaintenanceTicket.objects.create)(establishment=self.hotel_b, title='Clim 202')
            self.assertTrue(await socket.receive_nothing(timeout=0.5))

            await socket.send_json_to({'type': 'ping'})
            self.assertEqual(await socket.receive_json_from(timeout=3), {'type': 'pong'})
            await socket.disconnect()

        self.run_async(scenario)

    def test_child_models_reach_their_hotel(self):
        from channels.db import database_sync_to_async

        def create_room_and_category():
            category = RoomCategory.objects.create(establishment=self.hotel_a, name='Standard', nightly_rate=50)
            Room.objects.create(establishment=self.hotel_a, category=category, number='101')

        async def scenario():
            socket = self.communicator(self.slug_a)
            await socket.connect()
            await socket.send_json_to({'type': 'auth', 'token': self.token_a})
            await socket.receive_json_from(timeout=3)
            await database_sync_to_async(create_room_and_category)()
            self.assertEqual(await socket.receive_json_from(timeout=3), {'type': 'event', 'topics': ['rooms']})
            self.assertEqual(await socket.receive_json_from(timeout=3), {'type': 'event', 'topics': ['rooms']})
            await socket.disconnect()

        self.run_async(scenario)

    def test_invalid_or_foreign_token_is_rejected(self):
        async def scenario():
            for token in ['jeton-inconnu', self.token_b, '']:
                socket = self.communicator(self.slug_a)
                await socket.connect()
                await socket.send_json_to({'type': 'auth', 'token': token})
                message = await socket.receive_output(timeout=3)
                self.assertEqual(message['type'], 'websocket.close', token)
                self.assertEqual(message.get('code'), 4401, token)

        self.run_async(scenario)

    def test_suspended_hotel_is_rejected(self):
        Establishment.objects.filter(id=self.hotel_a.id).update(subscription_status=Establishment.SubscriptionStatus.SUSPENDED)

        async def scenario():
            socket = self.communicator(self.slug_a)
            await socket.connect()
            await socket.send_json_to({'type': 'auth', 'token': self.token_a})
            message = await socket.receive_output(timeout=3)
            self.assertEqual(message.get('code'), 4401)

        self.run_async(scenario)

    def test_unknown_origin_is_refused(self):
        async def scenario():
            socket = self.communicator(self.slug_a, origin=b'https://site-pirate.test')
            connected, _ = await socket.connect()
            self.assertFalse(connected)

        self.run_async(scenario)

    def test_garbage_message_does_not_break_the_connection(self):
        async def scenario():
            socket = self.communicator(self.slug_a)
            await socket.connect()
            await socket.send_to(text_data='pas du json')
            await socket.send_json_to({'type': 'auth', 'token': self.token_a})
            self.assertEqual(await socket.receive_json_from(timeout=3), {'type': 'ready'})
            await socket.disconnect()

        self.run_async(scenario)

    def public_communicator(self, slug):
        from channels.testing import WebsocketCommunicator

        from hotel_pms.asgi import application

        return WebsocketCommunicator(application, f'/ws/public/{slug}/', headers=[(b'origin', self.ORIGIN)])

    def test_public_site_visitors_are_told_about_content_and_room_changes(self):
        from channels.db import database_sync_to_async

        Establishment.objects.filter(id__in=[self.hotel_a.id, self.hotel_b.id]).update(is_public=True)

        def manager_saves_site():
            editor = self.client.get(reverse('management_public_site'), HTTP_X_STAFF_TOKEN=self.token_a).json()
            site = editor['site']
            site['hero']['title'] = {'fr': 'Bienvenue en direct', 'en': ''}
            response = self.client.patch(
                reverse('management_public_site'),
                data=json.dumps({'site': site}),
                content_type='application/json',
                HTTP_X_STAFF_TOKEN=self.token_a,
            )
            self.assertEqual(response.status_code, 200, response.content)

        def create_room_and_category(hotel):
            category = RoomCategory.objects.create(establishment=hotel, name='Standard', nightly_rate=50)
            Room.objects.create(establishment=hotel, category=category, number='101')

        async def scenario():
            # Aucun compte : le visiteur est accepte des la connexion.
            socket = self.public_communicator(self.slug_a)
            connected, _ = await socket.connect()
            self.assertTrue(connected)
            self.assertEqual(await socket.receive_json_from(timeout=3), {'type': 'ready'})

            await database_sync_to_async(manager_saves_site)()
            self.assertEqual(await socket.receive_json_from(timeout=3), {'type': 'event', 'topics': ['site']})

            await database_sync_to_async(create_room_and_category)(self.hotel_a)
            self.assertEqual(await socket.receive_json_from(timeout=3), {'type': 'event', 'topics': ['rooms']})
            self.assertEqual(await socket.receive_json_from(timeout=3), {'type': 'event', 'topics': ['rooms']})

            # Les changements d'un autre hotel ne sont jamais envoyes, ni les sujets internes.
            await database_sync_to_async(create_room_and_category)(self.hotel_b)
            await database_sync_to_async(MaintenanceTicket.objects.create)(establishment=self.hotel_a, title='Fuite 101')
            self.assertTrue(await socket.receive_nothing(timeout=0.5))

            await socket.send_json_to({'type': 'ping'})
            self.assertEqual(await socket.receive_json_from(timeout=3), {'type': 'pong'})
            await socket.disconnect()

        self.run_async(scenario)

    def test_public_socket_refuses_unpublished_or_unknown_hotel(self):
        Establishment.objects.filter(id=self.hotel_b.id).update(is_public=False)

        async def scenario():
            for slug in [self.slug_b, 'hotel-inexistant']:
                socket = self.public_communicator(slug)
                await socket.connect()
                message = await socket.receive_output(timeout=3)
                self.assertEqual(message['type'], 'websocket.close', slug)
                self.assertEqual(message.get('code'), 4404, slug)

        self.run_async(scenario)

    def test_broadcast_never_breaks_a_request_when_the_channel_fails(self):
        from unittest import mock

        from . import realtime

        with mock.patch('channels.layers.get_channel_layer', side_effect=RuntimeError('Redis arrete')):
            with self.assertLogs(realtime.logger, level='WARNING'):
                MaintenanceTicket.objects.create(establishment=self.hotel_a, title='Panne electrique')
        self.assertEqual(MaintenanceTicket.objects.filter(title='Panne electrique').count(), 1)


from datetime import timedelta  # noqa: E402
from decimal import Decimal  # noqa: E402

from django.utils import timezone  # noqa: E402

from .models import Guest, Reservation  # noqa: E402
from .views import _folio_summary  # noqa: E402


class MultiCurrencyBillingTests(TestCase):
    """Un produit en CDF ne doit jamais etre compte comme des USD (taux : 1 USD = 2800 CDF)."""

    def setUp(self):
        response = self.client.post(
            reverse('register_establishment'),
            data=json.dumps({
                'name': 'Hotel Devises',
                'manager_name': 'Eva Manager',
                'manager_email': 'eva@devises.test',
                'password': 'password123',
            }),
            content_type='application/json',
        )
        self.manager_token = response.json()['token']
        self.hotel = Establishment.objects.get(slug='hoteldevises')
        self.hotel.default_currency = 'USD'
        self.hotel.local_currency = 'CDF'
        self.hotel.exchange_rate = Decimal('2800')
        self.hotel.save(update_fields=['default_currency', 'local_currency', 'exchange_rate'])
        category = RoomCategory.objects.create(establishment=self.hotel, name='Standard', nightly_rate=50, currency='USD')
        room = Room.objects.create(establishment=self.hotel, category=category, number='102')
        guest = Guest.objects.create(establishment=self.hotel, full_name='Client Devise')
        today = timezone.localdate()
        self.reservation = Reservation.objects.create(
            establishment=self.hotel,
            guest=guest,
            room=room,
            arrival_date=today,
            departure_date=today + timedelta(days=1),
            nightly_rate=50,
            currency='USD',
            status=Reservation.ReservationStatus.CHECKED_IN,
            guest_access_code='C8AS3T',
        )
        self.coca = StockProduct.objects.create(
            establishment=self.hotel, name='Coca', zone=StockProduct.Zone.BAR,
            quantity=20, unit_cost=Decimal('3500'), currency='CDF',
        )
        self.beer = StockProduct.objects.create(
            establishment=self.hotel, name='Biere', zone=StockProduct.Zone.BAR,
            quantity=20, unit_cost=Decimal('2'), currency='USD',
        )

    def pos_ticket(self, items, **extra):
        payload = {'service': 'bar', 'status': 'paid', 'items': items}
        payload.update(extra)
        return self.client.post(
            reverse('pos_order_collection'),
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_X_STAFF_TOKEN=self.manager_token,
        )

    def test_room_service_converts_cdf_product_to_stay_currency(self):
        url = reverse('public_room_service', args=['hoteldevises', '102', 'C8AS3T'])
        response = self.client.post(
            url,
            data=json.dumps({'items': [{'product_id': self.coca.id, 'quantity': 1}]}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        order = PosOrder.objects.get(reservation=self.reservation)
        self.assertEqual(order.currency, 'USD')
        self.assertEqual(order.total_amount, Decimal('1.25'))
        self.assertEqual(order.items.get().unit_price, Decimal('1.25'))
        charge = FolioCharge.objects.get(reservation=self.reservation, service=FolioCharge.Service.BAR)
        self.assertEqual((charge.amount, charge.currency), (Decimal('1.25'), 'USD'))
        stay = self.client.get(url).json()['stay']
        self.assertEqual(stay['guest_orders_total'], 1.25)

    def test_staff_room_charge_is_billed_in_stay_currency(self):
        response = self.pos_ticket(
            [{'product_id': self.coca.id, 'product_name': 'Coca', 'quantity': 2, 'unit_price': 3500}],
            customer_type='room', payment_method='room_charge', reservation_id=self.reservation.id,
        )
        self.assertEqual(response.status_code, 201, response.content)
        order = response.json()['order']
        self.assertEqual((order['total_amount'], order['currency']), (2.5, 'USD'))
        charge = FolioCharge.objects.get(reservation=self.reservation, service=FolioCharge.Service.BAR)
        self.assertEqual((charge.amount, charge.currency), (Decimal('2.50'), 'USD'))

    def test_cash_ticket_in_single_currency_keeps_that_currency(self):
        response = self.pos_ticket([{'product_id': self.coca.id, 'product_name': 'Coca', 'quantity': 1, 'unit_price': 3500}])
        self.assertEqual(response.status_code, 201, response.content)
        order = response.json()['order']
        self.assertEqual((order['total_amount'], order['currency']), (3500.0, 'CDF'))

    def test_mixed_currency_ticket_is_converted_to_default_currency(self):
        response = self.pos_ticket([
            {'product_id': self.coca.id, 'product_name': 'Coca', 'quantity': 1, 'unit_price': 3500},
            {'product_id': self.beer.id, 'product_name': 'Biere', 'quantity': 1, 'unit_price': 2},
        ])
        self.assertEqual(response.status_code, 201, response.content)
        order = response.json()['order']
        self.assertEqual((order['total_amount'], order['currency']), (3.25, 'USD'))

    def test_folio_summary_converts_charges_recorded_in_local_currency(self):
        FolioCharge.objects.create(
            reservation=self.reservation, service=FolioCharge.Service.BAR,
            description='Ancienne consommation', amount=Decimal('2800'), currency='CDF',
        )
        FolioCharge.objects.create(
            reservation=self.reservation, service=FolioCharge.Service.PAYMENT,
            description='Paiement en francs', amount=Decimal('5600'), currency='CDF',
        )
        summary = _folio_summary(self.reservation)
        self.assertEqual(summary['service_total'], 1.0)
        self.assertEqual(summary['payment_total'], 2.0)

    def test_guest_room_service_counts_as_sale_before_guest_confirms(self):
        # Commande du client depuis sa chambre, pas encore confirmee « Recue » : deja sur sa note,
        # donc deja une vente Bar (avant, Restaurant/Bar restaient a 0).
        url = reverse('public_room_service', args=['hoteldevises', '102', 'C8AS3T'])
        created = self.client.post(url, data=json.dumps({'items': [{'product_id': self.coca.id, 'quantity': 2}]}), content_type='application/json')
        self.assertEqual(created.status_code, 201, created.content)
        today = timezone.localdate().isoformat()
        current = self.client.get(
            reverse('manager_period_finance'), {'from': today, 'to': today}, HTTP_X_STAFF_TOKEN=self.manager_token,
        ).json()['current']
        self.assertEqual(current['sales_by_service']['bar'], 2.5)
        self.assertEqual(current['room_charged_by_service']['bar'], 2.5)
        # Hebergement vendu : sejour en cours arrive aujourd'hui (50 USD la nuit).
        self.assertEqual(current['sales_by_service']['accommodation'], 50.0)

    def approval(self, approval_type, amount='10', **extra):
        body = {'approval_type': approval_type, 'reservation_id': self.reservation.id, 'amount': amount, 'reason': 'Geste commercial', 'currency': 'USD'}
        body.update(extra)
        created = self.client.post(reverse('manager_approval_collection'), data=json.dumps(body), content_type='application/json', HTTP_X_STAFF_TOKEN=self.manager_token)
        self.assertEqual(created.status_code, 201, created.content)
        return created.json()['approval']['id']

    def decide(self, approval_id, status='approved', note=''):
        return self.client.patch(
            reverse('manager_approval_collection'),
            data=json.dumps({'approval_id': approval_id, 'status': status, 'reviewed_note': note}),
            content_type='application/json',
            HTTP_X_STAFF_TOKEN=self.manager_token,
        )

    def test_approved_discount_and_refund_are_applied_once(self):
        discount_id = self.approval('discount', amount='28000', currency='CDF')
        decided = self.decide(discount_id, note='OK client fidèle')
        self.assertEqual(decided.status_code, 200, decided.content)
        self.reservation.refresh_from_db()
        self.assertEqual(self.reservation.discount, Decimal('10.00'))
        self.assertIn('Remise de 10.00 USD', decided.json()['approval']['applied_summary'])
        self.assertIsNotNone(decided.json()['approval']['applied_at'])
        # Deja traitee : pas de seconde application.
        self.assertEqual(self.decide(discount_id).status_code, 409)
        self.reservation.refresh_from_db()
        self.assertEqual(self.reservation.discount, Decimal('10.00'))

        refund_id = self.approval('refund', amount='5')
        self.assertEqual(self.decide(refund_id).status_code, 200)
        refund = FolioCharge.objects.get(reservation=self.reservation, service=FolioCharge.Service.REFUND)
        self.assertEqual(refund.amount, Decimal('5.00'))

        rejected_id = self.approval('refund', amount='7')
        rejected = self.decide(rejected_id, status='rejected')
        self.assertEqual(rejected.json()['approval']['applied_summary'], '')
        self.assertEqual(FolioCharge.objects.filter(reservation=self.reservation, service=FolioCharge.Service.REFUND).count(), 1)

    def test_approved_cancellation_only_cancels_future_reservation(self):
        in_house = self.approval('cancellation', amount='0')
        summary = self.decide(in_house).json()['approval']['applied_summary']
        self.assertIn('Réception', summary)
        self.reservation.refresh_from_db()
        self.assertEqual(self.reservation.status, Reservation.ReservationStatus.CHECKED_IN)
        Reservation.objects.filter(id=self.reservation.id).update(status=Reservation.ReservationStatus.CONFIRMED)
        future = self.approval('cancellation', amount='0')
        self.decide(future)
        self.reservation.refresh_from_db()
        self.assertEqual(self.reservation.status, Reservation.ReservationStatus.CANCELED)

    def test_manager_edits_document_header(self):
        saved = self.client.patch(
            reverse('establishment_settings'),
            data=json.dumps({'receipt_header': {'tagline': 'Hôtel 3 étoiles', 'legal_ids': 'RCCM 123\nNIF 456', 'footer': 'Merci !'}}),
            content_type='application/json',
            HTTP_X_STAFF_TOKEN=self.manager_token,
        )
        self.assertEqual(saved.status_code, 200, saved.content)
        self.assertEqual(saved.json()['settings']['receipt_header']['legal_ids'], 'RCCM 123\nNIF 456')
        header = self.client.get(reverse('establishment_overview', args=['hoteldevises'])).json()['receipt_header']
        # Champs laisses vides : identite de l'hotel.
        self.assertEqual(header['title'], 'Hotel Devises')
        self.assertEqual(header['tagline'], 'Hôtel 3 étoiles')
        bad = self.client.patch(
            reverse('establishment_settings'),
            data=json.dumps({'receipt_header': {'email': 'pas-un-mail'}}),
            content_type='application/json',
            HTTP_X_STAFF_TOKEN=self.manager_token,
        )
        self.assertEqual(bad.status_code, 400)

    def test_period_finance_splits_collected_money_by_service(self):
        # Une consommation Bar transferee sur la chambre puis reglee a la Reception doit compter
        # en Bar (et non en Hebergement), et un ticket en CDF ne doit pas compter comme des USD.
        self.hotel.tax_rate = Decimal('0')
        self.hotel.save(update_fields=['tax_rate'])
        FolioCharge.objects.create(
            reservation=self.reservation, service=FolioCharge.Service.DEPOSIT,
            description='Acompte', amount=Decimal('50'), currency='USD',
        )
        room_charge = self.pos_ticket(
            [{'product_id': self.coca.id, 'product_name': 'Coca', 'quantity': 2, 'unit_price': 3500}],
            customer_type='room', payment_method='room_charge', reservation_id=self.reservation.id,
        )
        self.assertEqual(room_charge.status_code, 201, room_charge.content)
        cash_ticket = self.pos_ticket([{'product_id': self.coca.id, 'product_name': 'Coca', 'quantity': 1, 'unit_price': 3500}])
        self.assertEqual(cash_ticket.status_code, 201, cash_ticket.content)
        FolioCharge.objects.create(
            reservation=self.reservation, service=FolioCharge.Service.PAYMENT,
            description='Reglement de la note', amount=Decimal('7000'), currency='CDF',
        )
        today = timezone.localdate().isoformat()
        response = self.client.get(
            reverse('manager_period_finance'),
            {'from': today, 'to': today},
            HTTP_X_STAFF_TOKEN=self.manager_token,
        )
        self.assertEqual(response.status_code, 200, response.content)
        current = response.json()['current']
        self.assertEqual(current['folio_collected'], 52.5)
        self.assertEqual(current['paid_total'], 1.25)
        self.assertEqual(current['cash_collected_total'], 53.75)
        self.assertEqual(current['collected_by_service'], {'accommodation': 50.0, 'restaurant': 0.0, 'bar': 3.75, 'laundry': 0.0})
        self.assertEqual(current['sales_by_service']['bar'], 3.75)
        self.assertEqual(current['room_charged_by_service']['bar'], 2.5)
        self.assertEqual(sum(current['collected_by_service'].values()), current['cash_collected_total'])


from .models import Notification, PurchaseRequest, StockMovement  # noqa: E402


class KitchenQueueTests(TestCase):
    """File Cuisine : une commande Restaurant passee depuis la chambre y apparait des son envoi."""

    def setUp(self):
        response = self.client.post(
            reverse('register_establishment'),
            data=json.dumps({'name': 'Hotel Cuisine', 'manager_name': 'Max Manager', 'manager_email': 'max@cuisine.test', 'password': 'password123'}),
            content_type='application/json',
        )
        self.manager_token = response.json()['token']
        self.hotel = Establishment.objects.get(slug='hotelcuisine')
        self.client.post(
            reverse('staff_collection'),
            data=json.dumps({'name': 'Chef', 'email': 'chef@cuisine.test', 'password': 'password123', 'role': StaffMember.Role.KITCHEN}),
            content_type='application/json',
            HTTP_X_STAFF_TOKEN=self.manager_token,
        )
        login = self.client_class().post(
            reverse('login_staff'),
            data=json.dumps({'identifier': 'chef@cuisine.test', 'password': 'password123', 'hotel_slug': 'hotelcuisine'}),
            content_type='application/json',
        )
        self.kitchen_token = login.json()['token']
        category = RoomCategory.objects.create(establishment=self.hotel, name='Standard', nightly_rate=50)
        room = Room.objects.create(establishment=self.hotel, category=category, number='102')
        guest = Guest.objects.create(establishment=self.hotel, full_name='Client Cuisine')
        today = timezone.localdate()
        Reservation.objects.create(
            establishment=self.hotel, guest=guest, room=room, arrival_date=today, departure_date=today + timedelta(days=1),
            nightly_rate=50, status=Reservation.ReservationStatus.CHECKED_IN, guest_access_code='KITCH1',
        )
        self.dish = StockProduct.objects.create(
            establishment=self.hotel, name='Poulet braise', zone=StockProduct.Zone.RESTAURANT, quantity=10, unit_cost=Decimal('15'),
        )

    def kitchen(self, method='get', **payload):
        if method == 'get':
            return self.client_class().get(reverse('kitchen_ticket_collection'), HTTP_X_STAFF_TOKEN=self.kitchen_token)
        return self.client_class().patch(
            reverse('kitchen_ticket_collection'), data=json.dumps(payload), content_type='application/json', HTTP_X_STAFF_TOKEN=self.kitchen_token,
        )

    def test_guest_order_reaches_kitchen_immediately_and_kitchen_can_start_it(self):
        response = self.client.post(
            reverse('public_room_service', args=['hotelcuisine', '102', 'KITCH1']),
            data=json.dumps({'items': [{'product_id': self.dish.id, 'quantity': 1}]}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        order = PosOrder.objects.get(service=PosOrder.Service.RESTAURANT)
        self.assertEqual(order.status, PosOrder.Status.SENT)
        tickets = self.kitchen().json()['tickets']
        self.assertEqual([ticket['id'] for ticket in tickets], [order.id])

        notification = Notification.objects.get(recipient__email='chef@cuisine.test', notification_type=Notification.NotificationType.RESERVATION)
        self.assertFalse(notification.is_read)
        self.assertEqual(self.kitchen('patch', order_id=order.id, status='preparing').status_code, 200)
        order.refresh_from_db()
        notification.refresh_from_db()
        self.assertEqual(order.status, PosOrder.Status.PREPARING)
        self.assertTrue(notification.is_read)

    def test_kitchen_cannot_reopen_a_finished_order(self):
        order = PosOrder.objects.create(
            establishment=self.hotel, order_number='POS-T1', service=PosOrder.Service.RESTAURANT,
            customer_type=PosOrder.CustomerType.EXTERNAL, payment_method=PosOrder.PaymentMethod.CASH,
            status=PosOrder.Status.SERVED, total_amount=15,
        )
        self.assertEqual(self.kitchen('patch', order_id=order.id, status='preparing').status_code, 409)
        order.refresh_from_db()
        self.assertEqual(order.status, PosOrder.Status.SERVED)
        self.assertIn(order.id, [ticket['id'] for ticket in self.kitchen().json()['history']])


class KitchenDishTests(KitchenQueueTests):
    """Carte du restaurant geree par la Cuisine : le prix d'une nouvelle recette est fixe par le Manager."""

    def test_guest_order_reaches_kitchen_immediately_and_kitchen_can_start_it(self):
        pass  # deja couvert par KitchenQueueTests

    def test_kitchen_cannot_reopen_a_finished_order(self):
        pass  # deja couvert par KitchenQueueTests

    def dishes(self, token, method='get', **payload):
        client = self.client_class()
        if method == 'get':
            return client.get(reverse('kitchen_dish_collection'), HTTP_X_STAFF_TOKEN=token)
        return getattr(client, method)(
            reverse('kitchen_dish_collection'), data=json.dumps(payload), content_type='application/json', HTTP_X_STAFF_TOKEN=token,
        )

    def guest_menu(self):
        response = self.client_class().get(reverse('public_room_service', args=['hotelcuisine', '102', 'KITCH1']))
        return {product['name'] for product in response.json()['products']}

    def test_new_recipe_is_hidden_until_the_manager_sets_its_price(self):
        response = self.dishes(self.kitchen_token, 'post', name='Poulet mayo', description='Poulet, mayonnaise maison', unit_cost='99')
        self.assertEqual(response.status_code, 201, response.content)
        dish = StockProduct.objects.get(name='Poulet mayo')
        self.assertTrue(dish.price_pending)
        self.assertTrue(dish.is_prepared_dish)
        self.assertEqual(dish.unit_cost, 0)  # la Cuisine ne fixe jamais le prix
        notification = Notification.objects.get(recipient__email='max@cuisine.test', title__contains='Poulet mayo')
        self.assertEqual(notification.action_link, f'kitchen_dish:{dish.id}')  # lien direct vers le prix
        listing = self.client_class().get(reverse('notification_collection'), HTTP_X_STAFF_TOKEN=self.manager_token).json()
        self.assertIn(f'kitchen_dish:{dish.id}', [item['action_link'] for item in listing['notifications']])
        self.assertNotIn('Poulet mayo', self.guest_menu())

        self.assertEqual(self.dishes(self.kitchen_token, 'patch', dish_id=dish.id, action='set_price', unit_cost='12').status_code, 403)
        response = self.dishes(self.manager_token, 'patch', dish_id=dish.id, action='set_price', unit_cost='12', currency='USD')
        self.assertEqual(response.status_code, 200, response.content)
        dish.refresh_from_db()
        self.assertFalse(dish.price_pending)
        self.assertEqual(dish.unit_cost, Decimal('12'))
        self.assertIn('Poulet mayo', self.guest_menu())
        self.assertTrue(Notification.objects.filter(recipient__email='chef@cuisine.test', title__contains='Prix valid').exists())

        # « Termine » : le plat disparait du menu client ; « Disponible » : il revient.
        self.assertEqual(self.dishes(self.kitchen_token, 'patch', dish_id=dish.id, action='finished').status_code, 200)
        self.assertNotIn('Poulet mayo', self.guest_menu())
        self.assertEqual(self.dishes(self.kitchen_token, 'patch', dish_id=dish.id, action='available').status_code, 200)
        self.assertIn('Poulet mayo', self.guest_menu())

        # Un plat cuisine n'a pas de stock : il se commande sans quantite en stock et rien n'est decompte.
        response = self.client.post(
            reverse('public_room_service', args=['hotelcuisine', '102', 'KITCH1']),
            data=json.dumps({'items': [{'product_id': dish.id, 'quantity': 3}]}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        dish.refresh_from_db()
        self.assertEqual(dish.quantity, 0)
        self.assertFalse(StockMovement.objects.filter(product=dish).exists())

    def test_existing_dish_name_is_not_duplicated(self):
        self.assertEqual(self.dishes(self.kitchen_token, 'post', name='poulet braise').status_code, 409)

    def test_manager_can_reject_a_recipe(self):
        self.dishes(self.kitchen_token, 'post', name='Soupe test')
        dish = StockProduct.objects.get(name='Soupe test')
        self.assertEqual(self.dishes(self.kitchen_token, 'patch', dish_id=dish.id, action='reject').status_code, 403)
        self.assertEqual(self.dishes(self.manager_token, 'patch', dish_id=dish.id, action='reject').status_code, 200)
        self.assertFalse(StockProduct.objects.filter(name='Soupe test').exists())

    def test_kitchen_stock_consumption_and_restock_request(self):
        rice = StockProduct.objects.create(
            establishment=self.hotel, name='Riz', zone=StockProduct.Zone.KITCHEN, unit='kg', quantity=10, min_threshold=3, unit_cost=2,
        )
        client = self.client_class()
        url = reverse('kitchen_stock_collection')
        listing = client.get(url, HTTP_X_STAFF_TOKEN=self.kitchen_token).json()
        self.assertIn('Riz', [item['name'] for item in listing['items']])
        self.assertNotIn('Riz', self.guest_menu())  # un ingredient n'est jamais propose au client

        response = client.post(url, data=json.dumps({'action': 'consume', 'product_id': rice.id, 'quantity': 4, 'note': 'Service midi'}), content_type='application/json', HTTP_X_STAFF_TOKEN=self.kitchen_token)
        self.assertEqual(response.status_code, 201, response.content)
        rice.refresh_from_db()
        self.assertEqual(rice.quantity, Decimal('6'))
        response = client.post(url, data=json.dumps({'action': 'consume', 'product_id': rice.id, 'quantity': 10}), content_type='application/json', HTTP_X_STAFF_TOKEN=self.kitchen_token)
        self.assertEqual(response.status_code, 409)

        response = client.post(url, data=json.dumps({'action': 'request', 'item_name': 'Riz 25 kg', 'quantity': 2, 'reason': 'Stock bas'}), content_type='application/json', HTTP_X_STAFF_TOKEN=self.kitchen_token)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['purchase_requests'][0]['item_name'], 'Riz 25 kg')

        # La Direction est prevenue avec un lien direct vers la demande ; un refus motive revient
        # au cuisinier avec son motif.
        purchase = PurchaseRequest.objects.get(item_name='Riz 25 kg')
        self.assertTrue(Notification.objects.filter(title='Nouvelle demande d achat', action_link=f'purchase_request:{purchase.id}').exists())
        response = client.patch(
            reverse('purchase_request_collection'),
            data=json.dumps({'request_id': purchase.id, 'status': 'rejected', 'reviewed_note': 'Deja en reserve'}),
            content_type='application/json',
            HTTP_X_STAFF_TOKEN=self.manager_token,
        )
        self.assertEqual(response.status_code, 200, response.content)
        decision = Notification.objects.get(recipient__email='chef@cuisine.test', title__startswith='Demande achat')
        self.assertIn('Motif : Deja en reserve', decision.message)
        self.assertEqual(decision.action_link, f'purchase_request:{purchase.id}')

    def test_ready_time_is_recorded_for_the_report(self):
        order = PosOrder.objects.create(
            establishment=self.hotel, order_number='POS-R1', service=PosOrder.Service.RESTAURANT,
            customer_type=PosOrder.CustomerType.EXTERNAL, payment_method=PosOrder.PaymentMethod.CASH,
            status=PosOrder.Status.PREPARING, total_amount=15,
        )
        self.assertEqual(self.kitchen('patch', order_id=order.id, status='ready').status_code, 200)
        order.refresh_from_db()
        self.assertIsNotNone(order.kitchen_ready_at)
        self.assertEqual(self.kitchen('patch', order_id=order.id, status='preparing').status_code, 200)
        order.refresh_from_db()
        self.assertIsNone(order.kitchen_ready_at)


@skipUnless(settings.REALTIME_AVAILABLE, 'Channels/Daphne non installes : pip install -r requirements.txt')
class GuestRealtimeWebSocketTests(TransactionTestCase):
    """Page client « commande en chambre » : WebSocket authentifie par chambre + code d'acces."""

    ORIGIN = b'http://localhost:3000'

    def setUp(self):
        response = self.client.post(
            reverse('register_establishment'),
            data=json.dumps({'name': 'Hotel Client', 'manager_name': 'Temps Reel', 'manager_email': 'tr@client.test', 'password': 'password123'}),
            content_type='application/json',
        )
        self.slug = response.json()['slug']
        self.hotel = Establishment.objects.get(slug=self.slug)
        category = RoomCategory.objects.create(establishment=self.hotel, name='Standard', nightly_rate=50)
        guest = Guest.objects.create(establishment=self.hotel, full_name='Client Direct')
        today = timezone.localdate()
        self.reservations = {}
        for number, code, status in [('102', 'GUEST1', Reservation.ReservationStatus.CHECKED_IN), ('103', 'GUEST2', Reservation.ReservationStatus.CHECKED_IN), ('104', 'GUEST3', Reservation.ReservationStatus.CHECKED_OUT)]:
            room = Room.objects.create(establishment=self.hotel, category=category, number=number)
            self.reservations[number] = Reservation.objects.create(
                establishment=self.hotel, guest=guest, room=room, arrival_date=today, departure_date=today + timedelta(days=1),
                nightly_rate=50, status=status, guest_access_code=code,
            )

    def communicator(self):
        from channels.testing import WebsocketCommunicator

        from hotel_pms.asgi import application

        return WebsocketCommunicator(application, f'/ws/guest/{self.slug}/', headers=[(b'origin', self.ORIGIN)])

    def run_async(self, scenario):
        from asgiref.sync import async_to_sync

        async_to_sync(scenario)()

    def test_guest_receives_events_of_its_own_stay_only(self):
        from channels.db import database_sync_to_async

        def create_order(number, order_number):
            reservation = self.reservations[number]
            return PosOrder.objects.create(
                establishment=self.hotel, order_number=order_number, service=PosOrder.Service.RESTAURANT,
                customer_type=PosOrder.CustomerType.ROOM, payment_method=PosOrder.PaymentMethod.ROOM_CHARGE,
                status=PosOrder.Status.SENT, reservation=reservation, room=reservation.room, total_amount=15,
            )

        async def scenario():
            socket = self.communicator()
            connected, _ = await socket.connect()
            self.assertTrue(connected)
            await socket.send_json_to({'type': 'auth', 'room': '102', 'code': 'guest1'})
            self.assertEqual(await socket.receive_json_from(timeout=3), {'type': 'ready'})

            order = await database_sync_to_async(create_order)('102', 'POS-G1')
            self.assertEqual(await socket.receive_json_from(timeout=3), {'type': 'event', 'topics': ['orders']})

            # La Cuisine passe la commande « Prete » : le client est prevenu tout de suite.
            order.status = PosOrder.Status.READY
            await database_sync_to_async(order.save)(update_fields=['status'])
            self.assertEqual(await socket.receive_json_from(timeout=3), {'type': 'event', 'topics': ['orders']})

            # La commande d'une autre chambre n'est jamais signalee a ce client.
            await database_sync_to_async(create_order)('103', 'POS-G2')
            self.assertTrue(await socket.receive_nothing(timeout=0.5))

            # Le menu (produits) est commun a tous les clients de l'hotel.
            await database_sync_to_async(StockProduct.objects.create)(establishment=self.hotel, name='Jus', zone=StockProduct.Zone.BAR, quantity=5)
            self.assertEqual(await socket.receive_json_from(timeout=3), {'type': 'event', 'topics': ['menu']})
            await socket.disconnect()

        self.run_async(scenario)

    def test_wrong_code_or_finished_stay_is_rejected(self):
        async def scenario():
            for room, code in [('102', 'FAUX00'), ('104', 'GUEST3'), ('103', 'GUEST1'), ('', '')]:
                socket = self.communicator()
                await socket.connect()
                await socket.send_json_to({'type': 'auth', 'room': room, 'code': code})
                message = await socket.receive_output(timeout=3)
                self.assertEqual(message['type'], 'websocket.close', (room, code))
                self.assertEqual(message.get('code'), 4401, (room, code))

        self.run_async(scenario)


class PublicSiteContentTests(TestCase):
    """Site public dynamique : contenu, fiches des categories et images geres par le Manager."""

    # Plus petit PNG valide (1 x 1 pixel).
    PNG = (
        b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89'
        b'\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82'
    )

    def setUp(self):
        response = self.client.post(
            reverse('register_establishment'),
            data=json.dumps({
                'name': 'Hotel Vitrine',
                'manager_name': 'Vera Manager',
                'manager_email': 'vera@vitrine.test',
                'password': 'password123',
            }),
            content_type='application/json',
        )
        self.manager_token = response.json()['token']
        self.hotel = Establishment.objects.get(slug='hotelvitrine')
        self.hotel.is_public = True
        self.hotel.save(update_fields=['is_public'])
        self.standard = RoomCategory.objects.create(establishment=self.hotel, name='Standard', nightly_rate=50, currency='USD')
        self.suite = RoomCategory.objects.create(establishment=self.hotel, name='Suite VIP', nightly_rate=120, currency='USD')
        Room.objects.create(establishment=self.hotel, category=self.standard, number='101')
        Room.objects.create(establishment=self.hotel, category=self.suite, number='201')
        self.client.logout()

    def manager(self, method, url, **kwargs):
        return getattr(self.client, method)(url, HTTP_X_STAFF_TOKEN=self.manager_token, **kwargs)

    def upload(self, content=None, name='hall.png'):
        from django.core.files.uploadedfile import SimpleUploadedFile

        return self.manager(
            'post',
            reverse('management_site_images'),
            data={'file': SimpleUploadedFile(name, content or self.PNG, content_type='image/png'), 'width': '1', 'height': '1'},
        )

    def test_public_page_serves_default_content_from_server(self):
        payload = self.client.get(reverse('public_establishment_site', args=['hotelvitrine'])).json()
        site = payload['site']
        self.assertEqual(site['rooms']['title']['fr'], 'Choisissez votre chambre')
        self.assertTrue(site['rooms']['title']['en'])
        self.assertTrue(site['hero']['image'].startswith('https://'))
        self.assertEqual(len(site['order']), 10)
        self.assertEqual([item['name'] for item in payload['categories']], ['Standard', 'Suite VIP'])
        suite = payload['categories'][1]['public']
        self.assertEqual(suite['badge']['fr'], 'VIP')
        self.assertEqual(suite['surface'], '')
        self.assertTrue(suite['photos'])

    def test_only_manager_can_edit_site(self):
        self.assertEqual(self.client.get(reverse('management_public_site')).status_code, 401)
        self.assertEqual(self.client.patch(reverse('management_public_site'), data='{}', content_type='application/json').status_code, 401)
        self.assertEqual(self.client.post(reverse('management_site_images')).status_code, 401)

    def test_manager_edits_texts_sections_and_category_profiles(self):
        editor = self.manager('get', reverse('management_public_site')).json()
        site = editor['site']
        site['hero']['title'] = {'fr': 'Bienvenue au Lac', 'en': 'Welcome to the Lake'}
        site['theme']['accent'] = '#aa3344'
        site['theme']['primary'] = 'rouge'
        site['reviews']['enabled'] = True
        site['reviews']['items'] = [{'name': 'Marie K.', 'origin': 'Kinshasa', 'rating': 9, 'text': {'fr': 'Très bon séjour', 'en': ''}}]
        site['faq']['items'] = site['faq']['items'][:1]
        site['order'] = ['rooms', 'about', 'inconnu']
        site['footer']['socials']['facebook'] = 'facebook.com/hotelvitrine'
        site['footer']['socials']['x'] = 'javascript:alert(1)'
        suite_profile = next(item for item in editor['categories'] if item['id'] == self.suite.id)['profile']
        suite_profile['surface'] = '38 m²'
        suite_profile['position'] = 0
        standard_profile = next(item for item in editor['categories'] if item['id'] == self.standard.id)['profile']
        standard_profile['hidden'] = True
        saved = self.manager(
            'patch',
            reverse('management_public_site'),
            data=json.dumps({'site': site, 'categories': {str(self.suite.id): suite_profile, str(self.standard.id): standard_profile}}),
            content_type='application/json',
        )
        self.assertEqual(saved.status_code, 200, saved.content)
        self.hotel.refresh_from_db()
        # Seules les modifications sont stockees.
        self.assertNotIn('services', self.hotel.public_site)
        self.assertEqual(self.hotel.public_site['hero'], {'title': {'fr': 'Bienvenue au Lac', 'en': 'Welcome to the Lake'}})

        public = self.client.get(reverse('public_establishment_site', args=['hotelvitrine'])).json()
        self.assertEqual(public['site']['hero']['title']['en'], 'Welcome to the Lake')
        self.assertEqual(public['site']['theme']['accent'], '#AA3344')
        self.assertEqual(public['site']['theme']['primary'], '#0F2A22')
        self.assertEqual(public['site']['reviews']['items'][0]['rating'], 5)
        self.assertEqual(len(public['site']['faq']['items']), 1)
        self.assertEqual(public['site']['order'][:2], ['rooms', 'about'])
        self.assertEqual(len(public['site']['order']), 10)
        self.assertEqual(public['site']['footer']['socials']['facebook'], 'https://facebook.com/hotelvitrine')
        self.assertEqual(public['site']['footer']['socials']['x'], '')
        # Categorie masquee : absente du site ; fiche modifiee visible.
        self.assertEqual([item['name'] for item in public['categories']], ['Suite VIP'])
        self.assertEqual(public['categories'][0]['public']['surface'], '38 m²')

    def test_manager_changes_category_name_and_price(self):
        from datetime import timedelta

        from django.utils import timezone

        from .models import Guest, Reservation

        guest = Guest.objects.create(establishment=self.hotel, full_name='Client Ancien Tarif')
        today = timezone.localdate()
        booked = Reservation.objects.create(
            establishment=self.hotel, guest=guest, room=self.standard.rooms.first(), arrival_date=today + timedelta(days=3),
            departure_date=today + timedelta(days=5), nightly_rate=50, currency='USD', status=Reservation.ReservationStatus.CONFIRMED,
        )
        url = reverse('room_category_detail', args=[self.standard.id])
        self.assertEqual(self.client.patch(url, data='{}', content_type='application/json').status_code, 401)

        changed = self.manager('patch', url, data=json.dumps({'nightly_rate': '65,5', 'name': 'Standard Confort'}), content_type='application/json')
        self.assertEqual(changed.status_code, 200, changed.content)
        self.assertEqual(changed.json()['category']['nightly_rate'], 65.5)
        self.assertEqual(changed.json()['category']['name'], 'Standard Confort')
        public = self.client.get(reverse('public_establishment_site', args=['hotelvitrine'])).json()
        self.assertIn(('Standard Confort', 65.5), [(item['name'], item['nightly_rate']) for item in public['categories']])
        # Une reservation deja faite garde son tarif.
        booked.refresh_from_db()
        self.assertEqual(float(booked.nightly_rate), 50)

        duplicate = self.manager('patch', url, data=json.dumps({'name': 'suite vip'}), content_type='application/json')
        self.assertEqual(duplicate.status_code, 409)
        negative = self.manager('patch', url, data=json.dumps({'nightly_rate': -1}), content_type='application/json')
        self.assertEqual(negative.status_code, 400)
        listed = self.manager('get', reverse('room_category_collection')).json()['categories']
        self.assertEqual(len(listed), 2)

    def test_site_editor_saves_category_price_with_the_fiche(self):
        editor = self.manager('get', reverse('management_public_site')).json()
        suite = next(item for item in editor['categories'] if item['id'] == self.suite.id)
        profile = dict(suite['profile'], surface='40 m²', pricing={'name': 'Suite VIP', 'nightly_rate': 140, 'currency': 'USD'})
        saved = self.manager('patch', reverse('management_public_site'), data=json.dumps({'categories': {str(self.suite.id): profile}}), content_type='application/json')
        self.assertEqual(saved.status_code, 200, saved.content)
        self.suite.refresh_from_db()
        self.assertEqual(float(self.suite.nightly_rate), 140)
        self.assertEqual(self.suite.public_profile['surface'], '40 m²')
        # Tarif refuse : rien n'est enregistre (ni le tarif, ni la fiche).
        bad = dict(profile, surface='99 m²', pricing={'nightly_rate': 'abc'})
        refused = self.manager('patch', reverse('management_public_site'), data=json.dumps({'categories': {str(self.suite.id): bad}}), content_type='application/json')
        self.assertEqual(refused.status_code, 400)
        self.suite.refresh_from_db()
        self.assertEqual(self.suite.public_profile['surface'], '40 m²')

    def test_images_are_stored_on_server_and_used_in_content(self):
        refused = self.upload(b'<script>alert(1)</script>', name='x.png')
        self.assertEqual(refused.status_code, 400)
        uploaded = self.upload()
        self.assertEqual(uploaded.status_code, 201, uploaded.content)
        image = uploaded.json()['image']
        self.assertEqual(image['content_type'], 'image/png')

        served = self.client.get(image['url'])
        self.assertEqual(served.status_code, 200)
        self.assertEqual(served['Content-Type'], 'image/png')
        self.assertEqual(b''.join(served.streaming_content) if served.streaming else served.content, self.PNG)
        self.assertEqual(self.client.get(image['url'], HTTP_IF_NONE_MATCH=served['ETag']).status_code, 304)
        # Une image d'un autre hotel n'est pas servie sous ce nom.
        self.assertEqual(self.client.get(reverse('public_site_image', args=['autrehotel', image['id']])).status_code, 404)

        editor = self.manager('get', reverse('management_public_site')).json()
        site = editor['site']
        site['hero']['image'] = image['ref']
        site['logo'] = 'img:999999'
        suite_profile = next(item for item in editor['categories'] if item['id'] == self.suite.id)['profile']
        suite_profile['photos'] = [image['ref'], 'https://exemple.test/suite.jpg']
        self.manager(
            'patch',
            reverse('management_public_site'),
            data=json.dumps({'site': site, 'categories': {str(self.suite.id): suite_profile}}),
            content_type='application/json',
        )
        public = self.client.get(reverse('public_establishment_site', args=['hotelvitrine'])).json()
        self.assertEqual(public['site']['hero']['image'], image['url'])
        self.assertEqual(public['site']['logo'], '')
        suite = next(item for item in public['categories'] if item['id'] == self.suite.id)
        self.assertEqual(suite['public']['photos'], [image['url'], 'https://exemple.test/suite.jpg'])
        listed = self.manager('get', reverse('management_site_images')).json()['images']
        self.assertTrue(listed[0]['used'])

        # Image supprimee : elle disparait de la page sans la casser.
        deleted = self.manager('delete', reverse('management_site_image_detail', args=[image['id']]))
        self.assertEqual(deleted.status_code, 200)
        public = self.client.get(reverse('public_establishment_site', args=['hotelvitrine'])).json()
        self.assertEqual(public['site']['hero']['image'], '')
        suite = next(item for item in public['categories'] if item['id'] == self.suite.id)
        self.assertEqual(suite['public']['photos'], ['https://exemple.test/suite.jpg'])


class RoomInventoryTests(TestCase):
    """Manager : creer une categorie, modifier une chambre, supprimer une chambre jamais reservee."""

    def setUp(self):
        response = self.client.post(
            reverse('register_establishment'),
            data=json.dumps({'name': 'Hotel Inventaire', 'manager_name': 'Ina Manager', 'manager_email': 'ina@inventaire.test', 'password': 'password123'}),
            content_type='application/json',
        )
        self.token = response.json()['token']
        self.hotel = Establishment.objects.get(slug='hotelinventaire')
        self.client.logout()
        self.standard = RoomCategory.objects.create(establishment=self.hotel, name='Standard', nightly_rate=50, currency='USD')
        self.room = Room.objects.create(establishment=self.hotel, category=self.standard, number='101')
        Room.objects.create(establishment=self.hotel, category=self.standard, number='102')

    def call(self, method, url, payload=None):
        kwargs = {'HTTP_X_STAFF_TOKEN': self.token}
        if payload is not None:
            kwargs.update(data=json.dumps(payload), content_type='application/json')
        return getattr(self.client, method)(url, **kwargs)

    def test_create_category_then_move_and_renumber_room(self):
        created = self.call('post', reverse('room_category_collection'), {'name': 'Suite', 'nightly_rate': '120', 'currency': 'usd'})
        self.assertEqual(created.status_code, 201, created.content)
        suite_id = created.json()['category']['id']
        self.assertEqual(created.json()['category']['currency'], 'USD')
        self.assertEqual(self.call('post', reverse('room_category_collection'), {'name': 'suite', 'nightly_rate': 90}).status_code, 409)
        self.assertEqual(self.call('post', reverse('room_category_collection'), {'name': 'Junior', 'nightly_rate': 'x'}).status_code, 400)

        moved = self.call('patch', reverse('room_detail', args=[self.room.id]), {'number': '201', 'category_id': suite_id})
        self.assertEqual(moved.status_code, 200, moved.content)
        self.assertEqual(moved.json()['room']['number'], '201')
        self.assertEqual(moved.json()['room']['nightly_rate'], 120)
        self.assertEqual(self.call('patch', reverse('room_detail', args=[self.room.id]), {'number': '102'}).status_code, 409)
        self.assertEqual(self.call('patch', reverse('room_detail', args=[self.room.id]), {'category_id': 999999}).status_code, 400)

    def test_delete_only_rooms_without_reservations(self):
        from datetime import timedelta

        from django.utils import timezone

        from .models import Guest, Reservation

        guest = Guest.objects.create(establishment=self.hotel, full_name='Client')
        today = timezone.localdate()
        Reservation.objects.create(establishment=self.hotel, guest=guest, room=self.room, arrival_date=today, departure_date=today + timedelta(days=1), nightly_rate=50, currency='USD')
        refused = self.call('delete', reverse('room_detail', args=[self.room.id]))
        self.assertEqual(refused.status_code, 409)
        empty = Room.objects.get(establishment=self.hotel, number='102')
        self.assertEqual(self.call('delete', reverse('room_detail', args=[empty.id])).status_code, 200)
        self.assertFalse(Room.objects.filter(id=empty.id).exists())
        self.assertEqual(self.client.delete(reverse('room_detail', args=[self.room.id])).status_code, 401)
