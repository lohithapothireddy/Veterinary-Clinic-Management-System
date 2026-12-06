# Veterinary Clinic Management System (PawCare)

Software Engineering PBL (Project-Based Learning), II Year B.Tech I Sem, CSE-11, 2026-27

Vasireddy Venkatadri International Technological University, Guntur

Supervisor: Mr. A. Srinivasa Rao (Ph.D), Professor, Dept. of CSE

A Flask web application that centralizes owners, pets, appointments, medical records,
vaccinations, medicines and billing for a veterinary clinic, with role-based access.

## Team
| Name | Roll No |
|---|---|
| P. Jayesh | 2025DCSBT10878 |
| P. Umesh Kumar | 2025DCSBT10879 |
| P. Pavani | 2025DCSBT10880 |
| P. Lohitha | 2025DCSBT10881 |
| P. Siva Priya | 2025DCSBT10882 |

## Repository contents
| Folder | What it holds |
|---|---|
| `docs/` | Project report (SRS) and presentations (PPT) |
| `source-code/` | Complete Flask source code, templates, tests, requirements |
| `api/` | Endpoint / API reference (`API.md`) |

## Run locally
```bash
cd source-code
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
python app.py
```
Open http://127.0.0.1:5000. Run tests with `python -m unittest discover -s tests -v`.
