"""Professional .xlsx reports (openpyxl).

Conventions
* Money is stored as integer paisa; Excel gets real numbers (paisa / 100) with a currency number format.
* Totals are live Excel formulas (=SUM(...)), so the sheet stays correct if the user edits or filters it.
* Text cells are ALWAYS written as strings, so a medicine called "=HYPERLINK(...)" can never become a formula.
"""
from datetime import date, datetime
from io import BytesIO

from flask import current_app, send_file
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

TEAL = "0F766E"
NAVY = "0F172A"
LIGHT = "F0FDFA"
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

_thin = Side(style="thin", color="CBD5E1")
BORDER = Border(left=_thin, right=_thin, top=_thin, bottom=_thin)
HEADER_FONT = Font(bold=True, color="FFFFFF", name="Calibri", size=11)
HEADER_FILL = PatternFill("solid", fgColor=TEAL)
TITLE_FONT = Font(bold=True, color="FFFFFF", name="Calibri", size=15)
TITLE_FILL = PatternFill("solid", fgColor=NAVY)
TOTAL_FONT = Font(bold=True, name="Calibri", size=11)
TOTAL_FILL = PatternFill("solid", fgColor="CCFBF1")
ZEBRA = PatternFill("solid", fgColor=LIGHT)

FMT_DATE = "yyyy-mm-dd"
FMT_DATETIME = "yyyy-mm-dd hh:mm"
FMT_INT = "#,##0"
FMT_PCT = "0.0%"


def money_fmt():
    sym = current_app.config.get("CURRENCY_SYMBOL", "\u09f3")
    return f'"{sym}"#,##0.00'


def to_money(cents):
    return round((cents or 0) / 100, 2)


def to_date(text):
    return datetime.strptime(text[:10], "%Y-%m-%d") if text else None


def to_datetime(text):
    if not text:
        return None
    try:
        return datetime.strptime(text[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return to_date(text)


def put(ws, row, col, value, fmt=None, bold=False):
    """Write one cell. Strings are forced to string type (no formula injection)."""
    cell = ws.cell(row=row, column=col)
    cell.value = value
    if isinstance(value, str):
        if cell.data_type == "f":  # openpyxl guessed "formula" because of a leading '='
            cell.data_type = "s"
        cell.alignment = Alignment(vertical="top", wrap_text=False)
    if fmt:
        cell.number_format = fmt
    if bold:
        cell.font = TOTAL_FONT
    return cell


def formula(ws, row, col, text, fmt=None, bold=False):
    cell = ws.cell(row=row, column=col)
    cell.value = text  # starts with '=' -> real formula, written deliberately by us
    if fmt:
        cell.number_format = fmt
    if bold:
        cell.font = TOTAL_FONT
    return cell


def title_block(ws, title, subtitle_lines, ncols):
    """Navy banner (row 1) + grey meta lines. Returns the first free row."""
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max(ncols, 2))
    c = ws.cell(row=1, column=1, value=title)
    c.font, c.fill = TITLE_FONT, TITLE_FILL
    c.alignment = Alignment(vertical="center", indent=1)
    ws.row_dimensions[1].height = 30
    row = 2
    for line in subtitle_lines:
        ws.cell(row=row, column=1, value=line).font = Font(italic=True, color="475569", size=10)
        row += 1
    return row + 1


def header_row(ws, row, headers):
    for i, h in enumerate(headers, start=1):
        c = ws.cell(row=row, column=i, value=h)
        c.font, c.fill, c.border = HEADER_FONT, HEADER_FILL, BORDER
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[row].height = 22
    return row


def style_body(ws, first, last, ncols):
    for r in range(first, last + 1):
        for c in range(1, ncols + 1):
            cell = ws.cell(row=r, column=c)
            cell.border = BORDER
            if (r - first) % 2 == 1:
                cell.fill = ZEBRA


def style_total_row(ws, row, ncols):
    for c in range(1, ncols + 1):
        cell = ws.cell(row=row, column=c)
        cell.font, cell.fill, cell.border = TOTAL_FONT, TOTAL_FILL, BORDER


def finish_sheet(ws, header_row_no, ncols, last_row, landscape=True):
    """Freeze panes below the header, filter, print setup and auto column widths."""
    ws.freeze_panes = ws.cell(row=header_row_no + 1, column=1)
    if last_row > header_row_no:
        ws.auto_filter.ref = f"A{header_row_no}:{get_column_letter(ncols)}{last_row}"
    ws.page_setup.orientation = "landscape" if landscape else "portrait"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = f"{header_row_no}:{header_row_no}"
    autosize(ws, header_row_no)


def autosize(ws, from_row=1, min_w=10, max_w=48):
    widths = {}
    for row in ws.iter_rows(min_row=from_row):
        for cell in row:
            if cell.value is None or cell.coordinate in ws.merged_cells:
                continue
            v = cell.value
            if isinstance(v, (datetime, date)):
                n = 16
            elif isinstance(v, float):
                n = len(f"{v:,.2f}") + 4
            else:
                n = max(len(part) for part in str(v).split("\n"))
                if isinstance(v, str) and v.startswith("="):
                    n = 14
            widths[cell.column] = max(widths.get(cell.column, 0), n)
    for col, n in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = max(min_w, min(max_w, n + 3))


def meta_lines(user_name, start=None, end=None, extra=None):
    lines = [f"{current_app.config.get('SHOP_NAME', 'MediShop')} - generated {datetime.now():%Y-%m-%d %H:%M} by {user_name}"]
    if start and end:
        lines.append(f"Period: {start} to {end}")
    if extra:
        lines.append(extra)
    return lines


def new_workbook(user_name):
    wb = Workbook()
    wb.properties.creator = f"MediShop ({user_name})"
    wb.properties.title = "MediShop report"
    return wb


def data_sheet(wb, name, title, headers, rows, formats, meta, total_cols=(), first=False, note=None):
    """Generic table sheet: title banner, header, data rows, totals row with =SUM() for total_cols.
    rows: list of lists (values or '=formula' strings prefixed with FORMULA:). Returns (ws, header_row, first, last)."""
    ws = wb.active if first else wb.create_sheet()
    ws.title = name
    ncols = len(headers)
    lines = list(meta) + ([note] if note else [])
    hdr = title_block(ws, title, lines, ncols)
    header_row(ws, hdr, headers)
    r = hdr + 1
    first_row = r
    for values in rows:
        for c, v in enumerate(values, start=1):
            fmt = formats[c - 1]
            if isinstance(v, str) and v.startswith("FORMULA:"):
                formula(ws, r, c, "=" + v[8:].replace("{r}", str(r)), fmt)
            else:
                put(ws, r, c, v, fmt)
        r += 1
    last_row = r - 1
    style_body(ws, first_row, last_row, ncols)
    if rows:
        put(ws, r, 1, "TOTAL")
        for c in total_cols:
            L = get_column_letter(c)
            formula(ws, r, c, f"=SUM({L}{first_row}:{L}{last_row})", formats[c - 1])
        style_total_row(ws, r, ncols)
    finish_sheet(ws, hdr, ncols, last_row)
    return ws, hdr, first_row, last_row


def kpi_sheet(wb, title, meta, _unused=None, first=True):
    """Creates the 'Summary' sheet with its banner; _fill_kpis() adds the metric rows once the other sheets exist
    (the KPI formulas point at ranges on those sheets)."""
    ws = wb.active if first else wb.create_sheet()
    ws.title = "Summary"
    title_block(ws, title, meta, 3)
    return ws


# --------------------------------------------------------------------------------------------- workbooks
def sales_workbook(invoices, lines, start, end, user_name, category_name=None):
    wb, M = new_workbook(user_name), money_fmt()
    meta = meta_lines(user_name, start, end, f"Category filter: {category_name}" if category_name else None)
    if category_name:
        # With a category filter only line items are meaningful (invoice discounts span categories).
        sheet_rows = [[l["invoice_no"], to_datetime(l["sale_date"]), l["cashier"], l["customer_name"] or "-", l["medicine"],
                       l["strength"], l["category"], l["batch_no"], l["quantity"], to_money(l["unit_price"]),
                       "FORMULA:I{r}*J{r}", to_money(l["unit_cost"]), "FORMULA:I{r}*L{r}", "FORMULA:K{r}-M{r}"] for l in lines]
        hdr = ["Invoice", "Date", "Cashier", "Customer", "Medicine", "Strength", "Category", "Batch", "Qty", "Unit price",
               "Line revenue", "Unit cost", "Line cost", "Gross profit"]
        fmts = [None, FMT_DATETIME, None, None, None, None, None, None, FMT_INT, M, M, M, M, M]
        kpi = kpi_sheet(wb, "Sales summary", meta, [], first=True)
        ws, h, f, l_ = data_sheet(wb, "Line items", "Sales - line items", hdr, sheet_rows, fmts, meta, (9, 11, 13, 14))
        rng = lambda col: f"'Line items'!{col}{f}:{col}{max(l_, f)}"
        kpis = [("Line items", f"=COUNTA({rng('A')})", FMT_INT), ("Units sold", f"=SUM({rng('I')})", FMT_INT),
                ("Revenue (before invoice discounts)", f"=SUM({rng('K')})", M), ("Cost of goods sold", f"=SUM({rng('M')})", M),
                ("Gross profit", f"=SUM({rng('N')})", M)]
        _fill_kpis(kpi, kpis)
        return wb

    inv_rows = [[i["invoice_no"], to_datetime(i["sale_date"]), i["cashier"], i["customer_name"] or "-", i["payment_method"].title(),
                 to_money(i["subtotal"]), to_money(i["discount"]), to_money(i["tax"]), "FORMULA:F{r}-G{r}+H{r}"] for i in invoices]
    inv_hdr = ["Invoice", "Date", "Cashier", "Customer", "Payment", "Subtotal", "Discount", "Tax", "Total"]
    inv_fmts = [None, FMT_DATETIME, None, None, None, M, M, M, M]
    summary = kpi_sheet(wb, "Sales summary", meta, [], first=True)
    ws, h, f, l_ = data_sheet(wb, "Invoices", "Sales - invoices", inv_hdr, inv_rows, inv_fmts, meta, (6, 7, 8, 9))
    L = lambda col: f"Invoices!{col}{f}:{col}{max(l_, f)}"
    line_rows = [[x["invoice_no"], to_datetime(x["sale_date"]), x["cashier"], x["medicine"], x["strength"], x["category"],
                  x["batch_no"], x["quantity"], to_money(x["unit_price"]), "FORMULA:H{r}*I{r}", to_money(x["unit_cost"]),
                  "FORMULA:H{r}*K{r}"] for x in lines]
    line_hdr = ["Invoice", "Date", "Cashier", "Medicine", "Strength", "Category", "Batch", "Qty", "Unit price", "Line revenue",
                "Unit cost", "Line cost"]
    line_fmts = [None, FMT_DATETIME, None, None, None, None, None, FMT_INT, M, M, M, M]
    ws2, h2, f2, l2 = data_sheet(wb, "Line items", "Sales - line items", line_hdr, line_rows, line_fmts, meta, (8, 10, 12))
    cogs = f"SUM('Line items'!L{f2}:L{max(l2, f2)})"
    kpis = [("Invoices", f"=COUNTA({L('A')})", FMT_INT), ("Gross sales (subtotal)", f"=SUM({L('F')})", M),
            ("Discounts given", f"=SUM({L('G')})", M), ("Tax collected", f"=SUM({L('H')})", M),
            ("Net revenue incl. tax", f"=SUM({L('I')})", M), ("Cost of goods sold", f"={cogs}", M),
            ("Estimated gross profit", f"=SUM({L('F')})-SUM({L('G')})-{cogs}", M),
            ("Average invoice", f"=IFERROR(SUM({L('I')})/COUNTA({L('A')}),0)", M)]
    _fill_kpis(summary, kpis)
    return wb


def _fill_kpis(ws, kpis):
    r = ws.max_row + 2
    header_row(ws, r, ["Metric", "Value"])
    r += 1
    start = r
    for label, val, fmt in kpis:
        put(ws, r, 1, label, bold=True)
        if isinstance(val, str) and val.startswith("="):
            formula(ws, r, 2, val, fmt)
        else:
            put(ws, r, 2, val, fmt)
        ws.cell(row=r, column=2).alignment = Alignment(horizontal="right")
        r += 1
    style_body(ws, start, r - 1, 2)
    ws.freeze_panes = ws.cell(row=start, column=1)
    ws.column_dimensions["A"].width = 40
    ws.column_dimensions["B"].width = 24


def purchases_workbook(purchases, lines, start, end, user_name, supplier_name=None):
    wb, M = new_workbook(user_name), money_fmt()
    meta = meta_lines(user_name, start, end, f"Supplier filter: {supplier_name}" if supplier_name else None)
    summary = kpi_sheet(wb, "Purchases summary", meta, [], first=True)
    rows = [[p["id"], to_datetime(p["purchase_date"]), p["supplier"], p["recorded_by"], p["note"] or "", p["lines"],
             to_money(p["total_cost"])] for p in purchases]
    ws, h, f, l_ = data_sheet(wb, "Purchases", "Purchases", ["Purchase #", "Date", "Supplier", "Recorded by", "Note", "Lines",
                              "Total cost"], rows, [FMT_INT, FMT_DATETIME, None, None, None, FMT_INT, M], meta, (6, 7))
    lrows = [[x["purchase_id"], to_datetime(x["purchase_date"]), x["supplier"], x["medicine"], x["strength"], x["batch_no"],
              to_date(x["expiry_date"]), x["quantity"], to_money(x["unit_cost"]), "FORMULA:H{r}*I{r}"] for x in lines]
    ws2, h2, f2, l2 = data_sheet(wb, "Line items", "Purchase line items", ["Purchase #", "Date", "Supplier", "Medicine",
                                 "Strength", "Batch", "Expiry", "Qty", "Unit cost", "Line cost"], lrows,
                                 [FMT_INT, FMT_DATETIME, None, None, None, None, FMT_DATE, FMT_INT, M, M], meta, (8, 10))
    P = lambda col: f"Purchases!{col}{f}:{col}{max(l_, f)}"
    _fill_kpis(summary, [("Purchase orders", f"=COUNTA({P('A')})", FMT_INT), ("Line items", f"=SUM({P('F')})", FMT_INT),
                         ("Total spend", f"=SUM({P('G')})", M),
                         ("Average purchase", f"=IFERROR(SUM({P('G')})/COUNTA({P('A')}),0)", M)])
    return wb


def inventory_workbook(meds, batches, user_name, today, near_days, category_name=None):
    wb, M = new_workbook(user_name), money_fmt()
    meta = meta_lines(user_name, extra=(f"Stock position as of {today:%Y-%m-%d}" +
                                        (f" - category: {category_name}" if category_name else "")))
    summary = kpi_sheet(wb, "Inventory summary", meta, [], first=True)
    limit = (today.toordinal() + near_days)
    near_cut = date.fromordinal(limit).isoformat()
    brow = []
    for b in batches:
        status = "Expired" if b["expiry_date"] < today.isoformat() else (
            "Expiring soon" if b["expiry_date"] <= near_cut else "OK")
        brow.append([b["medicine"], b["strength"], b["brand"], b["category"], b["batch_no"], to_date(b["expiry_date"]),
                     b["quantity"], to_money(b["purchase_price"]), to_money(b["selling_price"]), "FORMULA:G{r}*H{r}", status])
    bws, bh, bf, bl = data_sheet(wb, "Batches", "Stock by batch", ["Medicine", "Strength", "Brand", "Category", "Batch", "Expiry",
                                 "Qty", "Unit cost", "Selling price", "Stock value (cost)", "Status"], brow,
                                 [None, None, None, None, None, FMT_DATE, FMT_INT, M, M, M, None], meta, (7, 10))
    mrow = []
    for m in meds:
        low = "Low" if m["valid_stock"] <= m["min_stock"] else "OK"
        mrow.append([m["name"], m["strength"], m["brand"], m["category"] or "Uncategorised", m["min_stock"], m["valid_stock"],
                     m["expired_stock"], to_date(m["next_expiry"]), low])
    mws, mh, mf, ml = data_sheet(wb, "Medicines", "Stock by medicine", ["Medicine", "Strength", "Brand", "Category", "Reorder level",
                                 "Valid stock", "Expired stock", "Next expiry", "Stock level"], mrow,
                                 [None, None, None, None, FMT_INT, FMT_INT, FMT_INT, FMT_DATE, None], meta, (6, 7))
    B = lambda col: f"Batches!{col}{bf}:{col}{max(bl, bf)}"
    Mm = lambda col: f"Medicines!{col}{mf}:{col}{max(ml, mf)}"
    _fill_kpis(summary, [("Medicines", f"=COUNTA({Mm('A')})", FMT_INT), ("Units in stock (all batches)", f"=SUM({B('G')})", FMT_INT),
                         ("Stock value at cost", f"=SUMIFS({B('J')},{B('K')},\"<>Expired\")", M),
                         ("Value of expired stock (write-off)", f"=SUMIFS({B('J')},{B('K')},\"Expired\")", M),
                         ("Medicines at/below reorder level", f"=COUNTIF({Mm('I')},\"Low\")", FMT_INT),
                         ("Batches expiring soon", f"=COUNTIF({B('K')},\"Expiring soon\")", FMT_INT),
                         ("Expired batches with stock", f"=COUNTIF({B('K')},\"Expired\")", FMT_INT)])
    return wb


def profit_loss_workbook(days, meds, spend_cents, start, end, user_name):
    wb, M = new_workbook(user_name), money_fmt()
    meta = meta_lines(user_name, start, end, "Revenue = subtotal - discount (tax excluded). Cost = purchase price of the batches sold.")
    summary = kpi_sheet(wb, "Profit & loss", meta, [], first=True)
    drows = [[to_date(d["day"]), d["invoices"], to_money(d["subtotal"]), to_money(d["discount"]), "FORMULA:C{r}-D{r}",
              to_money(d["cogs"]), "FORMULA:E{r}-F{r}", "FORMULA:IFERROR(G{r}/E{r},0)"] for d in days]
    dws, dh, df, dl = data_sheet(wb, "By day", "Profit & loss by day", ["Date", "Invoices", "Subtotal", "Discounts", "Net revenue",
                                 "Cost of goods", "Gross profit", "Margin"], drows,
                                 [FMT_DATE, FMT_INT, M, M, M, M, M, FMT_PCT], meta, (2, 3, 4, 5, 6, 7))
    if drows:  # the total row's margin is a ratio of totals, not a sum
        tr = dl + 1
        formula(dws, tr, 8, f"=IFERROR(G{tr}/E{tr},0)", FMT_PCT)
    mrows = [[m["medicine"], m["strength"], m["qty"], to_money(m["revenue"]), to_money(m["cogs"]), "FORMULA:D{r}-E{r}",
              "FORMULA:IFERROR(F{r}/D{r},0)"] for m in meds]
    data_sheet(wb, "By medicine", "Profit by medicine", ["Medicine", "Strength", "Units sold", "Revenue (before invoice discounts)",
               "Cost of goods", "Gross profit", "Margin"], mrows, [None, None, FMT_INT, M, M, M, FMT_PCT], meta, (3, 4, 5, 6))
    D = lambda col: f"'By day'!{col}{df}:{col}{max(dl, df)}"
    _fill_kpis(summary, [("Invoices", f"=SUM({D('B')})", FMT_INT), ("Gross sales", f"=SUM({D('C')})", M),
                         ("Discounts", f"=SUM({D('D')})", M), ("Net revenue", f"=SUM({D('E')})", M),
                         ("Cost of goods sold", f"=SUM({D('F')})", M), ("Gross profit", f"=SUM({D('G')})", M),
                         ("Gross margin", f"=IFERROR(SUM({D('G')})/SUM({D('E')}),0)", FMT_PCT),
                         ("Stock purchased in period (cash view)", to_money(spend_cents), M)])
    return wb


def audit_log_workbook(rows, user_name):
    wb = new_workbook(user_name)
    data_sheet(wb, "Audit log", "Audit log", ["When", "User", "Action", "Details", "IP address"],
               [[to_datetime(r["created_at"]), r["username"] or "-", r["action"], r["details"] or "", r["ip_address"] or ""] for r in rows],
               [FMT_DATETIME, None, None, None, None], meta_lines(user_name), first=True)
    return wb


def send_workbook(wb, name):
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, mimetype=XLSX_MIME, as_attachment=True,
                     download_name=f"medishop_{name}_{datetime.now():%Y%m%d_%H%M}.xlsx")
