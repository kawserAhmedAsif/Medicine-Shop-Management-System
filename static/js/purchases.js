document.addEventListener("DOMContentLoaded", function () {
    // Dynamic Purchase Item Rows & Live Total Cost Calculation
    const itemsBody = document.getElementById("purchase-items-body");
    const addRowBtn = document.getElementById("add-item-row-btn");
    const totalCostEl = document.getElementById("purchase-total-cost");

    function recalcPurchaseTotals() {
        if (!itemsBody || !totalCostEl) return;
        let grandTotal = 0;
        itemsBody.querySelectorAll(".purchase-item-row").forEach(function (row) {
            const qty = parseFloat(row.querySelector(".p-qty").value) || 0;
            const cost = parseFloat(row.querySelector(".p-cost").value) || 0;
            const line = qty * cost;
            row.querySelector(".p-line-total").textContent = line.toFixed(2);
            grandTotal += line;
        });
        totalCostEl.textContent = grandTotal.toFixed(2);
    }

    if (itemsBody && addRowBtn) {
        addRowBtn.addEventListener("click", function () {
            const firstRow = itemsBody.querySelector(".purchase-item-row");
            if (!firstRow) return;
            const clone = firstRow.cloneNode(true);
            clone.querySelectorAll("input").forEach(function (inp) {
                if (inp.classList.contains("p-qty")) inp.value = "1";
                else if (inp.type === "number") inp.value = "0.00";
                else inp.value = "";
            });
            clone.querySelector("select").selectedIndex = 0;
            clone.querySelector(".p-line-total").textContent = "0.00";
            itemsBody.appendChild(clone);
            recalcPurchaseTotals();
        });

        itemsBody.addEventListener("input", recalcPurchaseTotals);
        itemsBody.addEventListener("click", function (e) {
            const btn = e.target.closest(".remove-item-btn");
            if (!btn) return;
            const rows = itemsBody.querySelectorAll(".purchase-item-row");
            if (rows.length > 1) {
                btn.closest(".purchase-item-row").remove();
                recalcPurchaseTotals();
            }
        });
        recalcPurchaseTotals();
    }

    // Live client-side supplier filter on Suppliers page
    const supplierSearch = document.getElementById("supplier-search");
    const supplierBody = document.getElementById("supplier-table-body");
    if (supplierSearch && supplierBody) {
        supplierSearch.addEventListener("input", function () {
            const q = supplierSearch.value.trim().toLowerCase();
            supplierBody.querySelectorAll("tr").forEach(function (row) {
                const text = row.textContent.toLowerCase();
                row.style.display = text.includes(q) ? "" : "none";
            });
        });
    }
});
