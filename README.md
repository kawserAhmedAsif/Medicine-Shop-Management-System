# MSMS — Joachim Badhon Boiragee's Module (Supplier & Purchase Management)
**Assigned Modules:** Supplier Management (Add, Edit, Delete, View, Search), Purchase Entry, Purchase Item Management, Medicine Batch Creation, Batch Stock Update, Atomic Stock Increase After Purchase, Purchase History & Detail View.

---

## 1. Folder Structure & Exact File Paths
```text
msms/
├── modules/
│   └── purchases/
│       ├── __init__.py
│       ├── routes.py
│       └── services.py
├── static/
│   ├── css/purchases.css
│   └── js/purchases.js
├── templates/
│   ├── suppliers/
│   │   ├── list.html
│   │   └── form.html
│   └── purchases/
│       ├── create.html
│       ├── history.html
│       └── detail.html
├── tests/
│   └── test_joachim_purchases.py
└── README.md
```

---

## 2. How This Module Works
- **Supplier Management (`/purchases/suppliers`)**: Full CRUD for suppliers (`name`, `phone`, `address`) plus live search and JSON API (`/purchases/api/suppliers`). Prevents deleting suppliers that already have linked purchase records.
- **Purchase Entry (`/purchases/new`)**: Allows Managers and Admins to record multi-medicine purchases from a supplier with dynamic line items (medicine, batch number, quantity, expiry date, unit purchase cost, selling price).
- **Automatic Batch Creation & Stock Update (`record_purchase`)**:
  - Runs inside an atomic `BEGIN IMMEDIATE ... COMMIT` SQLite transaction (with `ROLLBACK` on any error).
  - If `(medicine_id, batch_no)` does not exist in `batches`, creates a new batch with the purchased quantity.
  - If `(medicine_id, batch_no)` already exists, increases `batches.quantity` by the purchased quantity and updates expiry/pricing.
- **Purchase History (`/purchases/history` & `/purchases/<id>`)**: Filterable by supplier and date range, with full itemized batch breakdown.

---

## 3. Required Database Tables & Shared Dependencies
### Database Tables Used
- **Reads:** `users`, `categories`, `medicines`, `batches`, `suppliers`, `purchases`, `purchase_items`
- **Writes:** `suppliers`, `purchases`, `purchase_items`, `batches` (insert new batch or increment existing batch quantity)

### Shared Dependencies (Provided by Kawser Ahmed Asif's Core Package)
- `app.py` (auto-registers `modules.purchases.routes.purchases_bp`)
- `database.py` (`get_db`, `init_db`)
- `modules/auth/decorators.py` (`role_required`)
- `templates/base.html` and `static/css/style.css`

> **No duplicate shared files** are included in this ZIP so extracting it into the main MSMS repository causes zero merge conflicts.

---

## 4. Installation, Execution & Testing
### Standalone Unit Tests (No Core Required)
```bash
python -m unittest tests/test_joachim_purchases.py -v
```
### Running Inside Main MSMS Application
1. Ensure Kawser's core package (`MSMS_Kawser_Ahmed_Asif.zip`) is extracted in `msms/`.
2. Extract `MSMS_Joachim_Badhon_Boiragee.zip` into the same `msms/` root folder.
3. Run:
```bash
pip install -r requirements.txt
python app.py
```
4. Log in as `manager` (`manager123`) or `admin` (`admin123`) and navigate to **Suppliers** (`/purchases/suppliers`) or **Purchases** (`/purchases/new`).

---

## 5. Module Integration Guide
- `app.py` automatically imports `from modules.purchases.routes import purchases_bp` and registers the blueprint at `/purchases`.
- `templates/base.html` automatically displays the **Suppliers** and **Purchases** navigation links for `admin` and `manager` roles (hidden from `staff`).
- Stock added through purchases immediately becomes available in Kawser's **Inventory/Dashboard/Reports** and sellable via FEFO in Esha's **Sales POS** module.
# MSMS_Joachim_Badhon_Boiragee
