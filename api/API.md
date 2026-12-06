# PawCare – Route / API Reference

PawCare is a server-rendered Flask application, so its "API" is a set of HTTP endpoints
(defined in `source-code/app.py`). All endpoints except `/login` require a signed-in staff
user, and every POST requires a valid `csrf_token` form field. Access depends on role
(Admin, Receptionist, Veterinarian).

| Module | Method | Endpoint | Purpose |
|---|---|---|---|
| Auth | GET, POST | `/login` | Staff sign-in |
| Auth | POST | `/logout` | Sign out |
| Auth | GET, POST | `/account/password` | Change own password |
| Dashboard | GET | `/` | Summary, due vaccinations, low stock |
| Owners | GET, POST | `/owners` | List/search, add owner |
| Owners | GET, POST | `/owners/<id>/edit` | Edit owner |
| Pets | GET, POST | `/pets` | List/search, add pet |
| Pets | GET | `/pets/<id>` | Pet history page |
| Pets | GET, POST | `/pets/<id>/edit` | Edit pet |
| Veterinarians | GET, POST | `/veterinarians` | List, add veterinarian |
| Veterinarians | GET, POST | `/veterinarians/<id>/edit` | Edit veterinarian |
| Veterinarians | POST | `/veterinarians/<id>/toggle` | Activate / deactivate |
| Appointments | GET, POST | `/appointments` | List/filter, book (30-min slots, no double booking) |
| Appointments | POST | `/appointments/<id>/status` | Change status |
| Appointments | GET, POST | `/appointments/<id>/reschedule` | Reschedule |
| Records | GET, POST | `/records` | List, create medical record |
| Records | GET | `/records/<id>` | Record detail |
| Records | GET, POST | `/records/<id>/edit` | Edit record |
| Records | POST | `/records/<id>/prescriptions` | Add prescription (reduces stock) |
| Records | POST | `/prescriptions/<id>/delete` | Remove prescription (restores stock) |
| Vaccinations | GET, POST | `/vaccinations` | List, add vaccination |
| Vaccinations | GET, POST | `/vaccinations/<id>/edit` | Edit vaccination |
| Medicines | GET, POST | `/medicines` | List, add medicine |
| Medicines | GET, POST | `/medicines/<id>/edit` | Edit medicine |
| Medicines | POST | `/medicines/<id>/restock` | Restock |
| Billing | GET, POST | `/billing` | List, create invoice |
| Billing | POST | `/billing/<id>/paid` | Mark paid |
| Billing | POST | `/billing/<id>/cancel` | Cancel invoice |
| Billing | GET | `/billing/<id>/receipt` | Printable receipt |
| Reports | GET | `/reports` | Totals, revenue, outstanding payments |
| Users | GET, POST | `/users` | List, create staff user (Admin) |
| Users | POST | `/users/<id>/update` | Change role / deactivate / reset password |
| Backup | GET | `/admin/backup` | Backup page (Admin) |
| Backup | POST | `/admin/backup/create` | Create backup |
| Backup | GET | `/admin/backup/<name>/download` | Download backup |
| Backup | POST | `/admin/backup/<name>/restore` | Restore backup |

## Libraries used
Flask, Flask-SQLAlchemy, SQLAlchemy, Werkzeug, PyMySQL, python-dotenv (see `source-code/requirements.txt`).
