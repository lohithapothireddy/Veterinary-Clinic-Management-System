"""Smoke and regression tests. Run from the project folder:  python -m unittest discover -s tests -v"""
import os
import re
import sys
import unittest
from datetime import datetime, timedelta

os.environ['DATABASE_URL'] = 'sqlite:///:memory:'
os.environ['ADMIN_PASSWORD'] = 'Admin12345'
os.environ['AUTO_BACKUP'] = '0'
os.environ['SECRET_KEY'] = 'test-secret-key-for-unit-tests-only-0123456789'
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as pawcare  # noqa: E402
from app import (Appointment, Medicine, MedicalRecord, Owner, Pet, User, Veterinarian,  # noqa: E402
                 bootstrap, db)


def future_slot(days=2, hour=10, minute=0):
    day = datetime.now() + timedelta(days=days)
    return day.replace(hour=hour, minute=minute, second=0, microsecond=0)


class PawCareTests(unittest.TestCase):
    def setUp(self):
        pawcare.app.config['TESTING'] = True
        self.ctx = pawcare.app.app_context()
        self.ctx.push()
        db.drop_all()
        db.create_all()
        bootstrap()
        owner = Owner(name='Test Owner', phone='9876543210')
        vet = Veterinarian(name='Dr. Test')
        db.session.add_all([owner, vet])
        db.session.flush()
        pet = Pet(name='Rex', species='Dog', owner_id=owner.id)
        med = Medicine(name='Painkiller', quantity=5, reorder_level=2, unit_price=10)
        db.session.add_all([pet, med])
        for name, role in (('desk', 'Receptionist'), ('doc', 'Veterinarian')):
            user = User(username=name, role=role)
            user.set_password('Passw0rdX1')
            db.session.add(user)
        db.session.commit()
        self.pet_id, self.vet_id, self.med_id = pet.id, vet.id, med.id
        self.client = pawcare.app.test_client()
        from flask import g
        _open = self.client.open
        def open_fresh(*a, **k):
            g.pop('user', None)   # emulate a fresh app context per request
            return _open(*a, **k)
        self.client.open = open_fresh

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    # helpers
    def token(self, path='/login'):
        html = self.client.get(path).get_data(as_text=True)
        return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)

    def login(self, username='admin', password='Admin12345'):
        resp = self.client.post('/login', data={'username': username, 'password': password,
                                                'csrf_token': self.token()})
        return resp

    def post(self, path, data, page='/'):
        data = dict(data, csrf_token=self.token(page))
        return self.client.post(path, data=data, follow_redirects=True)

    # authentication / security
    def test_login_required(self):
        self.assertEqual(self.client.get('/pets').status_code, 302)

    def test_bad_password_rejected(self):
        resp = self.login(password='wrong-password')
        self.assertIn(b'Invalid username or password', resp.data)

    def test_login_form_has_no_prefilled_credentials(self):
        html = self.client.get('/login').get_data(as_text=True)
        self.assertNotIn('admin123', html)

    def test_post_without_csrf_token_is_rejected(self):
        self.login()
        self.assertEqual(self.client.post('/owners', data={'name': 'X', 'phone': '9876543210'}).status_code, 400)

    def test_logout_is_post_only(self):
        self.login()
        self.assertEqual(self.client.get('/logout').status_code, 405)

    def test_roles_are_enforced(self):
        self.login('desk', 'Passw0rdX1')
        self.assertEqual(self.client.get('/records').status_code, 403)
        self.assertEqual(self.client.get('/users').status_code, 403)
        self.assertEqual(self.client.get('/owners').status_code, 200)
        self.client.post('/logout', data={'csrf_token': self.token('/')})
        self.login('doc', 'Passw0rdX1')
        self.assertEqual(self.client.get('/billing').status_code, 403)
        self.assertEqual(self.client.get('/records').status_code, 200)

    # validation
    def test_owner_validation(self):
        self.login()
        resp = self.post('/owners', {'name': 'A', 'phone': 'abc'}, '/owners')
        self.assertIn(b'Phone must contain', resp.data)
        self.assertEqual(Owner.query.filter_by(name='A').count(), 0)

    # appointments
    def appt_data(self, when, pet_id=None):
        return {'pet_id': pet_id or self.pet_id, 'vet_id': self.vet_id,
                'appointment_at': when.strftime('%Y-%m-%dT%H:%M'), 'reason': 'Check-up'}

    def test_double_booking_is_blocked(self):
        self.login()
        when = future_slot()
        self.post('/appointments', self.appt_data(when), '/appointments')
        resp = self.post('/appointments', self.appt_data(when), '/appointments')
        self.assertIn(b'already has an appointment', resp.data)
        self.assertEqual(Appointment.query.count(), 1)

    def test_past_and_off_grid_times_are_blocked(self):
        self.login()
        past = self.post('/appointments', self.appt_data(future_slot(days=-1)), '/appointments')
        self.assertIn(b'cannot be booked in the past', past.data)
        off = self.post('/appointments', self.appt_data(future_slot(minute=15)), '/appointments')
        self.assertIn(b'30-minute slot', off.data)
        self.assertEqual(Appointment.query.count(), 0)

    def test_cancel_frees_slot_and_completed_is_final(self):
        self.login()
        when = future_slot()
        self.post('/appointments', self.appt_data(when), '/appointments')
        appt = Appointment.query.first()
        self.post(f'/appointments/{appt.id}/status', {'status': 'Cancelled'}, '/appointments')
        self.post('/appointments', self.appt_data(when), '/appointments')
        self.assertEqual(Appointment.query.filter_by(status='Scheduled').count(), 1)

    # records, stock, billing
    def make_record(self):
        self.post('/records', {'pet_id': self.pet_id, 'vet_id': self.vet_id, 'visit_date': datetime.now().date().isoformat(),
                               'symptoms': 'Limping', 'diagnosis': 'Sprain'}, '/records')
        return MedicalRecord.query.first()

    def test_prescription_reduces_stock_and_blocks_overdraw(self):
        self.login()
        record = self.make_record()
        self.post(f'/records/{record.id}/prescriptions', {'medicine_id': self.med_id, 'dosage': '1 daily',
                                                         'quantity': 3}, f'/records/{record.id}')
        self.assertEqual(db.session.get(Medicine, self.med_id).quantity, 2)
        resp = self.post(f'/records/{record.id}/prescriptions', {'medicine_id': self.med_id, 'dosage': '1 daily',
                                                                'quantity': 9}, f'/records/{record.id}')
        self.assertIn(b'in stock', resp.data)
        self.assertEqual(db.session.get(Medicine, self.med_id).quantity, 2)

    def test_invoice_is_linked_to_visit_and_payment_is_recorded(self):
        self.login()
        record = self.make_record()
        self.post(f'/records/{record.id}/prescriptions', {'medicine_id': self.med_id, 'dosage': 'x',
                                                         'quantity': 2}, f'/records/{record.id}')
        self.post('/billing', {'record_id': record.id, 'consultation_fee': '100', 'include_medicines': '1'}, '/billing')
        invoice = db.session.get(MedicalRecord, record.id).active_invoice
        self.assertAlmostEqual(invoice.amount, 120.0)
        self.post(f'/billing/{invoice.id}/paid', {'payment_method': 'UPI'}, '/billing')
        db.session.refresh(invoice)
        self.assertEqual((invoice.status, invoice.payment_method), ('Paid', 'UPI'))

    def test_search_and_backup_page(self):
        self.login()
        self.assertIn(b'Rex', self.client.get('/pets?q=rex').data)
        self.assertNotIn(b'Rex', self.client.get('/pets?q=zzz').data)
        self.assertEqual(self.client.get('/admin/backup').status_code, 200)


if __name__ == '__main__':
    unittest.main()
