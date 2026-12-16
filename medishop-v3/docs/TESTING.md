# Testing summary
Command: `python -m unittest discover -s tests -t . -v`  (43 automated tests)

| Area | Tests |
|---|---|
| Database connection, tables, constraints | test_database_connection_and_tables, test_constraints_reject_negative_stock |
| Login / logout / lockout / session | TestAuth (7 tests) |
| Role permissions, unauthorised API access | TestRBAC (4 tests) |
| CSRF | TestCSRF |
| Medicine / supplier / user CRUD | TestCrud (3 tests) |
| Purchases, stock updates, rollback | TestPurchases (5 tests) |
| Sales, FEFO, expiry block, invoices | TestSales, TestSalesApi |
| Concurrent stock operations | TestConcurrency (6 threads, 10 units -> exactly 2 sales of 4) |
| Low-stock / expiry alerts, reports | TestAlertsAndReports, test_report_input_validation_and_pages |
| Input validation, SQL injection, XSS | TestSales.test_invalid_inputs, TestSalesApi (injection), TestXssAndErrors |
| Error handling, secure headers | TestXssAndErrors, TestAuth.test_session_cookie_flags_and_headers |
| Responsive UI | viewport tag + media query presence only (not tested in a real browser) |
| Forbidden-name scan, no .env | TestRepoHygiene |

Also done manually: every page was loaded with seeded data for all three roles (status 200), and the real
server was started and queried with curl (headers and 302 redirect for unauthenticated access).
