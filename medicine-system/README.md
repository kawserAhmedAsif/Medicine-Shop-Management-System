# Medicine Shop Management System (MSMS)

## Overview
A web-based pharmacy inventory, batch-expiry, purchase, and sales management system built with HTML5, CSS3, and JavaScript.

## Main Modules
- **Role-Based Sign In (`index.html`):** Supports Administrator, Manager / Shop Owner, and Sales Staff accounts. Displays the signed-in user's name, initials, and role in the dashboard header.
- **Product & Batch List (`dashboard.html` — Products):** Tracks medicines across 8 categories with summary counters, category/status filters, batch expiry dates, new medicine entry, and CSV export.
- **Order List (`dashboard.html` — Orders):** Tracks total, completed, pending, and cancelled orders with payment and order status indicators.
- **POS Billing (`dashboard.html` — Sales):** Blocks out-of-stock/expired items, calculates subtotals and discounts, generates invoices, and deducts stock automatically.
- **Supplier Purchases (`dashboard.html` — Purchases):** Records supplier deliveries and updates batch stock quantities.

## How to Run
1. Extract the `.zip` archive.
2. Open `medicine-system/index.html` in a web browser, or run `python -m http.server 8000` inside `medicine-system` and visit `http://localhost:8000`.
3. Sign in with any team account (`asif` / `Administrator`, `fahim` / `Manager`, `esha` / `Sales Staff`) or type your own name and role.
