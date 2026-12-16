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

---

## v2 upgrade notes (Excel export, security hardening, new UI)

**Install:** `pip install -r requirements.txt` (adds `openpyxl`, `cryptography`). Optional database encryption: `pip install sqlcipher3-binary`.
**Run tests:** `python -m unittest discover -s tests -t .`  (68 tests)

### Excel reports (admin + manager)
`GET /reports/export/{sales|inventory|purchases|profit-loss}` with optional `start_date`, `end_date` (YYYY-MM-DD),
`category` (id), `supplier` (id). Also `GET /logs/export` (admin). Buttons are on Dashboard, Reports, Sales, Purchases and Medicines.
Totals are live `=SUM()` formulas; text is always stored as text (no spreadsheet-formula injection); every export is written to the audit log.

### Security
* All SQL is parameterised; the few statements that assemble SQL text from constants are allow-listed in `tests/test_security_exports.py`.
* `PRAGMA foreign_keys=ON`, `journal_mode=WAL`, `secure_delete=ON` on every connection.
* **Database encryption:** set `DB_ENCRYPTION_KEY` in `.env`, install `sqlcipher3-binary`, then run `python scripts/encrypt_db.py` once.
  If the key is set but SQLCipher is missing the app refuses to start, unless `DB_ALLOW_UNENCRYPTED=1` (local development only).
* **Backups:** `python scripts/backup_db.py [--keep N]`, `--verify FILE`, `--restore FILE OUT`. AES-256-GCM, scrypt key from `BACKUP_PASSPHRASE`,
  SHA-256 manifest (`.sha256`). Store the passphrase away from the server.
* Passwords: scrypt hashes; 10+ chars with upper, lower, digit and symbol; no common passwords; must not contain the username.
* Sessions: HttpOnly, SameSite=Lax, `Secure` when `SESSION_COOKIE_SECURE=1` (set it when serving HTTPS), 30-minute idle timeout and a 12-hour hard cap.
* Roles: `admin` (users, audit log), `manager` = pharmacist in charge (stock, purchases, partners, reports/exports), `staff` (POS). Decorators: `admin_required`, `pharmacist_required`.
* Audit log adds: `PRICE_CHANGED`, `ACCOUNT_LOCKED`, `REPORT_EXPORTED`, plus client IP on every entry.

### Shop settings (.env)
`TAX_RATE_PERCENT` (server-side VAT, default 0), `CURRENCY_SYMBOL`, `SHOP_NAME`. Existing databases are migrated automatically (new `sales.tax` and `sales.payment_method` columns).

---

## v3 - enterprise upgrade, phase 1 (roles, discounts, family, customers, manufacturers)

**Upgrading from v2:** just replace the code and start the app. `init_schema` is additive and idempotent: it adds the new tables/columns,
seeds defaults, and links existing medicines to manufacturers by name. No existing row is changed or deleted. Take a backup first
(`python scripts/backup_db.py`). Existing `admin` users keep their role; create a Super Administrator with `python scripts/create_admin.py`
and choose role `super_admin` (or promote via SQL: `UPDATE users SET role='super_admin' WHERE username='...'`).

### Roles (rank order)
`super_admin` > `admin` > `manager` > `staff` > `customer`. A customer who is a verified employee family member is a `customer` whose record has
category `family`. Permissions live in the `role_permissions` table (edit at **Admin -> Roles & permissions**); every route checks them on the
server. Users can only create/modify users who rank below them. Customers are deny-by-default everywhere except their own portal and invoices.

### Discount rules (all enforced in `app/discount_engine.py`, nothing trusted from the browser)
* The POS sends only: cart, customer id, a *requested percentage*, an optional approval id. Amounts/allowances are never accepted.
* Effective discount = highest of: customer entitlement (general 3% / verified family 10%), active promotion, cashier's manual request.
* A manual request above the cashier's role limit needs a **single-use approval** from a higher-ranking user whose own limit covers it. The approval
  is bound to the exact cart, customer and percentage, expires after 30 minutes, and cannot be self-approved.
* Nothing can exceed the **system-wide maximum**, not even the Super Administrator. Medicine/category restrictions cap individual lines.
* Family discount is granted only while the family record is `verified`. Revoking it stops the discount immediately.
* Every sale stores percentage, amount, role, user, category, approval id (`discount_transactions`); policy changes, approvals and permission
  changes are audited, and the audit table is append-only (enforced by database triggers).
* Money is integer paisa; percentages are integer basis points; rounding is half-up per line.

### Status against the master prompt
| Module | Status |
|---|---|
| 1 RBAC (6 categories) | **Done** (roles, DB permissions, hierarchy rules, customer portal). Per-role dashboards: customer portal is new; staff roles still share the existing dashboard. |
| 2 Discounts | **Done**: policies, caps, promotions, restrictions, approvals, family verification, POS display, invoice. *Not yet:* branch-specific policies (needs branches). |
| 3 Internal messaging | **Not started** (next phase). |
| 4 Manufacturers | **Done** (20 seeded, logo upload, medicine link, per-manufacturer stock/purchase totals). Manufacturer-wise Excel report not yet. |
| 5 CRM | **Done**: register/search/edit/history/totals/portal login. *Not yet:* loyalty points. |
| 6 POS | Barcode/SKU scan, customer lookup, rx confirmation, discount panel done. *Not yet:* partial payments, returns/refunds, PDF invoice (browser Print works). |
| 7 Inventory & purchases | Unchanged from v2. *Not yet:* PO approval, goods receiving, purchase returns, supplier payments, stock transfers. |
| 8 Notifications | **Partly**: centre + bell + read/unread for approvals, family, policy changes. *Not yet:* low-stock/expiry/announcement generators. |
| 9 Dashboards | Customer portal done; others unchanged. |
| 10 Reports | v2 exports unchanged. *Not yet:* PDF export, discount report, returns report. |
| 11 Security/audit | Extended (append-only audit, new audited events). |
| 12 UI | Navigation and all new pages follow the v2 design system. *Not yet:* system-settings page. |
| 13 Extras | Barcode field, rx flag, medicine description/storage done. Others not started. |
| 14 Migration | **Done and tested** against a real v2 database. |
