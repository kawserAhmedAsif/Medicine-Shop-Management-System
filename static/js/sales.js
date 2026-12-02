document.addEventListener("DOMContentLoaded", function () {
    const searchInput = document.getElementById("medicine-search");
    const resultsBody = document.getElementById("search-results-body");
    const cartBody = document.getElementById("cart-body");
    const discountInput = document.getElementById("discount_value");
    const discountType = document.getElementById("discount_type");
    const subtotalEl = document.getElementById("bill-subtotal");
    const discountEl = document.getElementById("bill-discount");
    const totalEl = document.getElementById("bill-total");
    const saleForm = document.getElementById("sale-form");
    const errorBox = document.getElementById("sales-error");

    const cart = new Map();

    function showError(msg) {
        errorBox.textContent = msg;
        errorBox.style.display = "block";
    }

    function clearError() {
        errorBox.style.display = "none";
        errorBox.textContent = "";
    }

    function recalculateBill() {
        let subtotal = 0;
        cart.forEach(function (item) {
            subtotal += item.quantity * item.price;
        });

        const rawDiscount = parseFloat(discountInput.value) || 0;
        let discountAmt = 0;
        if (discountType.value === "percent") {
            discountAmt = subtotal * Math.min(Math.max(rawDiscount, 0), 100) / 100;
        } else {
            discountAmt = Math.min(Math.max(rawDiscount, 0), subtotal);
        }
        const netTotal = Math.max(0, subtotal - discountAmt);

        subtotalEl.textContent = subtotal.toFixed(2);
        discountEl.textContent = discountAmt.toFixed(2);
        totalEl.textContent = netTotal.toFixed(2);
    }

    function renderCart() {
        cartBody.innerHTML = "";
        if (cart.size === 0) {
            cartBody.innerHTML = '<tr id="empty-cart-row"><td colspan="5" class="muted">No medicines added yet.</td></tr>';
            recalculateBill();
            return;
        }

        cart.forEach(function (item, id) {
            const tr = document.createElement("tr");
            tr.innerHTML = `
                <td>${item.name}
                    <input type="hidden" name="medicine_id[]" value="${id}">
                </td>
                <td>
                    <input type="number" name="quantity[]" class="input-sm cart-qty" data-id="${id}"
                           min="1" max="${item.stock}" value="${item.quantity}">
                </td>
                <td>${item.price.toFixed(2)}</td>
                <td>${(item.quantity * item.price).toFixed(2)}</td>
                <td><button type="button" class="btn btn-sm btn-danger remove-cart-btn" data-id="${id}">X</button></td>
            `;
            cartBody.appendChild(tr);
        });
        recalculateBill();
    }

    function addToCart(id, name, stock, price) {
        clearError();
        if (stock <= 0) {
            showError("Selected medicine has no valid (non-expired) stock.");
            return;
        }
        if (cart.has(id)) {
            const existing = cart.get(id);
            if (existing.quantity + 1 > stock) {
                showError("Requested quantity exceeds available valid stock (" + stock + ").");
                return;
            }
            existing.quantity += 1;
        } else {
            cart.set(id, { id: id, name: name, stock: stock, price: price, quantity: 1 });
        }
        renderCart();
    }

    resultsBody.addEventListener("click", function (e) {
        const btn = e.target.closest(".add-to-cart-btn");
        if (!btn) return;
        addToCart(
            parseInt(btn.dataset.id, 10),
            btn.dataset.name,
            parseInt(btn.dataset.stock, 10),
            parseFloat(btn.dataset.price)
        );
    });

    cartBody.addEventListener("input", function (e) {
        if (!e.target.classList.contains("cart-qty")) return;
        const id = parseInt(e.target.dataset.id, 10);
        const item = cart.get(id);
        if (!item) return;
        const val = parseInt(e.target.value, 10) || 1;
        if (val > item.stock) {
            showError("Only " + item.stock + " valid units available for " + item.name);
            item.quantity = item.stock;
            e.target.value = item.stock;
        } else {
            clearError();
            item.quantity = Math.max(1, val);
        }
        renderCart();
    });

    cartBody.addEventListener("click", function (e) {
        const btn = e.target.closest(".remove-cart-btn");
        if (!btn) return;
        cart.delete(parseInt(btn.dataset.id, 10));
        renderCart();
    });

    discountInput.addEventListener("input", recalculateBill);
    discountType.addEventListener("change", recalculateBill);

    // Live search via Flask JSON API
    let timer = null;
    searchInput.addEventListener("input", function () {
        clearTimeout(timer);
        timer = setTimeout(function () {
            fetch("/sales/api/search?q=" + encodeURIComponent(searchInput.value))
                .then(function (res) { return res.json(); })
                .then(function (data) {
                    resultsBody.innerHTML = "";
                    data.forEach(function (m) {
                        const price = Number(m.unit_price || 0);
                        const actionHtml = m.valid_stock > 0
                            ? `<button type="button" class="btn btn-sm btn-primary add-to-cart-btn"
                                  data-id="${m.id}" data-name="${m.name} (${m.strength})"
                                  data-stock="${m.valid_stock}" data-price="${price}">Add</button>`
                            : '<span class="muted">Unavailable</span>';
                        const tr = document.createElement("tr");
                        tr.innerHTML = `
                            <td><strong>${m.name}</strong><br>
                                <small class="muted">${m.brand} | ${m.strength} | ${m.category_name}</small></td>
                            <td><span class="badge ${m.valid_stock > 0 ? 'badge-success' : 'badge-danger'}">${m.valid_stock}</span></td>
                            <td>${m.earliest_expiry || 'Expired / None'}</td>
                            <td>${price.toFixed(2)}</td>
                            <td>${actionHtml}</td>
                        `;
                        resultsBody.appendChild(tr);
                    });
                });
        }, 200);
    });

    saleForm.addEventListener("submit", function (e) {
        if (cart.size === 0) {
            e.preventDefault();
            showError("Please add at least one medicine before completing the sale.");
        }
    });
});
