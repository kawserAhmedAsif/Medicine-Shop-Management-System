<<<<<<< HEAD
# MSMS — Kawser Ahmed Asif's Modules
**Assigned Modules:** Core Flask App & Shared SQLite Schema, Login/Logout & RBAC, Medicine Category Management, Medicine Inventory & Batch Management, Minimum Stock Management, Dashboard & Alerts (Low-Stock, Near-Expiry, Expired), Sales/Stock/Daily/Monthly Reports.

---

## 1. Folder Structure & Exact File Paths
```text
msms/
├── app.py
├── config.py
├── database.py
├── requirements.txt
├── modules/
│   ├── __init__.py
│   ├── auth/
│   │   ├── __init__.py
│   │   ├── decorators.py
│   │   ├── routes.py
│   │   └── services.py
│   ├── inventory/
│   │   ├── __init__.py
│   │   ├── routes.py
│   │   └── services.py
│   ├── dashboard/
│   │   ├── __init__.py
│   │   ├── routes.py
│   │   └── services.py
│   └── reports/
│       ├── __init__.py
│       ├── routes.py
│       └── services.py
├── static/
│   ├── css/style.css
│   └── js/dashboard.js
├── templates/
│   ├── base.html
│   ├── auth/
│   │   ├── login.html
│   │   └── users.html
│   ├── dashboard/
│   │   └── index.html
│   ├── inventory/
│   │   ├── categories.html
│   │   ├── medicines.html
│   │   └── batches.html
│   └── reports/
│       ├── sales_report.html
│       └── stock_report.html
├── tests/
│   └── test_kawser_modules.py
└── README.md
```

---

## 2. How This Module Works
- **Authentication & RBAC (`modules/auth/`)**: Uses Werkzeug password hashing (`generate_password_hash` / `check_password_hash`) and server-side Flask sessions. Provides `@login_required` and `@role_required(...)` decorators so Sales Staff cannot access Manager/Admin routes (returns HTTP 403).
- **Inventory & Batch Management (`modules/inventory/`)**: Manages `categories`, `medicines` (with `min_stock`), and `batches` (with `batch_no`, `quantity`, `expiry_date`, `purchase_price`, `selling_price`). Valid stock strictly excludes expired batches (`expiry_date < today`).
- **Dashboard & Alerts (`modules/dashboard/`)**: Computes real-time KPIs, low-stock alerts (`valid_stock < min_stock`), near-expiry alerts (default 30 days, configurable via query parameter `?days=N`), and expired batch alerts.
- **Reports (`modules/reports/`)**: Generates Daily Sales Reports, Monthly Sales Reports (including COGS and Estimated Profit = Revenue - COGS), and Stock & Expiry Reports.

---

## 3. Database Tables & Shared Interface Dependencies
This package owns and initializes the finalized shared SQLite schema in `database.py`:
- **Tables created:** `users`, `categories`, `medicines`, `batches`, `suppliers`, `purchases`, `purchase_items`, `sales`, `sale_items`.
- **Shared interfaces exported for teammates:**
  - `database.get_db()` — Request-scoped SQLite connection with `PRAGMA foreign_keys = ON` and `sqlite3.Row`.
  - `database.init_db(db_path, seed_defaults=True)` — Schema creation for app startup and unit tests.
  - `modules.auth.decorators.login_required` and `role_required(*roles)` — RBAC route protection.
  - `templates/base.html` and `static/css/style.css` — Shared base layout and styling.
  - `app.py` — Automatically detects and registers `modules.sales.routes.sales_bp` (Esha) and `modules.purchases.routes.purchases_bp` (Joachim) when their ZIPs are extracted into the repository.

---

## 4. Installation & Execution Instructions
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python app.py
```
Open `http://127.0.0.1:5000` in your browser.
Default accounts seeded automatically:
- **Admin:** `admin` / `admin123`
- **Manager:** `manager` / `manager123`
- **Sales Staff:** `staff` / `staff123`

### Running Tests
```bash
python -m unittest tests/test_kawser_modules.py -v
```

---

## 5. Module Integration Guide (Main MSMS GitHub Repository)
1. **Kawser Ahmed Asif** extracts `MSMS_Kawser_Ahmed_Asif.zip` into the root of the `msms/` repository first (establishing `app.py`, `database.py`, `templates/base.html`, `modules/auth`, `modules/inventory`, `modules/dashboard`, and `modules/reports`).
2. **Esha Khan** extracts `MSMS_Esha_Khan.zip` into the same `msms/` root (adds `modules/sales/`, `templates/sales/`, `static/css/sales.css`, `static/js/sales.js`, `tests/test_esha_sales.py`).
3. **Joachim Badhon Boiragee** extracts `MSMS_Joachim_Badhon_Boiragee.zip` into the same `msms/` root (adds `modules/purchases/`, `templates/suppliers/`, `templates/purchases/`, `static/css/purchases.css`, `static/js/purchases.js`, `tests/test_joachim_purchases.py`).
4. Note: Each ZIP includes its own `README.md` at root; keep or rename individual READMEs (e.g., `docs/README_kawser.md`) when committing to the shared repo.
5. Run all tests together:
```bash
python -m unittest discover -s tests -v
```
=======
# Medicine-Shop-Management-System
>>>>>>> 0eb6257f4988edbcb507f4194161a32c54199398
