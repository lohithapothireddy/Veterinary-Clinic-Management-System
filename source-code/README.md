# PawCare – Professional Edition (revised)

A Flask-based Veterinary Clinic Management System, written as an academic project.
This revision fixes the security, data-integrity and requirement gaps found in the first prototype.

## Features
- Staff login with salted password hashes, session timeout, login throttling and **role-based access** (Admin, Receptionist, Veterinarian) enforced on the server
- CSRF protection on every form, POST-only logout, secure cookie settings, no default or pre-filled credentials
- Owners, pets (with pet history page), veterinarians: add, **edit**, search, pagination; veterinarians can be deactivated
- Appointments: 30-minute slots, **atomic double-booking prevention** (database unique key), no past dates, reschedule, controlled status changes, search/filter by status and date
- Medical records with a proper **Prescription** table (visit ↔ medicine); prescribing reduces medicine stock and removing a prescription restores it
- Vaccinations with next-due tracking, overdue/due-soon highlighting and a dashboard list
- Medicine stock: edit, restock, reorder-level warnings
- Billing: each invoice belongs to a **visit**, totals are computed (fee + prescribed medicines), payment method and date are recorded, invoices can be cancelled, printable receipt
- Reports: totals, appointments by status, revenue, outstanding payments, attention list
- Admin: user management (create, change role, deactivate, reset password), **backup and restore** (SQLite), automatic daily backup
- Server-side validation of every field with clear messages (phone, email, dates, numbers, foreign keys)
- SQLite by default; MySQL through `DATABASE_URL`

## Roles
| Area | Admin | Receptionist | Veterinarian |
|---|---|---|---|
| Owners, pets | view + change | view + change | view |
| Veterinarians | view + change | view | view |
| Appointments | view + change | view + change | view, change status |
| Medical records, prescriptions | view + change | – | view + change |
| Vaccinations | view + change | view | view + change |
| Medicine stock | view + change | view | view |
| Billing | view + change | view + change | – |
| Reports, users, backup | view + change | – | – |

## Run locally (Windows)
1. Install Python 3.10+.
2. Open Command Prompt in this folder.
3. `py -m venv venv`
4. `venv\Scripts\activate`
5. `pip install -r requirements.txt`
6. Copy `.env.example` to `.env` and set `SECRET_KEY` (and optionally `ADMIN_PASSWORD`).
7. `python app.py` and open http://127.0.0.1:5000

On first run the app creates the user **admin**. If `ADMIN_PASSWORD` is not set, a random password is printed in the
console once – copy it, sign in, and change it from the ⚙ icon in the sidebar. Create the other staff accounts under
**Users & roles**.

### Sample data (optional)
`flask --app app init-db --demo` adds a sample owner, pet, veterinarian, appointment, medicine and vaccination, plus demo
accounts `reception` and `doctor` with random passwords printed in the console.

### Forgot the admin password
`flask --app app reset-password admin`

## Upgrading from the first version
The database layout changed (prescriptions table, invoices linked to visits, new columns). The app stops with a clear
message if it finds an old database. Back up and delete `instance/pawcare.db`, then start again.

## Use MySQL
1. Create a database (for example `pawcare_db`) and a MySQL user with permissions.
2. Set `DATABASE_URL=mysql+pymysql://pawcare_user:password@localhost/pawcare_db?charset=utf8mb4` in `.env`.
3. Run `python app.py`; tables are created automatically.
4. Built-in backup/restore supports SQLite only. For MySQL use `mysqldump` and test a restore monthly.

## Backups (FR-14, NFR-04)
Admin → **Backup & restore**. A backup is created automatically once per 24 hours (kept: last 14) and you can create or
download one at any time. Restoring first makes a safety backup, then replaces the data and signs everyone out.
Copy important backups to another drive.

## Tests
`python -m unittest discover -s tests -v`
The tests cover login, CSRF, role enforcement, validation, double booking, stock deduction, invoicing and search, and can
be used as evidence for the test cases in the SRS.

## Configuration (.env)
`SECRET_KEY`, `ADMIN_PASSWORD`, `FLASK_DEBUG` (keep 0), `SESSION_COOKIE_SECURE` (1 behind HTTPS), `AUTO_BACKUP`,
`BACKUP_DIR`, `STOCK_DEDUCTION`, `DATABASE_URL`.

## Known limitations (be honest about these in your viva)
- Educational prototype, not certified for real clinical use. Use HTTPS and a production server (not the Flask dev server) for any real deployment.
- Login throttling is kept in memory, so it resets on restart and is per server process.
- Without `SECRET_KEY` a temporary key is used and sessions end when the server restarts.
- Owners do not log in; there is no online booking, payment gateway, mobile app or AI diagnosis (out of scope in the SRS).
- Invoices are not a tax-compliant accounting system. Money is stored as decimal numbers rounded to 2 places.
- Records and invoices are not deleted (cancel or deactivate instead) to keep history intact; there is no audit log.
