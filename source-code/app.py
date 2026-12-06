"""PawCare - Veterinary Clinic Management System (Professional Edition, revised).

Educational prototype. See README.md for setup, roles, security notes and the
list of known limitations.
"""
import os
import re
import secrets
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from functools import wraps

import click
from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_file, session, url_for)
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import inspect, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload
from werkzeug.security import check_password_hash, generate_password_hash

import backup_utils
import validators as val
from validators import ValidationError

try:  # optional: load settings from a local .env file
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'))
except ImportError:  # pragma: no cover
    pass


def env_flag(name, default=False):
    return os.getenv(name, str(default)).strip().lower() in ('1', 'true', 'yes', 'on')


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
app = Flask(__name__)

_secret = os.getenv('SECRET_KEY', '').strip()
if not _secret or _secret.startswith('replace-with'):
    _secret = secrets.token_hex(32)
    app.logger.warning('SECRET_KEY is not set: using a temporary random key. '
                       'Sessions will be reset whenever the server restarts.')

app.config.update(
    SECRET_KEY=_secret,
    SQLALCHEMY_DATABASE_URI=os.getenv('DATABASE_URL', 'sqlite:///pawcare.db'),
    SQLALCHEMY_TRACK_MODIFICATIONS=False,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=env_flag('SESSION_COOKIE_SECURE'),
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    MAX_CONTENT_LENGTH=1024 * 1024,
    BACKUP_DIR=os.getenv('BACKUP_DIR', os.path.join(os.path.dirname(os.path.abspath(__file__)), 'backups')),
    AUTO_BACKUP=env_flag('AUTO_BACKUP', True),
    STOCK_DEDUCTION=env_flag('STOCK_DEDUCTION', True),
)
db = SQLAlchemy(app)

ROLES = ('Admin', 'Receptionist', 'Veterinarian')
SPECIES = ('Dog', 'Cat', 'Bird', 'Rabbit', 'Other')
SEX = ('Male', 'Female', 'Unknown')
APPT_STATUSES = ('Scheduled', 'Completed', 'Cancelled')
APPT_TRANSITIONS = {'Scheduled': ('Completed', 'Cancelled'),
                    'Cancelled': ('Scheduled',),
                    'Completed': ()}
PAYMENT_METHODS = ('Cash', 'UPI', 'Card', 'Bank transfer', 'Other')
SLOT_MINUTES = 30
PER_PAGE = 15

# area -> (roles allowed to view (GET), roles allowed to change data (POST))
_ALL = set(ROLES)
AREAS = {
    'owners': (_ALL, {'Admin', 'Receptionist'}),
    'pets': (_ALL, {'Admin', 'Receptionist'}),
    'veterinarians': (_ALL, {'Admin'}),
    'appointments': (_ALL, {'Admin', 'Receptionist'}),
    'appointment_status': (_ALL, _ALL),
    'records': ({'Admin', 'Veterinarian'}, {'Admin', 'Veterinarian'}),
    'vaccinations': (_ALL, {'Admin', 'Veterinarian'}),
    'medicines': (_ALL, {'Admin'}),
    'billing': ({'Admin', 'Receptionist'}, {'Admin', 'Receptionist'}),
    'reports': ({'Admin'}, {'Admin'}),
    'users': ({'Admin'}, {'Admin'}),
    'backup': ({'Admin'}, {'Admin'}),
}


# --------------------------------------------------------------------------
# Models
# --------------------------------------------------------------------------
class User(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(30), nullable=False, default='Receptionist')
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_on = db.Column(db.Date, default=date.today)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Owner(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(30), nullable=False)
    email = db.Column(db.String(120))
    address = db.Column(db.String(250))
    pets = db.relationship('Pet', back_populates='owner', lazy=True)


class Veterinarian(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    specialization = db.Column(db.String(120), default='General Practice')
    phone = db.Column(db.String(30))
    email = db.Column(db.String(120))
    active = db.Column(db.Boolean, nullable=False, default=True)


class Pet(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    species = db.Column(db.String(60), nullable=False)
    breed = db.Column(db.String(100))
    sex = db.Column(db.String(20))
    birth_date = db.Column(db.Date)
    owner_id = db.Column(db.Integer, db.ForeignKey('owner.id'), nullable=False)
    notes = db.Column(db.Text)
    owner = db.relationship('Owner', back_populates='pets')

    @property
    def age_text(self):
        if not self.birth_date:
            return 'Age not set'
        days = (date.today() - self.birth_date).days
        if days < 0:
            return 'Age not set'
        years, rem = divmod(days, 365)
        if years:
            return f'{years} yr' + ('s' if years != 1 else '')
        months = rem // 30
        return f'{months} mo' if months else f'{rem} days'


class Appointment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    pet_id = db.Column(db.Integer, db.ForeignKey('pet.id'), nullable=False)
    vet_id = db.Column(db.Integer, db.ForeignKey('veterinarian.id'), nullable=False)
    appointment_at = db.Column(db.DateTime, nullable=False)
    reason = db.Column(db.String(250))
    status = db.Column(db.String(30), nullable=False, default='Scheduled')
    # "vet:YYYYMMDDHHMM" while the slot is held, NULL once cancelled. The UNIQUE
    # constraint makes double booking impossible even for simultaneous requests.
    slot_key = db.Column(db.String(40), unique=True)
    pet = db.relationship('Pet')
    vet = db.relationship('Veterinarian')


class MedicalRecord(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    pet_id = db.Column(db.Integer, db.ForeignKey('pet.id'), nullable=False)
    vet_id = db.Column(db.Integer, db.ForeignKey('veterinarian.id'), nullable=False)
    appointment_id = db.Column(db.Integer, db.ForeignKey('appointment.id'))
    visit_date = db.Column(db.Date, nullable=False, default=date.today)
    symptoms = db.Column(db.Text)
    diagnosis = db.Column(db.Text)
    treatment = db.Column(db.Text)
    notes = db.Column(db.Text)
    pet = db.relationship('Pet')
    vet = db.relationship('Veterinarian')
    appointment = db.relationship('Appointment')
    prescriptions = db.relationship('Prescription', backref='record', cascade='all, delete-orphan',
                                    order_by='Prescription.id')
    invoices = db.relationship('Invoice', backref='record')

    @property
    def active_invoice(self):
        return next((i for i in self.invoices if i.status != 'Cancelled'), None)


class Medicine(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    category = db.Column(db.String(80))
    quantity = db.Column(db.Integer, nullable=False, default=0)
    reorder_level = db.Column(db.Integer, nullable=False, default=10)
    unit_price = db.Column(db.Float, nullable=False, default=0)

    @property
    def is_low(self):
        return self.quantity <= self.reorder_level


class Prescription(db.Model):
    """Junction between a visit and a medicine (many-to-many, as in the ERD)."""
    id = db.Column(db.Integer, primary_key=True)
    record_id = db.Column(db.Integer, db.ForeignKey('medical_record.id'), nullable=False)
    medicine_id = db.Column(db.Integer, db.ForeignKey('medicine.id'), nullable=False)
    dosage = db.Column(db.String(120), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    unit_price = db.Column(db.Float, nullable=False, default=0)  # price at time of prescribing
    medicine = db.relationship('Medicine')

    @property
    def line_total(self):
        return round(self.quantity * self.unit_price, 2)


class Vaccination(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    pet_id = db.Column(db.Integer, db.ForeignKey('pet.id'), nullable=False)
    vaccine = db.Column(db.String(120), nullable=False)
    given_on = db.Column(db.Date, nullable=False)
    due_on = db.Column(db.Date)
    pet = db.relationship('Pet')

    @property
    def state(self):
        if not self.due_on:
            return 'Not set'
        days = (self.due_on - date.today()).days
        if days < 0:
            return 'Overdue'
        return 'Due soon' if days <= 14 else 'Up to date'


class Invoice(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    record_id = db.Column(db.Integer, db.ForeignKey('medical_record.id'), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    description = db.Column(db.String(250))
    status = db.Column(db.String(30), nullable=False, default='Unpaid')  # Unpaid / Paid / Cancelled
    payment_method = db.Column(db.String(30))
    payment_date = db.Column(db.Date)
    created_on = db.Column(db.Date, default=date.today)

    @property
    def pet(self):
        return self.record.pet

    @property
    def owner(self):
        return self.record.pet.owner


# --------------------------------------------------------------------------
# Authentication, authorization and CSRF
# --------------------------------------------------------------------------
def current_user():
    if not hasattr(g, 'user'):
        user_id = session.get('user_id')
        user = db.session.get(User, user_id) if user_id else None
        g.user = user if user is not None and user.active else None
    return g.user


def can_view(area):
    user = current_user()
    return bool(user) and user.role in AREAS[area][0]


def can_write(area):
    user = current_user()
    return bool(user) and user.role in AREAS[area][1]


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if current_user() is None:
            session.clear()
            return redirect(url_for('login'))
        return fn(*args, **kwargs)
    return wrapper


def access(area, write=False):
    """Server-side role check. GET needs view rights, other methods need write rights.
    Pass write=True for pages (such as edit forms) that always need write rights."""
    view_roles, write_roles = AREAS[area]

    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = current_user()
            if user is None:
                session.clear()
                return redirect(url_for('login'))
            reading = request.method in ('GET', 'HEAD') and not write
            if user.role not in (view_roles if reading else write_roles):
                abort(403)
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def csrf_token():
    if '_csrf' not in session:
        session['_csrf'] = secrets.token_hex(16)
    return session['_csrf']


@app.before_request
def csrf_protect():
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
        sent = request.form.get('csrf_token', '').encode()
        expected = session.get('_csrf', '').encode()
        if not expected or not secrets.compare_digest(sent, expected):
            abort(400)


@app.after_request
def security_headers(response):
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'DENY')
    response.headers.setdefault('Referrer-Policy', 'same-origin')
    if session.get('user_id'):
        response.headers.setdefault('Cache-Control', 'no-store')
    return response


# Login throttling (in memory, per process): 5 failures per user+IP or 20 per IP, 5 minute lock.
_FAILED = defaultdict(list)
_LOCK_SECONDS = 300
_DUMMY_HASH = generate_password_hash('not-a-real-password')


def _recent_failures(key):
    cutoff = time.time() - _LOCK_SECONDS
    _FAILED[key] = [t for t in _FAILED[key] if t > cutoff]
    return len(_FAILED[key])


def _login_locked(username):
    ip = request.remote_addr or 'unknown'
    return _recent_failures((ip, username.lower())) >= 5 or _recent_failures((ip, '*')) >= 20


def _record_failure(username):
    ip = request.remote_addr or 'unknown'
    now = time.time()
    _FAILED[(ip, username.lower())].append(now)
    _FAILED[(ip, '*')].append(now)


# --------------------------------------------------------------------------
# Template helpers
# --------------------------------------------------------------------------
def page_url(number):
    args = request.args.to_dict()
    args['page'] = number
    return url_for(request.endpoint, **{**(request.view_args or {}), **args})


def page_number():
    return max(request.args.get('page', 1, type=int), 1)


def paginate(query):
    return query.paginate(page=page_number(), per_page=PER_PAGE, error_out=False)


def like_pattern(q):
    escaped = q.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return f'%{escaped}%'


def search_term():
    return (request.args.get('q') or '').strip()[:80]


def field(name, label, kind='text', *, required=False, options=None, blank=False, **attrs):
    return {'name': name, 'label': label, 'kind': kind, 'required': required,
            'options': options or [], 'blank': blank, 'attrs': attrs}


app.add_template_global(csrf_token)
app.add_template_global(page_url)
app.add_template_global(can_view)
app.add_template_global(can_write)
app.add_template_global(current_user)
app.add_template_global(lambda: date.today(), name='today')


@app.errorhandler(400)
def bad_request(_error):
    return render_template('error.html', code=400, title='Request could not be verified',
                           message='Your form expired or was invalid. Go back, reload the page and try again.'), 400


@app.errorhandler(403)
def forbidden(_error):
    return render_template('error.html', code=403, title='Access denied',
                           message='Your role does not have permission to use this page.'), 403


@app.errorhandler(404)
def not_found(_error):
    return render_template('error.html', code=404, title='Page not found',
                           message='The page or record you asked for does not exist.'), 404


@app.errorhandler(500)
def server_error(_error):
    db.session.rollback()
    return render_template('error.html', code=500, title='Something went wrong',
                           message='The error has been logged. Please try again or contact the administrator.'), 500


# --------------------------------------------------------------------------
# Login / logout / account
# --------------------------------------------------------------------------
@app.route('/login', methods=['GET', 'POST'])
def login():
    if current_user() is not None:
        return redirect(url_for('dashboard'))
    if request.method == 'POST':
        username = (request.form.get('username') or '').strip()[:80]
        password = request.form.get('password') or ''
        if _login_locked(username):
            flash('Too many failed attempts. Please wait a few minutes and try again.', 'error')
        else:
            user = User.query.filter_by(username=username).first()
            if user is None:
                check_password_hash(_DUMMY_HASH, password)  # keep timing similar
            if user is not None and user.active and user.check_password(password):
                _FAILED.pop((request.remote_addr or 'unknown', username.lower()), None)
                session.clear()
                session['user_id'] = user.id
                session.permanent = True
                return redirect(url_for('dashboard'))
            _record_failure(username)
            flash('Invalid username or password.', 'error')
    return render_template('login.html')


@app.route('/logout', methods=['POST'])
def logout():
    session.clear()
    flash('You have been signed out.', 'success')
    return redirect(url_for('login'))


@app.route('/account/password', methods=['GET', 'POST'])
@login_required
def account_password():
    fields = [field('current', 'Current password', 'password', required=True, autocomplete='current-password'),
              field('new', 'New password (8+ characters, letters and digits)', 'password', required=True,
                    autocomplete='new-password'),
              field('confirm', 'Confirm new password', 'password', required=True, autocomplete='new-password')]
    if request.method == 'POST':
        user = current_user()
        try:
            if not user.check_password(request.form.get('current') or ''):
                raise ValidationError('Current password is incorrect.')
            new = val.password(request.form.get('new'), 'New password')
            if new != request.form.get('confirm'):
                raise ValidationError('Confirm new password: the two passwords do not match.')
            user.set_password(new)
            db.session.commit()
            flash('Password updated.', 'success')
            return redirect(url_for('dashboard'))
        except ValidationError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    return render_template('edit.html', title='Change password', eyebrow='ACCOUNT', fields=fields, values={},
                           button='Update password', back=url_for('dashboard'))


# --------------------------------------------------------------------------
# Dashboard
# --------------------------------------------------------------------------
def due_vaccinations(horizon_days=14, limit=None):
    """Overdue or soon-due vaccinations, ignoring ones already renewed by a newer dose."""
    horizon = date.today() + timedelta(days=horizon_days)
    candidates = (Vaccination.query.options(joinedload(Vaccination.pet))
                  .filter(Vaccination.due_on.is_not(None), Vaccination.due_on <= horizon)
                  .order_by(Vaccination.due_on).limit(300).all())
    result = []
    for item in candidates:
        renewed = Vaccination.query.filter(Vaccination.pet_id == item.pet_id,
                                           Vaccination.vaccine == item.vaccine,
                                           Vaccination.given_on > item.given_on).first()
        if renewed is None:
            result.append(item)
    return result[:limit] if limit else result


@app.route('/')
@login_required
def dashboard():
    today = date.today()
    start = datetime.combine(today, datetime.min.time())
    end = start + timedelta(days=1)
    todays = (Appointment.query.filter(Appointment.appointment_at >= start, Appointment.appointment_at < end,
                                       Appointment.status != 'Cancelled').count())
    upcoming = (Appointment.query.options(joinedload(Appointment.pet), joinedload(Appointment.vet))
                .filter(Appointment.appointment_at >= datetime.now(), Appointment.status == 'Scheduled')
                .order_by(Appointment.appointment_at).limit(6).all())
    low_stock = Medicine.query.filter(Medicine.quantity <= Medicine.reorder_level).order_by(Medicine.quantity).limit(6).all()
    invoices = []
    if can_view('billing'):
        invoices = Invoice.query.order_by(Invoice.created_on.desc(), Invoice.id.desc()).limit(5).all()
    return render_template('dashboard.html', pets=Pet.query.count(), owners=Owner.query.count(),
                           vets=Veterinarian.query.filter_by(active=True).count(), todays=todays,
                           upcoming=upcoming, low_stock=low_stock, vaccinations_due=due_vaccinations(limit=5),
                           invoices=invoices)


# --------------------------------------------------------------------------
# Owners
# --------------------------------------------------------------------------
OWNER_FIELDS = [field('name', 'Owner name', required=True, maxlength=120),
                field('phone', 'Phone', 'tel', required=True, maxlength=30),
                field('email', 'Email', 'email', maxlength=120),
                field('address', 'Address', maxlength=250)]


def owner_data(form):
    return {'name': val.text(form.get('name'), 'Owner name', required=True, max_len=120),
            'phone': val.phone(form.get('phone')),
            'email': val.email(form.get('email')),
            'address': val.text(form.get('address'), 'Address', max_len=250)}


@app.route('/owners', methods=['GET', 'POST'])
@access('owners')
def owners():
    values = {}
    if request.method == 'POST':
        values = request.form
        try:
            db.session.add(Owner(**owner_data(request.form)))
            db.session.commit()
            flash('Owner added.', 'success')
            return redirect(url_for('owners'))
        except ValidationError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    q = search_term()
    query = Owner.query
    if q:
        pat = like_pattern(q)
        query = query.filter(or_(Owner.name.ilike(pat, escape='\\'), Owner.phone.ilike(pat, escape='\\'),
                                 Owner.email.ilike(pat, escape='\\')))
    return render_template('owners.html', pg=paginate(query.order_by(Owner.name)), q=q,
                           fields=OWNER_FIELDS, values=values)


@app.route('/owners/<int:item_id>/edit', methods=['GET', 'POST'])
@access('owners', write=True)
def owner_edit(item_id):
    owner = db.get_or_404(Owner, item_id)
    values = {'name': owner.name, 'phone': owner.phone, 'email': owner.email or '', 'address': owner.address or ''}
    if request.method == 'POST':
        values = request.form
        try:
            for key, value in owner_data(request.form).items():
                setattr(owner, key, value)
            db.session.commit()
            flash('Owner updated.', 'success')
            return redirect(url_for('owners'))
        except ValidationError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    return render_template('edit.html', title='Edit owner', eyebrow='DIRECTORY', fields=OWNER_FIELDS,
                           values=values, button='Save changes', back=url_for('owners'))


# --------------------------------------------------------------------------
# Pets
# --------------------------------------------------------------------------
def pet_fields():
    owner_options = [(o.id, f'{o.name} · {o.phone}') for o in Owner.query.order_by(Owner.name).limit(500).all()]
    return [field('name', 'Pet name', required=True, maxlength=100),
            field('species', 'Species', 'select', required=True, options=[(s, s) for s in SPECIES]),
            field('breed', 'Breed', maxlength=100),
            field('sex', 'Sex', 'select', options=[(s, s) for s in SEX]),
            field('birth_date', 'Date of birth', 'date', max=date.today().isoformat()),
            field('owner_id', 'Owner', 'select', required=True, blank=True, options=owner_options),
            field('notes', 'Notes', maxlength=1000)]


def pet_data(form):
    owner_id = val.integer(form.get('owner_id'), 'Owner', minimum=1)
    if db.session.get(Owner, owner_id) is None:
        raise ValidationError('Owner: select a valid owner.')
    born = val.parse_date(form.get('birth_date'), 'Date of birth', required=False)
    if born and born > date.today():
        raise ValidationError('Date of birth cannot be in the future.')
    return {'name': val.text(form.get('name'), 'Pet name', required=True, max_len=100),
            'species': val.choice(form.get('species'), 'Species', SPECIES),
            'breed': val.text(form.get('breed'), 'Breed', max_len=100),
            'sex': val.choice(form.get('sex'), 'Sex', SEX, required=False, default='Unknown'),
            'birth_date': born, 'owner_id': owner_id,
            'notes': val.text(form.get('notes'), 'Notes', max_len=1000)}


@app.route('/pets', methods=['GET', 'POST'])
@access('pets')
def pets():
    values = {}
    if request.method == 'POST':
        values = request.form
        try:
            db.session.add(Pet(**pet_data(request.form)))
            db.session.commit()
            flash('Pet profile created.', 'success')
            return redirect(url_for('pets'))
        except ValidationError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    q = search_term()
    query = Pet.query.options(joinedload(Pet.owner)).join(Owner, Pet.owner_id == Owner.id)
    if q:
        pat = like_pattern(q)
        query = query.filter(or_(Pet.name.ilike(pat, escape='\\'), Pet.breed.ilike(pat, escape='\\'),
                                 Pet.species.ilike(pat, escape='\\'), Owner.name.ilike(pat, escape='\\'),
                                 Owner.phone.ilike(pat, escape='\\')))
    return render_template('pets.html', pg=paginate(query.order_by(Pet.name)), q=q, fields=pet_fields(),
                           values=values, has_owners=Owner.query.first() is not None)


@app.route('/pets/<int:item_id>')
@access('pets')
def pet_detail(item_id):
    pet = db.get_or_404(Pet, item_id)
    appointments = (Appointment.query.options(joinedload(Appointment.vet)).filter_by(pet_id=pet.id)
                    .order_by(Appointment.appointment_at.desc()).limit(20).all())
    vaccinations = Vaccination.query.filter_by(pet_id=pet.id).order_by(Vaccination.given_on.desc()).all()
    records = invoices = []
    if can_view('records'):
        records = (MedicalRecord.query.options(joinedload(MedicalRecord.vet)).filter_by(pet_id=pet.id)
                   .order_by(MedicalRecord.visit_date.desc(), MedicalRecord.id.desc()).all())
    if can_view('billing'):
        invoices = (Invoice.query.join(MedicalRecord, Invoice.record_id == MedicalRecord.id)
                    .filter(MedicalRecord.pet_id == pet.id).order_by(Invoice.id.desc()).all())
    return render_template('pet_detail.html', pet=pet, appointments=appointments, vaccinations=vaccinations,
                           records=records, invoices=invoices)


@app.route('/pets/<int:item_id>/edit', methods=['GET', 'POST'])
@access('pets', write=True)
def pet_edit(item_id):
    pet = db.get_or_404(Pet, item_id)
    values = {'name': pet.name, 'species': pet.species, 'breed': pet.breed or '', 'sex': pet.sex or 'Unknown',
              'birth_date': pet.birth_date.isoformat() if pet.birth_date else '', 'owner_id': pet.owner_id,
              'notes': pet.notes or ''}
    if request.method == 'POST':
        values = request.form
        try:
            for key, value in pet_data(request.form).items():
                setattr(pet, key, value)
            db.session.commit()
            flash('Pet updated.', 'success')
            return redirect(url_for('pet_detail', item_id=pet.id))
        except ValidationError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    return render_template('edit.html', title=f'Edit {pet.name}', eyebrow='PATIENT DIRECTORY', fields=pet_fields(),
                           values=values, button='Save changes', back=url_for('pet_detail', item_id=pet.id))


# --------------------------------------------------------------------------
# Veterinarians
# --------------------------------------------------------------------------
VET_FIELDS = [field('name', 'Full name', required=True, maxlength=120),
              field('specialization', 'Specialization', maxlength=120),
              field('phone', 'Phone', 'tel', maxlength=30),
              field('email', 'Email', 'email', maxlength=120)]


def vet_data(form):
    return {'name': val.text(form.get('name'), 'Full name', required=True, max_len=120),
            'specialization': val.text(form.get('specialization'), 'Specialization', max_len=120) or 'General Practice',
            'phone': val.phone(form.get('phone'), required=False),
            'email': val.email(form.get('email'))}


@app.route('/veterinarians', methods=['GET', 'POST'])
@access('veterinarians')
def veterinarians():
    values = {}
    if request.method == 'POST':
        values = request.form
        try:
            db.session.add(Veterinarian(**vet_data(request.form)))
            db.session.commit()
            flash('Veterinarian added.', 'success')
            return redirect(url_for('veterinarians'))
        except ValidationError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    q = search_term()
    query = Veterinarian.query
    if q:
        pat = like_pattern(q)
        query = query.filter(or_(Veterinarian.name.ilike(pat, escape='\\'),
                                 Veterinarian.specialization.ilike(pat, escape='\\')))
    return render_template('vets.html', pg=paginate(query.order_by(Veterinarian.active.desc(), Veterinarian.name)),
                           q=q, fields=VET_FIELDS, values=values)


@app.route('/veterinarians/<int:item_id>/edit', methods=['GET', 'POST'])
@access('veterinarians', write=True)
def vet_edit(item_id):
    vet = db.get_or_404(Veterinarian, item_id)
    values = {'name': vet.name, 'specialization': vet.specialization or '', 'phone': vet.phone or '',
              'email': vet.email or ''}
    if request.method == 'POST':
        values = request.form
        try:
            for key, value in vet_data(request.form).items():
                setattr(vet, key, value)
            db.session.commit()
            flash('Veterinarian updated.', 'success')
            return redirect(url_for('veterinarians'))
        except ValidationError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    return render_template('edit.html', title='Edit veterinarian', eyebrow='DIRECTORY', fields=VET_FIELDS,
                           values=values, button='Save changes', back=url_for('veterinarians'))


@app.route('/veterinarians/<int:item_id>/toggle', methods=['POST'])
@access('veterinarians')
def vet_toggle(item_id):
    vet = db.get_or_404(Veterinarian, item_id)
    vet.active = not vet.active
    db.session.commit()
    flash(f'{vet.name} is now {"active" if vet.active else "inactive"}.', 'success')
    return redirect(url_for('veterinarians'))


# --------------------------------------------------------------------------
# Appointments
# --------------------------------------------------------------------------
def slot_key_for(vet_id, when):
    return f'{vet_id}:{when:%Y%m%d%H%M}'


def validate_slot(when):
    now = datetime.now()
    if when < now:
        raise ValidationError('Date and time: appointments cannot be booked in the past.')
    if when > now + timedelta(days=365):
        raise ValidationError('Date and time: appointments can be booked at most one year ahead.')
    if when.minute % SLOT_MINUTES:
        raise ValidationError(f'Date and time: choose a {SLOT_MINUTES}-minute slot, for example 10:00 or 10:30.')


def check_availability(pet_id, vet_id, when, exclude_id=None):
    taken = Appointment.query.filter_by(slot_key=slot_key_for(vet_id, when))
    busy = Appointment.query.filter(Appointment.pet_id == pet_id, Appointment.appointment_at == when,
                                    Appointment.status != 'Cancelled')
    if exclude_id:
        taken = taken.filter(Appointment.id != exclude_id)
        busy = busy.filter(Appointment.id != exclude_id)
    if taken.first() is not None:
        raise ValidationError('That veterinarian already has an appointment in this slot. '
                              'Choose another time or veterinarian.')
    if busy.first() is not None:
        raise ValidationError('This pet already has an appointment at that time.')


def commit_or_slot_error():
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        raise ValidationError('That slot was just taken by another booking. Please choose a different time.') from None


def appointment_fields(with_pet=True):
    vets = Veterinarian.query.filter_by(active=True).order_by(Veterinarian.name).all()
    fields = []
    if with_pet:
        pets_ = Pet.query.options(joinedload(Pet.owner)).order_by(Pet.name).limit(500).all()
        fields.append(field('pet_id', 'Pet', 'select', required=True, blank=True,
                            options=[(p.id, f'{p.name} · {p.owner.name}') for p in pets_]))
    fields += [field('vet_id', 'Veterinarian', 'select', required=True, blank=True,
                     options=[(v.id, v.name) for v in vets]),
               field('appointment_at', 'Date and time', 'datetime-local', required=True,
                     min=datetime.now().strftime('%Y-%m-%dT%H:%M'), step=SLOT_MINUTES * 60)]
    if with_pet:
        fields.append(field('reason', 'Reason for visit', placeholder='Routine check-up', maxlength=250))
    return fields


def read_vet(form):
    vet = db.session.get(Veterinarian, val.integer(form.get('vet_id'), 'Veterinarian', minimum=1))
    if vet is None or not vet.active:
        raise ValidationError('Veterinarian: select an active veterinarian.')
    return vet


@app.route('/appointments', methods=['GET', 'POST'])
@access('appointments')
def appointments():
    values = {}
    if request.method == 'POST':
        values = request.form
        try:
            pet = db.session.get(Pet, val.integer(request.form.get('pet_id'), 'Pet', minimum=1))
            if pet is None:
                raise ValidationError('Pet: select a valid pet.')
            vet = read_vet(request.form)
            when = val.parse_datetime(request.form.get('appointment_at'), 'Date and time')
            validate_slot(when)
            reason = val.text(request.form.get('reason'), 'Reason for visit', max_len=250)
            check_availability(pet.id, vet.id, when)
            db.session.add(Appointment(pet_id=pet.id, vet_id=vet.id, appointment_at=when, reason=reason,
                                       status='Scheduled', slot_key=slot_key_for(vet.id, when)))
            commit_or_slot_error()
            flash('Appointment scheduled.', 'success')
            return redirect(url_for('appointments'))
        except ValidationError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    q = search_term()
    status = request.args.get('status', '')
    status = status if status in APPT_STATUSES else ''
    day = None
    try:
        day = date.fromisoformat(request.args.get('date', ''))
    except ValueError:
        pass
    query = (Appointment.query.options(joinedload(Appointment.pet).joinedload(Pet.owner), joinedload(Appointment.vet))
             .join(Pet, Appointment.pet_id == Pet.id).join(Owner, Pet.owner_id == Owner.id)
             .join(Veterinarian, Appointment.vet_id == Veterinarian.id))
    if q:
        pat = like_pattern(q)
        query = query.filter(or_(Pet.name.ilike(pat, escape='\\'), Owner.name.ilike(pat, escape='\\'),
                                 Veterinarian.name.ilike(pat, escape='\\')))
    if status:
        query = query.filter(Appointment.status == status)
    if day:
        start = datetime.combine(day, datetime.min.time())
        query = query.filter(Appointment.appointment_at >= start, Appointment.appointment_at < start + timedelta(days=1))
    return render_template('appointments.html', pg=paginate(query.order_by(Appointment.appointment_at.desc())),
                           q=q, status=status, day=day.isoformat() if day else '', statuses=APPT_STATUSES,
                           transitions=APPT_TRANSITIONS, fields=appointment_fields(), values=values,
                           now=datetime.now())


@app.route('/appointments/<int:item_id>/status', methods=['POST'])
@access('appointment_status')
def appointment_status(item_id):
    appt = db.get_or_404(Appointment, item_id)
    try:
        new = val.choice(request.form.get('status'), 'Status', APPT_STATUSES)
        if new != appt.status:
            if new not in APPT_TRANSITIONS[appt.status]:
                raise ValidationError(f'A {appt.status.lower()} appointment cannot be changed to {new.lower()}.')
            if new == 'Scheduled':
                validate_slot(appt.appointment_at)
                check_availability(appt.pet_id, appt.vet_id, appt.appointment_at, exclude_id=appt.id)
                appt.slot_key = slot_key_for(appt.vet_id, appt.appointment_at)
            elif new == 'Cancelled':
                appt.slot_key = None
            appt.status = new
            commit_or_slot_error()
            flash('Appointment updated.', 'success')
    except ValidationError as exc:
        db.session.rollback()
        flash(str(exc), 'error')
    return redirect(url_for('appointments'))


@app.route('/appointments/<int:item_id>/reschedule', methods=['GET', 'POST'])
@access('appointments', write=True)
def appointment_reschedule(item_id):
    appt = db.get_or_404(Appointment, item_id)
    if appt.status != 'Scheduled':
        flash('Only scheduled appointments can be rescheduled.', 'error')
        return redirect(url_for('appointments'))
    values = {'vet_id': appt.vet_id, 'appointment_at': appt.appointment_at.strftime('%Y-%m-%dT%H:%M')}
    if request.method == 'POST':
        values = request.form
        try:
            vet = read_vet(request.form)
            when = val.parse_datetime(request.form.get('appointment_at'), 'Date and time')
            validate_slot(when)
            check_availability(appt.pet_id, vet.id, when, exclude_id=appt.id)
            appt.vet_id, appt.appointment_at = vet.id, when
            appt.slot_key = slot_key_for(vet.id, when)
            commit_or_slot_error()
            flash('Appointment rescheduled.', 'success')
            return redirect(url_for('appointments'))
        except ValidationError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    return render_template('edit.html', title=f'Reschedule {appt.pet.name}', eyebrow='SCHEDULING',
                           fields=appointment_fields(with_pet=False), values=values, button='Reschedule',
                           back=url_for('appointments'))


# --------------------------------------------------------------------------
# Medical records and prescriptions
# --------------------------------------------------------------------------
def record_fields():
    pets_ = Pet.query.options(joinedload(Pet.owner)).order_by(Pet.name).limit(500).all()
    vets = Veterinarian.query.filter_by(active=True).order_by(Veterinarian.name).all()
    appts = (Appointment.query.options(joinedload(Appointment.pet)).filter_by(status='Scheduled')
             .order_by(Appointment.appointment_at).limit(200).all())
    return [field('pet_id', 'Pet', 'select', required=True, blank=True,
                  options=[(p.id, f'{p.name} · {p.owner.name}') for p in pets_]),
            field('vet_id', 'Veterinarian', 'select', required=True, blank=True,
                  options=[(v.id, v.name) for v in vets]),
            field('appointment_id', 'Linked appointment (optional)', 'select', blank=True,
                  options=[(a.id, f'{a.pet.name} · {a.appointment_at:%d %b %Y, %I:%M %p}') for a in appts]),
            field('visit_date', 'Visit date', 'date', required=True, max=date.today().isoformat()),
            field('symptoms', 'Symptoms', 'textarea', required=True, rows=2),
            field('diagnosis', 'Diagnosis', 'textarea', required=True, rows=2),
            field('treatment', 'Treatment', 'textarea', rows=2),
            field('notes', 'Notes', 'textarea', rows=2)]


def clinical_data(form):
    return {'symptoms': val.text(form.get('symptoms'), 'Symptoms', required=True, max_len=2000),
            'diagnosis': val.text(form.get('diagnosis'), 'Diagnosis', required=True, max_len=2000),
            'treatment': val.text(form.get('treatment'), 'Treatment', max_len=2000),
            'notes': val.text(form.get('notes'), 'Notes', max_len=2000)}


@app.route('/records', methods=['GET', 'POST'])
@access('records')
def records():
    values = {'visit_date': date.today().isoformat()}
    if request.method == 'POST':
        values = request.form
        try:
            pet = db.session.get(Pet, val.integer(request.form.get('pet_id'), 'Pet', minimum=1))
            if pet is None:
                raise ValidationError('Pet: select a valid pet.')
            vet = read_vet(request.form)
            visit_date = val.parse_date(request.form.get('visit_date'), 'Visit date')
            if visit_date > date.today():
                raise ValidationError('Visit date cannot be in the future.')
            appt = None
            appt_id = val.integer(request.form.get('appointment_id'), 'Appointment', minimum=1, required=False)
            if appt_id:
                appt = db.session.get(Appointment, appt_id)
                if appt is None or appt.pet_id != pet.id:
                    raise ValidationError('Linked appointment: it must belong to the selected pet.')
            record = MedicalRecord(pet_id=pet.id, vet_id=vet.id, appointment_id=appt.id if appt else None,
                                   visit_date=visit_date, **clinical_data(request.form))
            db.session.add(record)
            if appt is not None and appt.status == 'Scheduled':
                appt.status = 'Completed'
            db.session.commit()
            flash('Medical record saved. You can now add prescriptions.', 'success')
            return redirect(url_for('record_detail', item_id=record.id))
        except ValidationError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    q = search_term()
    query = (MedicalRecord.query.options(joinedload(MedicalRecord.pet), joinedload(MedicalRecord.vet))
             .join(Pet, MedicalRecord.pet_id == Pet.id).join(Owner, Pet.owner_id == Owner.id))
    if q:
        pat = like_pattern(q)
        query = query.filter(or_(Pet.name.ilike(pat, escape='\\'), Owner.name.ilike(pat, escape='\\'),
                                 MedicalRecord.diagnosis.ilike(pat, escape='\\')))
    pg = paginate(query.order_by(MedicalRecord.visit_date.desc(), MedicalRecord.id.desc()))
    return render_template('records.html', pg=pg, q=q, fields=record_fields(), values=values)


@app.route('/records/<int:item_id>')
@access('records')
def record_detail(item_id):
    record = db.get_or_404(MedicalRecord, item_id)
    medicines_ = Medicine.query.order_by(Medicine.name).all()
    fields = [field('medicine_id', 'Medicine', 'select', required=True, blank=True,
                    options=[(m.id, f'{m.name} ({m.quantity} in stock)') for m in medicines_]),
              field('dosage', 'Dosage / instructions', required=True, maxlength=120, placeholder='1 tablet twice daily'),
              field('quantity', 'Quantity', 'number', required=True, min=1, max=1000)]
    return render_template('record_detail.html', record=record, fields=fields, values={'quantity': 1},
                           invoice=record.active_invoice, deduct=app.config['STOCK_DEDUCTION'])


@app.route('/records/<int:item_id>/edit', methods=['GET', 'POST'])
@access('records', write=True)
def record_edit(item_id):
    record = db.get_or_404(MedicalRecord, item_id)
    fields = [f for f in record_fields() if f['name'] in ('symptoms', 'diagnosis', 'treatment', 'notes')]
    values = {k: getattr(record, k) or '' for k in ('symptoms', 'diagnosis', 'treatment', 'notes')}
    if request.method == 'POST':
        values = request.form
        try:
            for key, value in clinical_data(request.form).items():
                setattr(record, key, value)
            db.session.commit()
            flash('Medical record updated.', 'success')
            return redirect(url_for('record_detail', item_id=record.id))
        except ValidationError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    return render_template('edit.html', title=f'Edit record: {record.pet.name}', eyebrow='CLINICAL CARE',
                           fields=fields, values=values, button='Save changes',
                           back=url_for('record_detail', item_id=record.id))


@app.route('/records/<int:item_id>/prescriptions', methods=['POST'])
@access('records')
def prescription_add(item_id):
    record = db.get_or_404(MedicalRecord, item_id)
    try:
        medicine = db.session.get(Medicine, val.integer(request.form.get('medicine_id'), 'Medicine', minimum=1))
        if medicine is None:
            raise ValidationError('Medicine: select a medicine from the stock list.')
        dosage = val.text(request.form.get('dosage'), 'Dosage', required=True, max_len=120)
        quantity = val.integer(request.form.get('quantity'), 'Quantity', minimum=1, maximum=1000)
        if app.config['STOCK_DEDUCTION']:
            changed = (Medicine.query.filter(Medicine.id == medicine.id, Medicine.quantity >= quantity)
                       .update({Medicine.quantity: Medicine.quantity - quantity}, synchronize_session=False))
            if not changed:
                raise ValidationError(f'{medicine.name}: only {medicine.quantity} in stock, '
                                      f'cannot prescribe {quantity}.')
        db.session.add(Prescription(record_id=record.id, medicine_id=medicine.id, dosage=dosage,
                                    quantity=quantity, unit_price=medicine.unit_price))
        db.session.commit()
        flash('Prescription added.', 'success')
    except ValidationError as exc:
        db.session.rollback()
        flash(str(exc), 'error')
    return redirect(url_for('record_detail', item_id=record.id))


@app.route('/prescriptions/<int:item_id>/delete', methods=['POST'])
@access('records')
def prescription_delete(item_id):
    rx = db.get_or_404(Prescription, item_id)
    record_id = rx.record_id
    if rx.record.active_invoice is not None:
        flash('This visit has already been invoiced; cancel the invoice before changing prescriptions.', 'error')
    else:
        if app.config['STOCK_DEDUCTION']:
            rx.medicine.quantity += rx.quantity  # return the stock
        db.session.delete(rx)
        db.session.commit()
        flash('Prescription removed and stock restored.', 'success')
    return redirect(url_for('record_detail', item_id=record_id))


# --------------------------------------------------------------------------
# Vaccinations
# --------------------------------------------------------------------------
def vaccination_data(form):
    given = val.parse_date(form.get('given_on'), 'Date given')
    due = val.parse_date(form.get('due_on'), 'Next due date', required=False)
    if given > date.today():
        raise ValidationError('Date given cannot be in the future.')
    if due and due < given:
        raise ValidationError('Next due date cannot be before the date given.')
    return {'vaccine': val.text(form.get('vaccine'), 'Vaccine', required=True, max_len=120),
            'given_on': given, 'due_on': due}


VACCINE_FIELDS = [field('vaccine', 'Vaccine', required=True, maxlength=120),
                  field('given_on', 'Date given', 'date', required=True, max=date.today().isoformat()),
                  field('due_on', 'Next due date', 'date')]


@app.route('/vaccinations', methods=['GET', 'POST'])
@access('vaccinations')
def vaccinations():
    pet_options = [(p.id, f'{p.name} · {p.owner.name}')
                   for p in Pet.query.options(joinedload(Pet.owner)).order_by(Pet.name).limit(500).all()]
    fields = [field('pet_id', 'Pet', 'select', required=True, blank=True, options=pet_options)] + VACCINE_FIELDS
    values = {}
    if request.method == 'POST':
        values = request.form
        try:
            pet = db.session.get(Pet, val.integer(request.form.get('pet_id'), 'Pet', minimum=1))
            if pet is None:
                raise ValidationError('Pet: select a valid pet.')
            db.session.add(Vaccination(pet_id=pet.id, **vaccination_data(request.form)))
            db.session.commit()
            flash('Vaccination saved.', 'success')
            return redirect(url_for('vaccinations'))
        except ValidationError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    q = search_term()
    only_due = request.args.get('filter') == 'due'
    if only_due:
        items, pg = due_vaccinations(horizon_days=14), None
    else:
        query = Vaccination.query.options(joinedload(Vaccination.pet).joinedload(Pet.owner)).join(
            Pet, Vaccination.pet_id == Pet.id)
        if q:
            pat = like_pattern(q)
            query = query.filter(or_(Pet.name.ilike(pat, escape='\\'), Vaccination.vaccine.ilike(pat, escape='\\')))
        pg = paginate(query.order_by(Vaccination.given_on.desc(), Vaccination.id.desc()))
        items = pg.items
    return render_template('vaccinations.html', pg=pg, items=items, q=q, only_due=only_due, fields=fields,
                           values=values)


@app.route('/vaccinations/<int:item_id>/edit', methods=['GET', 'POST'])
@access('vaccinations', write=True)
def vaccination_edit(item_id):
    item = db.get_or_404(Vaccination, item_id)
    values = {'vaccine': item.vaccine, 'given_on': item.given_on.isoformat(),
              'due_on': item.due_on.isoformat() if item.due_on else ''}
    if request.method == 'POST':
        values = request.form
        try:
            for key, value in vaccination_data(request.form).items():
                setattr(item, key, value)
            db.session.commit()
            flash('Vaccination updated.', 'success')
            return redirect(url_for('vaccinations'))
        except ValidationError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    return render_template('edit.html', title=f'Edit vaccination: {item.pet.name}', eyebrow='PREVENTIVE CARE',
                           fields=VACCINE_FIELDS, values=values, button='Save changes',
                           back=url_for('vaccinations'))


# --------------------------------------------------------------------------
# Medicines
# --------------------------------------------------------------------------
MEDICINE_FIELDS = [field('name', 'Medicine name', required=True, maxlength=120),
                   field('category', 'Category', maxlength=80),
                   field('quantity', 'Quantity in stock', 'number', required=True, min=0, max=1000000),
                   field('reorder_level', 'Reorder level', 'number', required=True, min=0, max=1000000),
                   field('unit_price', 'Unit price (₹)', 'number', required=True, min=0, step='0.01')]


def medicine_data(form, current_id=None):
    name = val.text(form.get('name'), 'Medicine name', required=True, max_len=120)
    duplicate = Medicine.query.filter(db.func.lower(Medicine.name) == name.lower())
    if current_id:
        duplicate = duplicate.filter(Medicine.id != current_id)
    if duplicate.first() is not None:
        raise ValidationError(f'Medicine name: "{name}" already exists. Update its stock instead.')
    return {'name': name, 'category': val.text(form.get('category'), 'Category', max_len=80),
            'quantity': val.integer(form.get('quantity'), 'Quantity in stock', minimum=0, maximum=1_000_000),
            'reorder_level': val.integer(form.get('reorder_level'), 'Reorder level', minimum=0, maximum=1_000_000),
            'unit_price': val.money(form.get('unit_price'), 'Unit price')}


@app.route('/medicines', methods=['GET', 'POST'])
@access('medicines')
def medicines():
    values = {'quantity': 0, 'reorder_level': 10, 'unit_price': 0}
    if request.method == 'POST':
        values = request.form
        try:
            db.session.add(Medicine(**medicine_data(request.form)))
            db.session.commit()
            flash('Medicine added.', 'success')
            return redirect(url_for('medicines'))
        except ValidationError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    q = search_term()
    query = Medicine.query
    if q:
        pat = like_pattern(q)
        query = query.filter(or_(Medicine.name.ilike(pat, escape='\\'), Medicine.category.ilike(pat, escape='\\')))
    return render_template('medicines.html', pg=paginate(query.order_by(Medicine.name)), q=q,
                           fields=MEDICINE_FIELDS, values=values)


@app.route('/medicines/<int:item_id>/edit', methods=['GET', 'POST'])
@access('medicines', write=True)
def medicine_edit(item_id):
    item = db.get_or_404(Medicine, item_id)
    values = {'name': item.name, 'category': item.category or '', 'quantity': item.quantity,
              'reorder_level': item.reorder_level, 'unit_price': item.unit_price}
    if request.method == 'POST':
        values = request.form
        try:
            for key, value in medicine_data(request.form, current_id=item.id).items():
                setattr(item, key, value)
            db.session.commit()
            flash('Medicine updated.', 'success')
            return redirect(url_for('medicines'))
        except ValidationError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    return render_template('edit.html', title=f'Edit {item.name}', eyebrow='INVENTORY', fields=MEDICINE_FIELDS,
                           values=values, button='Save changes', back=url_for('medicines'))


@app.route('/medicines/<int:item_id>/restock', methods=['POST'])
@access('medicines')
def medicine_restock(item_id):
    item = db.get_or_404(Medicine, item_id)
    try:
        amount = val.integer(request.form.get('amount'), 'Restock amount', minimum=1, maximum=1_000_000)
        Medicine.query.filter(Medicine.id == item.id).update({Medicine.quantity: Medicine.quantity + amount},
                                                              synchronize_session=False)
        db.session.commit()
        flash(f'Added {amount} to {item.name}.', 'success')
    except ValidationError as exc:
        db.session.rollback()
        flash(str(exc), 'error')
    return redirect(url_for('medicines'))


# --------------------------------------------------------------------------
# Billing
# --------------------------------------------------------------------------
def uninvoiced_records():
    return (MedicalRecord.query.options(joinedload(MedicalRecord.pet).joinedload(Pet.owner))
            .filter(~MedicalRecord.invoices.any(Invoice.status != 'Cancelled'))
            .order_by(MedicalRecord.visit_date.desc(), MedicalRecord.id.desc()).limit(200).all())


@app.route('/billing', methods=['GET', 'POST'])
@access('billing')
def billing():
    options = [(r.id, f'{r.visit_date:%d %b %Y} · {r.pet.name} ({r.pet.owner.name}) · {(r.diagnosis or "")[:40]}')
               for r in uninvoiced_records()]
    fields = [field('record_id', 'Visit', 'select', required=True, blank=True, options=options),
              field('consultation_fee', 'Consultation fee (₹)', 'number', required=True, min=0, step='0.01'),
              field('include_medicines', 'Add prescribed medicines to the bill', 'checkbox'),
              field('description', 'Description', maxlength=250, placeholder='Consultation fee')]
    values = {'include_medicines': '1', 'consultation_fee': 0}
    if request.method == 'POST':
        values = request.form
        try:
            record = db.session.get(MedicalRecord, val.integer(request.form.get('record_id'), 'Visit', minimum=1))
            if record is None:
                raise ValidationError('Visit: select a valid visit.')
            if record.active_invoice is not None:
                raise ValidationError('Visit: this visit already has an invoice.')
            fee = val.money(request.form.get('consultation_fee'), 'Consultation fee')
            medicines_total = (round(sum(p.line_total for p in record.prescriptions), 2)
                               if request.form.get('include_medicines') else 0)
            total = round(fee + medicines_total, 2)
            if total <= 0:
                raise ValidationError('Invoice total must be greater than zero.')
            description = val.text(request.form.get('description'), 'Description', max_len=250)
            if not description:
                description = 'Consultation' + (' and medicines' if medicines_total else '')
            db.session.add(Invoice(record_id=record.id, amount=total, description=description, status='Unpaid'))
            db.session.commit()
            flash(f'Invoice created for ₹{total:.2f}.', 'success')
            return redirect(url_for('billing'))
        except ValidationError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    q = search_term()
    status = request.args.get('status', '')
    status = status if status in ('Unpaid', 'Paid', 'Cancelled') else ''
    query = (Invoice.query.options(joinedload(Invoice.record).joinedload(MedicalRecord.pet).joinedload(Pet.owner))
             .join(MedicalRecord, Invoice.record_id == MedicalRecord.id).join(Pet, MedicalRecord.pet_id == Pet.id)
             .join(Owner, Pet.owner_id == Owner.id))
    if q:
        pat = like_pattern(q)
        query = query.filter(or_(Pet.name.ilike(pat, escape='\\'), Owner.name.ilike(pat, escape='\\'),
                                 Invoice.description.ilike(pat, escape='\\')))
    if status:
        query = query.filter(Invoice.status == status)
    return render_template('billing.html', pg=paginate(query.order_by(Invoice.id.desc())), q=q, status=status,
                           fields=fields, values=values, methods=PAYMENT_METHODS)


@app.route('/billing/<int:item_id>/paid', methods=['POST'])
@access('billing')
def mark_paid(item_id):
    invoice = db.get_or_404(Invoice, item_id)
    try:
        if invoice.status != 'Unpaid':
            raise ValidationError(f'Only unpaid invoices can be marked as paid (this one is {invoice.status.lower()}).')
        method = val.choice(request.form.get('payment_method'), 'Payment method', PAYMENT_METHODS)
        paid_on = val.parse_date(request.form.get('payment_date'), 'Payment date', required=False) or date.today()
        if paid_on > date.today():
            raise ValidationError('Payment date cannot be in the future.')
        invoice.status, invoice.payment_method, invoice.payment_date = 'Paid', method, paid_on
        db.session.commit()
        flash('Invoice marked as paid.', 'success')
    except ValidationError as exc:
        db.session.rollback()
        flash(str(exc), 'error')
    return redirect(url_for('billing'))


@app.route('/billing/<int:item_id>/cancel', methods=['POST'])
@access('billing')
def invoice_cancel(item_id):
    invoice = db.get_or_404(Invoice, item_id)
    if invoice.status != 'Unpaid':
        flash('Only unpaid invoices can be cancelled.', 'error')
    else:
        invoice.status = 'Cancelled'
        db.session.commit()
        flash('Invoice cancelled. The visit can be invoiced again.', 'success')
    return redirect(url_for('billing'))


@app.route('/billing/<int:item_id>/receipt')
@access('billing')
def receipt(item_id):
    invoice = db.get_or_404(Invoice, item_id)
    return render_template('receipt.html', invoice=invoice, record=invoice.record)


# --------------------------------------------------------------------------
# Reports
# --------------------------------------------------------------------------
@app.route('/reports')
@access('reports')
def reports():
    scalar = lambda query: query.scalar() or 0  # noqa: E731
    revenue = scalar(db.session.query(db.func.sum(Invoice.amount)).filter(Invoice.status == 'Paid'))
    outstanding = scalar(db.session.query(db.func.sum(Invoice.amount)).filter(Invoice.status == 'Unpaid'))
    by_status = dict(db.session.query(Appointment.status, db.func.count(Appointment.id))
                     .group_by(Appointment.status).all())
    recent = MedicalRecord.query.filter(MedicalRecord.visit_date >= date.today() - timedelta(days=30)).count()
    return render_template('reports.html', pets=Pet.query.count(), owners=Owner.query.count(),
                           visits=MedicalRecord.query.count(), recent_visits=recent,
                           appointments=Appointment.query.count(), by_status=by_status,
                           statuses=APPT_STATUSES, revenue=revenue, outstanding=outstanding,
                           low_stock=Medicine.query.filter(Medicine.quantity <= Medicine.reorder_level).count(),
                           overdue=len(due_vaccinations(horizon_days=-1)))


# --------------------------------------------------------------------------
# User management (Admin)
# --------------------------------------------------------------------------
USERNAME_RE = re.compile(r'^[A-Za-z0-9_.-]{3,40}$')


def active_admin_count():
    return User.query.filter_by(role='Admin', active=True).count()


@app.route('/users', methods=['GET', 'POST'])
@access('users')
def users():
    fields = [field('username', 'Username', required=True, minlength=3, maxlength=40, autocomplete='off'),
              field('role', 'Role', 'select', required=True, options=[(r, r) for r in ROLES]),
              field('password', 'Temporary password (8+ characters, letters and digits)', 'password', required=True,
                    autocomplete='new-password')]
    values = {}
    if request.method == 'POST':
        values = {k: v for k, v in request.form.items() if k != 'password'}
        try:
            username = val.text(request.form.get('username'), 'Username', required=True, max_len=40)
            if not USERNAME_RE.match(username):
                raise ValidationError('Username: use 3 to 40 letters, digits, dots, dashes or underscores.')
            if User.query.filter(db.func.lower(User.username) == username.lower()).first():
                raise ValidationError('Username: that name is already taken.')
            user = User(username=username, role=val.choice(request.form.get('role'), 'Role', ROLES), active=True)
            user.set_password(val.password(request.form.get('password')))
            db.session.add(user)
            db.session.commit()
            flash(f'User "{username}" created.', 'success')
            return redirect(url_for('users'))
        except ValidationError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    return render_template('users.html', items=User.query.order_by(User.username).all(), fields=fields,
                           values=values, roles=ROLES)


@app.route('/users/<int:item_id>/update', methods=['POST'])
@access('users')
def user_update(item_id):
    user = db.get_or_404(User, item_id)
    try:
        role = val.choice(request.form.get('role'), 'Role', ROLES)
        active = request.form.get('active') == '1'
        new_password = request.form.get('new_password') or ''
        if user.id == current_user().id and (not active or role != user.role):
            raise ValidationError('You cannot deactivate or change the role of your own account.')
        losing_admin = user.role == 'Admin' and user.active and (role != 'Admin' or not active)
        if losing_admin and active_admin_count() <= 1:
            raise ValidationError('At least one active Admin account must remain.')
        user.role, user.active = role, active
        if new_password:
            user.set_password(val.password(new_password, 'New password'))
        db.session.commit()
        flash(f'User "{user.username}" updated.', 'success')
    except ValidationError as exc:
        db.session.rollback()
        flash(str(exc), 'error')
    return redirect(url_for('users'))


# --------------------------------------------------------------------------
# Backup and restore (Admin)
# --------------------------------------------------------------------------
def sqlite_db_path():
    url = db.engine.url
    if url.get_backend_name() == 'sqlite' and url.database not in (None, '', ':memory:'):
        return url.database
    return None


_last_auto_check = 0.0


@app.before_request
def automatic_backup():
    """Create a daily backup (SQLite only) the first time the app is used each day."""
    global _last_auto_check
    if not app.config['AUTO_BACKUP'] or app.config.get('TESTING') or time.time() - _last_auto_check < 3600:
        return
    _last_auto_check = time.time()
    path = sqlite_db_path()
    if not path:
        return
    try:
        age = backup_utils.hours_since_latest(app.config['BACKUP_DIR'], tag='auto')
        if age is None or age >= 24:
            backup_utils.create_backup(path, app.config['BACKUP_DIR'], tag='auto')
            backup_utils.prune(app.config['BACKUP_DIR'], tag='auto', keep=14)
    except Exception:  # a failed backup must never break the request
        app.logger.exception('Automatic backup failed')


@app.route('/admin/backup', methods=['GET'])
@access('backup')
def backup_page():
    return render_template('backup.html', supported=sqlite_db_path() is not None,
                           backups=backup_utils.list_backups(app.config['BACKUP_DIR']),
                           age=backup_utils.hours_since_latest(app.config['BACKUP_DIR']))


@app.route('/admin/backup/create', methods=['POST'])
@access('backup')
def backup_create():
    try:
        name = backup_utils.create_backup(sqlite_db_path(), app.config['BACKUP_DIR'], tag='manual')
        flash(f'Backup created: {name}', 'success')
    except backup_utils.BackupError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('backup_page'))


@app.route('/admin/backup/<name>/download')
@access('backup')
def backup_download(name):
    try:
        path = backup_utils.resolve_backup(app.config['BACKUP_DIR'], name)
    except backup_utils.BackupError:
        abort(404)
    return send_file(path, as_attachment=True, download_name=name)


@app.route('/admin/backup/<name>/restore', methods=['POST'])
@access('backup')
def backup_restore(name):
    if request.form.get('confirm') != '1':
        flash('Tick the confirmation box to restore a backup.', 'error')
        return redirect(url_for('backup_page'))
    try:
        path = backup_utils.resolve_backup(app.config['BACKUP_DIR'], name)
        backup_utils.verify_backup(path)
        backup_utils.create_backup(sqlite_db_path(), app.config['BACKUP_DIR'], tag='prerestore')
        db.session.remove()
        db.engine.dispose()
        backup_utils.restore_backup(path, sqlite_db_path())
    except backup_utils.BackupError as exc:
        flash(str(exc), 'error')
        return redirect(url_for('backup_page'))
    session.clear()
    flash(f'Database restored from {name}. Please sign in again and check the data.', 'success')
    return redirect(url_for('login'))


# --------------------------------------------------------------------------
# Startup, CLI and sample data
# --------------------------------------------------------------------------
def check_schema():
    """Stop with a clear message if an old (version 1) database file is being used."""
    insp = inspect(db.engine)
    if insp.has_table('invoice'):
        columns = {c['name'] for c in insp.get_columns('invoice')}
        if 'record_id' not in columns:
            raise RuntimeError('This database was created by an older version of PawCare and its tables do not '
                               'match the new schema. Back it up, delete it (instance/pawcare.db) and start again.')


def make_password(env_name):
    chosen = os.getenv(env_name, '')
    try:
        return val.password(chosen), False
    except ValidationError:
        return secrets.token_urlsafe(9) + '7', True


def bootstrap():
    check_schema()
    db.create_all()
    if User.query.count() == 0:
        password, generated = make_password('ADMIN_PASSWORD')
        admin = User(username='admin', role='Admin')
        admin.set_password(password)
        db.session.add(admin)
        db.session.commit()
        if generated:
            print(f'\n  First run: created user "admin" with password: {password}\n'
                  '  Sign in and change it (Account > Change password). It will not be shown again.\n')
        else:
            print('\n  First run: created user "admin" with the password from ADMIN_PASSWORD.\n')


with app.app_context():
    bootstrap()


@app.cli.command('init-db')
@click.option('--demo', is_flag=True, help='Also add sample records and demo staff accounts.')
def init_db(demo):
    """Create tables and the first admin user; optionally add sample data."""
    bootstrap()
    if demo and Owner.query.count() == 0:
        owner = Owner(name='Aarav Sharma', phone='9876543210', email='aarav@example.com', address='Guntur')
        vet = Veterinarian(name='Dr. Ananya Rao', specialization='Small Animal Care', phone='9876501234',
                           email='ananya@pawcare.demo')
        db.session.add_all([owner, vet])
        db.session.flush()
        pet = Pet(name='Bruno', species='Dog', breed='Labrador', sex='Male', owner_id=owner.id,
                  birth_date=date.today() - timedelta(days=900), notes='Demo record')
        db.session.add(pet)
        db.session.flush()
        when = (datetime.now() + timedelta(days=1)).replace(hour=11, minute=0, second=0, microsecond=0)
        db.session.add(Appointment(pet_id=pet.id, vet_id=vet.id, appointment_at=when, reason='Routine check-up',
                                   slot_key=slot_key_for(vet.id, when)))
        db.session.add(Medicine(name='Deworming tablets', category='Preventive care', quantity=8,
                                reorder_level=10, unit_price=120))
        db.session.add(Vaccination(pet_id=pet.id, vaccine='Rabies', given_on=date.today() - timedelta(days=350),
                                   due_on=date.today() + timedelta(days=10)))
        for username, role in (('reception', 'Receptionist'), ('doctor', 'Veterinarian')):
            if not User.query.filter_by(username=username).first():
                password = secrets.token_urlsafe(9) + '7'
                user = User(username=username, role=role)
                user.set_password(password)
                db.session.add(user)
                print(f'Demo user "{username}" ({role}) password: {password}')
        db.session.commit()
    print('PawCare database ready.')


@app.cli.command('reset-password')
@click.argument('username')
@click.password_option()
def reset_password(username, password):
    """Reset a user's password from the command line (recovery option)."""
    user = User.query.filter_by(username=username).first()
    if user is None:
        raise click.ClickException(f'No user named "{username}".')
    try:
        user.set_password(val.password(password))
    except ValidationError as exc:
        raise click.ClickException(str(exc))
    user.active = True
    db.session.commit()
    click.echo(f'Password updated for {username}.')


if __name__ == '__main__':
    app.run(debug=env_flag('FLASK_DEBUG'), host=os.getenv('HOST', '127.0.0.1'),
            port=int(os.getenv('PORT', '5000')))
