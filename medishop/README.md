# MediShop - Medicine Shop Management System (MSMS)

A web-based pharmacy management system built for the **Software Engineering Lab** semester project.
Its core idea: stock is tracked **batch by batch**, expired batches can never be sold, and sales use **FEFO**
(First Expiry, First Out) inside one database transaction.

**Team:** Kawser Ahmed Asif, Esha Khan, Joachim Badhon Boiragee

## Features
- Role-based login: Administrator, Manager/Shop Owner, Sales Staff (permissions enforced on the server)
- Medicines, categories, batches (batch no., quantity, expiry, purchase/selling price), minimum stock levels
- Suppliers and purchases (stock increases automatically, one transaction per purchase)
- Sales with cart, discount, FEFO batch allocation, expiry blocking, unique invoice numbers, printable invoice
- Manual stock-in / stock-out with a mandatory reason, full inventory transaction history
- Dashboard: low stock, expired, near-expiry (30 days), recent sales, 7-day revenue chart (real data)
- Reports: daily / weekly / monthly sales and estimated profit, purchases, inventory, expiry, low stock
- Security: scrypt password hashing, session timeout, login lockout, CSRF tokens, CSP and security headers,
  parameterised SQL only, auto-escaped templates, audit log

## Technology stack
Python 3.10+, Flask, SQLite (built-in `sqlite3`), HTML/CSS/JavaScript, `unittest`.

## Installation (Windows PowerShell; on Linux/macOS use `source .venv/bin/activate`)
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env        # then edit .env and set a long random SECRET_KEY
python scripts/init_db.py     # creates instance/medishop.db
python scripts/create_admin.py            # first administrator (asks for a password)
python scripts/create_admin.py manager    # optional: manager account
python scripts/create_admin.py staff      # optional: sales staff account
python run.py
```
Open **http://127.0.0.1:5000** and sign in.

Optional demo data (empty database only; prints random passwords once):
`python scripts/seed_demo.py`

## Run the tests
```powershell
python -m unittest discover -s tests -t . -v
```

## Database backup / restore
- Backup: `python scripts/backup_db.py` (writes `medishop_backup_<time>.db`)
- Restore: stop the app, copy the backup over `instance/medishop.db`, start the app again.
- The schema is `app/schema.sql` (safe to re-run; `python scripts/init_db.py`).

## Who can do what
| Area | Admin | Manager | Sales Staff |
|---|---|---|---|
| Users, activity log | yes | - | - |
| Medicines / batches / suppliers / purchases (write) | - | yes | - |
| View medicines & categories | yes | yes | yes |
| Make sales, print invoices | - | yes | yes (own sales only) |
| Reports, stock history | yes | yes | - |

## Troubleshooting
- `ModuleNotFoundError: flask` -> activate the virtual environment and run `pip install -r requirements.txt`.
- `database is locked` -> close DB Browser for SQLite or other programs that hold the file open.
- Locked out after 5 wrong passwords -> wait 5 minutes, or an admin can reset the password.
- Port 5000 busy -> change the port in `run.py`.
- Never commit `.env` or `instance/` (they are in `.gitignore`).

## Known limitations
See `docs/DOCUMENTATION.md` (Security -> remaining risks). This is a lab project that runs locally with HTTP;
a real shop needs HTTPS, a production server, regular backups and a security review.
