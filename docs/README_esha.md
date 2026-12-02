# MSMS — Esha Khan's Module (Sales, FEFO Billing & Printable Invoice)
**Assigned Modules:** Sales Management, Sales POS Interface, Live Medicine Search, Multiple Medicine Sales, FEFO Batch Selection, Expiry Validation, Available Stock Validation, Discount & Bill Calculation, SQLite Transaction Logic (Commit & Rollback), Stock Reduction, Printable Invoice.

---

## 1. Folder Structure & Exact File Paths
```text
msms/
├── modules/
│   └── sales/
│       ├── __init__.py
│       ├── routes.py
│       └── services.py
├── static/
│   ├── css/sales.css
│   └── js/sales.js
├── templates/
│   └── sales/
│       ├── pos.html
│       ├── history.html
│       └── invoice.html
├── tests/
│   └── test_esha_sales.py
└── README.md
```

---

## 2. How This Module Works
- **Medicine Search (`/sales/api/search`)**: Queries `medicines`, `categories`, and `batches` to display only non-expired valid stock (`expiry_date >= today AND quantity > 0`), the earliest expiry date, and the selling price of the earliest valid batch.
- **FEFO Allocation (`allocate_fefo_batches`)**: Orders valid batches by `expiry_date ASC, id ASC`. If the first batch does not cover the requested quantity, the remainder is automatically allocated from subsequent valid batches.
- **Expiry & Stock Validation**: Expired batches (`expiry_date < today`) are strictly blocked. If total valid stock is less than the requested quantity, a `SaleValidationError` is raised with a clear message.
- **Discount & Bill Calculation (`calculate_bill`)**: Supports both fixed-amount and percentage discounts, rejecting negative discounts or discounts exceeding the subtotal.
- **Atomic SQLite Transaction (`complete_sale`)**: Uses `BEGIN IMMEDIATE`, inserts the `sales` record, inserts batch-wise `sale_items`, and deducts `batches.quantity`. Any error triggers an explicit `ROLLBACK` so stock is never partially modified.
- **Printable Invoice (`/sales/invoice/<sale_id>`)**: Renders an itemized receipt showing medicine, batch number, expiry date, quantity, unit price, discount, and net total, with print-ready `@media print` styling.

---

## 3. Required Database Tables & Shared Dependencies
### Database Tables Used
- **Reads:** `users`, `categories`, `medicines`, `batches`
- **Writes:** `sales`, `sale_items`, `batches` (quantity decrement)

### Shared Dependencies (Provided by Kawser Ahmed Asif's Core Package)
- `app.py` (auto-registers `modules.sales.routes.sales_bp`)
- `database.py` (`get_db`, `init_db`)
- `modules/auth/decorators.py` (`role_required`)
- `templates/base.html` and `static/css/style.css`

> **No duplicate shared files** are included in this ZIP so extracting it into the main MSMS repository causes zero merge conflicts.

---

## 4. Installation, Execution & Testing
### Standalone Unit Tests (No Core Required)
```bash
python -m unittest tests/test_esha_sales.py -v
```
### Running Inside Main MSMS Application
1. Ensure Kawser's core package (`MSMS_Kawser_Ahmed_Asif.zip`) is extracted in `msms/`.
2. Extract `MSMS_Esha_Khan.zip` into the same `msms/` root folder.
3. Run:
```bash
pip install -r requirements.txt
python app.py
```
4. Log in as `staff` (`staff123`), `manager` (`manager123`), or `admin` (`admin123`) and navigate to **Sales POS** (`/sales/`).

---

## 5. Module Integration Guide
- `app.py` automatically imports `from modules.sales.routes import sales_bp` and registers the blueprint at `/sales`.
- `templates/base.html` automatically shows the **Sales POS** and **Sales History** navigation links once `sales_bp` is present.
- All completed sales immediately appear in Kawser's **Dashboard** and **Daily/Monthly Sales Reports**, and consume stock added by Joachim's **Purchase Management** module.
