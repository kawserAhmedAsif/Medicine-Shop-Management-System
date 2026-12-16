-- MediShop / MSMS database schema (SQLite). Money is stored as INTEGER paisa (1 BDT = 100) to avoid float errors.
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS roles (
    name TEXT PRIMARY KEY,
    description TEXT NOT NULL
);
INSERT OR IGNORE INTO roles (name, description) VALUES
    ('admin',   'Administrator: manages users, views reports'),
    ('manager', 'Manager / Shop Owner: inventory, suppliers, purchases, reports, sales'),
    ('staff',   'Sales Staff: searches medicines, makes sales, prints invoices');

CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    username        TEXT NOT NULL UNIQUE,
    full_name       TEXT NOT NULL,
    password_hash   TEXT NOT NULL,
    role            TEXT NOT NULL REFERENCES roles(name),
    is_active       INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until    TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS categories (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS medicines (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    name         TEXT NOT NULL,
    generic_name TEXT,
    brand        TEXT NOT NULL DEFAULT '',
    strength     TEXT NOT NULL DEFAULT '',
    manufacturer TEXT,
    category_id  INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    min_stock    INTEGER NOT NULL DEFAULT 10 CHECK (min_stock >= 0),
    is_active    INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    created_at   TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE (name, brand, strength)
);
CREATE INDEX IF NOT EXISTS idx_medicines_name ON medicines(name);
CREATE INDEX IF NOT EXISTS idx_medicines_generic ON medicines(generic_name);

CREATE TABLE IF NOT EXISTS batches (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    medicine_id    INTEGER NOT NULL REFERENCES medicines(id),
    batch_no       TEXT NOT NULL,
    quantity       INTEGER NOT NULL CHECK (quantity >= 0),
    expiry_date    TEXT NOT NULL CHECK (expiry_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    purchase_price INTEGER NOT NULL CHECK (purchase_price >= 0),
    selling_price  INTEGER NOT NULL CHECK (selling_price >= 0),
    created_at     TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE (medicine_id, batch_no)
);
CREATE INDEX IF NOT EXISTS idx_batches_fefo ON batches(medicine_id, expiry_date, id);
CREATE INDEX IF NOT EXISTS idx_batches_expiry ON batches(expiry_date);

CREATE TABLE IF NOT EXISTS suppliers (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE,
    phone      TEXT,
    email      TEXT,
    address    TEXT,
    is_active  INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS purchases (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    supplier_id   INTEGER NOT NULL REFERENCES suppliers(id),
    user_id       INTEGER NOT NULL REFERENCES users(id),
    purchase_date TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    total_cost    INTEGER NOT NULL CHECK (total_cost >= 0),
    note          TEXT
);
CREATE INDEX IF NOT EXISTS idx_purchases_supplier ON purchases(supplier_id);
CREATE INDEX IF NOT EXISTS idx_purchases_date ON purchases(purchase_date);

CREATE TABLE IF NOT EXISTS purchase_items (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    purchase_id INTEGER NOT NULL REFERENCES purchases(id) ON DELETE CASCADE,
    batch_id    INTEGER NOT NULL REFERENCES batches(id),
    quantity    INTEGER NOT NULL CHECK (quantity > 0),
    unit_cost   INTEGER NOT NULL CHECK (unit_cost >= 0)
);

CREATE TABLE IF NOT EXISTS sales (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    invoice_no    TEXT NOT NULL UNIQUE,
    user_id       INTEGER NOT NULL REFERENCES users(id),
    sale_date     TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    customer_name TEXT,
    subtotal      INTEGER NOT NULL CHECK (subtotal >= 0),
    discount      INTEGER NOT NULL DEFAULT 0 CHECK (discount >= 0),
    tax           INTEGER NOT NULL DEFAULT 0 CHECK (tax >= 0),
    total         INTEGER NOT NULL CHECK (total >= 0),
    payment_method TEXT NOT NULL DEFAULT 'cash' CHECK (payment_method IN ('cash','card','mobile')),
    CHECK (discount <= subtotal)
);
CREATE INDEX IF NOT EXISTS idx_sales_date ON sales(sale_date);
CREATE INDEX IF NOT EXISTS idx_sales_user ON sales(user_id);

CREATE TABLE IF NOT EXISTS sale_items (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id    INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    batch_id   INTEGER NOT NULL REFERENCES batches(id),
    quantity   INTEGER NOT NULL CHECK (quantity > 0),
    unit_price INTEGER NOT NULL CHECK (unit_price >= 0),
    unit_cost  INTEGER NOT NULL CHECK (unit_cost >= 0)
);
CREATE INDEX IF NOT EXISTS idx_sale_items_sale ON sale_items(sale_id);

CREATE TABLE IF NOT EXISTS inventory_transactions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id      INTEGER NOT NULL REFERENCES batches(id),
    tx_type       TEXT NOT NULL CHECK (tx_type IN ('PURCHASE','SALE','ADJUST_IN','ADJUST_OUT')),
    quantity      INTEGER NOT NULL CHECK (quantity > 0),
    balance_after INTEGER NOT NULL CHECK (balance_after >= 0),
    ref_type      TEXT,
    ref_id        INTEGER,
    note          TEXT,
    user_id       INTEGER REFERENCES users(id),
    created_at    TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_invtx_batch ON inventory_transactions(batch_id, id);

CREATE TABLE IF NOT EXISTS activity_logs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER REFERENCES users(id),
    action     TEXT NOT NULL,
    details    TEXT,
    ip_address TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_logs_created ON activity_logs(created_at);

-- =====================================================================================================
-- v3: enterprise modules. Everything below is additive (CREATE IF NOT EXISTS); existing data is untouched.
-- Percentages are stored as integer BASIS POINTS (1% = 100) so no floating point is ever involved.
-- =====================================================================================================
INSERT OR IGNORE INTO roles (name, description) VALUES
    ('super_admin', 'Super Administrator: full control, policies, permissions'),
    ('customer',    'Customer / verified employee family member: own purchases only');

CREATE TABLE IF NOT EXISTS system_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_by INTEGER REFERENCES users(id),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS role_permissions (
    role       TEXT NOT NULL REFERENCES roles(name),
    permission TEXT NOT NULL,
    PRIMARY KEY (role, permission)
);

CREATE TABLE IF NOT EXISTS discount_policies (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    kind        TEXT NOT NULL CHECK (kind IN ('role','customer','promo')),
    subject     TEXT NOT NULL,                        -- role name | 'general' / 'family' | promo slug
    name        TEXT NOT NULL,
    default_bp  INTEGER NOT NULL CHECK (default_bp BETWEEN 0 AND 10000),
    max_bp      INTEGER NOT NULL CHECK (max_bp BETWEEN 0 AND 10000),
    category_id INTEGER REFERENCES categories(id),    -- promo only: limit to one category
    valid_from  TEXT,
    valid_to    TEXT,
    is_active   INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    updated_by  INTEGER REFERENCES users(id),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE (kind, subject),
    CHECK (default_bp <= max_bp)
);

CREATE TABLE IF NOT EXISTS discount_restrictions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    scope_type TEXT NOT NULL CHECK (scope_type IN ('medicine','category')),
    scope_id   INTEGER NOT NULL,
    max_bp     INTEGER NOT NULL CHECK (max_bp BETWEEN 0 AND 10000),
    note       TEXT,
    is_active  INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    UNIQUE (scope_type, scope_id)
);

CREATE TABLE IF NOT EXISTS customers (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_code  TEXT UNIQUE,
    full_name      TEXT NOT NULL,
    mobile         TEXT,
    email          TEXT,
    address        TEXT,
    category       TEXT NOT NULL DEFAULT 'general' CHECK (category IN ('general','family')),
    status         TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','inactive')),
    user_id        INTEGER UNIQUE REFERENCES users(id),
    created_by     INTEGER REFERENCES users(id),
    created_at     TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_customers_mobile ON customers(mobile) WHERE mobile IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_customers_name ON customers(full_name);

CREATE TABLE IF NOT EXISTS employee_profiles (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL UNIQUE REFERENCES users(id),
    employee_code TEXT UNIQUE,
    designation   TEXT,
    joined_on     TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS employee_family_members (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    employee_id   INTEGER NOT NULL REFERENCES employee_profiles(id),
    full_name     TEXT NOT NULL,
    relationship  TEXT NOT NULL CHECK (relationship IN ('spouse','child','parent','sibling')),
    mobile        TEXT,
    status        TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','verified','rejected','revoked')),
    requested_by  INTEGER NOT NULL REFERENCES users(id),
    verification_requested_by INTEGER REFERENCES users(id),
    decided_by    INTEGER REFERENCES users(id),
    decided_at    TEXT,
    decision_note TEXT,
    membership_id TEXT UNIQUE,
    customer_id   INTEGER UNIQUE REFERENCES customers(id),
    created_at    TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    UNIQUE (employee_id, full_name, relationship)
);

CREATE TABLE IF NOT EXISTS discount_approvals (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    requested_by   INTEGER NOT NULL REFERENCES users(id),
    customer_id    INTEGER REFERENCES customers(id),
    requested_bp   INTEGER NOT NULL CHECK (requested_bp BETWEEN 1 AND 10000),
    cart_hash      TEXT NOT NULL,
    reason         TEXT,
    status         TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','used','expired')),
    decided_by     INTEGER REFERENCES users(id),
    decided_at     TEXT,
    decision_note  TEXT,
    used_sale_id   INTEGER REFERENCES sales(id),
    created_at     TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_approvals_status ON discount_approvals(status, id);

CREATE TABLE IF NOT EXISTS discount_transactions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id         INTEGER NOT NULL UNIQUE REFERENCES sales(id),
    user_id         INTEGER NOT NULL REFERENCES users(id),
    role            TEXT NOT NULL,
    customer_id     INTEGER REFERENCES customers(id),
    category        TEXT NOT NULL,
    requested_bp    INTEGER NOT NULL DEFAULT 0,
    applied_bp      INTEGER NOT NULL DEFAULT 0,
    max_allowed_bp  INTEGER NOT NULL DEFAULT 0,
    discount_amount INTEGER NOT NULL DEFAULT 0,
    approval_id     INTEGER REFERENCES discount_approvals(id),
    created_at      TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS pharmaceutical_manufacturers (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    name      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    logo_file TEXT,
    phone     TEXT,
    email     TEXT,
    address   TEXT,
    website   TEXT,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0,1)),
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);

CREATE TABLE IF NOT EXISTS notifications (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL REFERENCES users(id),
    kind       TEXT NOT NULL,
    title      TEXT NOT NULL,
    body       TEXT,
    link       TEXT,
    is_read    INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0,1)),
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, is_read, id);

-- Audit records are append-only: the database itself refuses UPDATE and DELETE on the audit table.
CREATE TRIGGER IF NOT EXISTS trg_activity_logs_no_update BEFORE UPDATE ON activity_logs
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS trg_activity_logs_no_delete BEFORE DELETE ON activity_logs
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
