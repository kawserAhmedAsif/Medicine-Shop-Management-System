# MediShop (MSMS) - Project Documentation
Team: Kawser Ahmed Asif, Esha Khan, Joachim Badhon Boiragee

## 1. Project overview
MediShop is a web application for small medicine shops. It records medicines, batches, suppliers, purchases and
sales, warns about low stock and expiry, and blocks the sale of expired medicine.

## 2. Problem statement
Small shops use notebooks or simple software that stores only a total quantity per medicine. Two batches of one
medicine can have different expiry dates, so an expired medicine may be sold by mistake, bills may be wrong and
purchase history is incomplete.

## 3. Objectives
1. Organised records of medicines and categories. 2. Batch-wise stock with expiry date and prices.
3. Automatic blocking of expired medicine. 4. FEFO selling. 5. Correct totals, discounts, printable invoices.
6. Supplier and purchase records that update stock. 7. Low-stock and near-expiry alerts.
8. Separate access for Administrator, Manager, Sales Staff. 9. Daily/monthly reports. 10. Teamwork with Git.

## 4. Functional requirements
FR1 Login/logout with roles. FR2 Medicine/category/batch CRUD. FR3 Supplier CRUD and purchase entry.
FR4 Sales cart, FEFO allocation, discount, invoice. FR5 Manual stock-in/out with history.
FR6 Dashboard alerts and chart. FR7 Reports. FR8 User management and audit log.

## 5. Non-functional requirements
Correctness (transactions, no negative stock), security (see section 9), usability (responsive layout,
labelled forms, confirmations), maintainability (business rules in `app/services.py`, tests), portability
(Python + SQLite, no database server).

## 6. Architecture
Browser (HTML/CSS/JS) -> Flask routes (`app/*.py` blueprints: auth, inventory, partners, sales, reports, admin)
-> business logic (`app/services.py`) -> SQLite (`app/schema.sql`). Templates are server-rendered (Jinja);
only the sales cart and purchase rows use small JavaScript files. All money and stock rules run on the server.

## 7. Database design
Tables: roles, users, categories, medicines, batches, suppliers, purchases, purchase_items, sales, sale_items,
inventory_transactions, activity_logs. Money is stored as integer paisa. Foreign keys are enforced
(`PRAGMA foreign_keys=ON`), CHECK constraints forbid negative stock/prices, UNIQUE constraints protect usernames,
invoice numbers, (medicine, batch_no) and (name, brand, strength). Indexes exist on FEFO lookup (medicine, expiry),
expiry date, sale/purchase dates and foreign keys.

### ER diagram (Mermaid - paste into https://mermaid.live to render)
```mermaid
erDiagram
  roles ||--o{ users : has
  users ||--o{ sales : makes
  users ||--o{ purchases : records
  categories ||--o{ medicines : groups
  medicines ||--o{ batches : has
  suppliers ||--o{ purchases : supplies
  purchases ||--|{ purchase_items : contains
  batches ||--o{ purchase_items : received_in
  sales ||--|{ sale_items : contains
  batches ||--o{ sale_items : sold_from
  batches ||--o{ inventory_transactions : logs
  users ||--o{ activity_logs : performs
```

### Use case summary
- Administrator: manage users and roles, view reports, view activity log, login/logout.
- Manager/Owner: manage medicines, categories, batches, suppliers; record purchases; adjust stock; view alerts and
  reports; also make sales.
- Sales Staff: search medicines, create sales (FEFO + expiry check), apply discount, print invoice.

## 8. Main business rules (all enforced in `app/services.py`)
1. Expired batches are never sold (`expiry_date >= today` filter). 2. Insufficient valid stock rejects the sale.
3. Earliest expiry is taken first (FEFO). 4. A sale/purchase is one `BEGIN IMMEDIATE` transaction; any failure
rolls everything back. 5. Stock only increases by purchase or an explicit, logged adjustment.
6. Only authorised roles can change data (checked on the server for every request).
Concurrency: `BEGIN IMMEDIATE` serialises writers and the stock update is guarded (`quantity >= ?`).

## 9. Security implementation
Passwords: scrypt (Werkzeug) with per-user salt; never stored in clear text. Sessions: signed HttpOnly SameSite=Lax
cookie, 30-minute idle timeout, session reset at login. Login protection: 5 failed attempts lock the account for 5
minutes, identical error messages for unknown user / wrong password, per-IP rate limit. RBAC on the server through
decorators. SQL injection: only parameterised queries. XSS: Jinja auto-escaping, no inline scripts, DOM built with
`textContent` in JavaScript, Content-Security-Policy `script-src 'self'`. CSRF: per-session token on every POST
(form field or `X-CSRF-Token`). Headers: CSP, X-Frame-Options, nosniff, Referrer-Policy, Permissions-Policy,
Cache-Control no-store, HSTS when `SESSION_COOKIE_SECURE=1`. No CORS headers are sent (same-origin only).
Secrets come from environment/`.env` (never committed). Errors show generic messages; details go to
`instance/medishop.log`. Audit: logins, user changes, medicine/supplier/batch changes, sales, purchases and stock
adjustments are written to `activity_logs`; stock movements to `inventory_transactions`.

### Remaining risks (honest list)
- The app is not security-audited and is not "completely secure". Run it only locally for the lab.
- No HTTPS by default (set `SESSION_COOKIE_SECURE=1` behind HTTPS in production).
- The rate limiter is in memory (per process); SQLite allows one writer at a time (fine for one shop).
- No password reset by e-mail (an administrator resets passwords). No two-factor login.
- Argon2id/bcrypt were not available offline; scrypt (a modern memory-hard hash) is used instead.
- Backups are manual (`scripts/backup_db.py`).
- Layout was checked by CSS/markup tests, not on real phones/browsers.

## 10. Future improvements
Barcode scanning, returns/refunds, customer records, e-mail password reset, HTTPS deployment guide,
PDF invoices, pagination for very large lists, scheduled backups.
