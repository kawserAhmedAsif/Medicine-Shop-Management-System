// Sales cart. The numbers shown here are ESTIMATES only; the server recalculates everything (FEFO, expiry, totals).
document.addEventListener('DOMContentLoaded', function () {
  var cart = [];
  var $ = function (id) { return document.getElementById(id); };
  var csrf = document.querySelector('meta[name="csrf-token"]').content;
  var timer = null;

  function fmt(cents) { return (cents / 100).toFixed(2); }
  function toCents(text) {
    var m = /^\s*(\d+)(?:\.(\d{1,2}))?\s*$/.exec(text || '');
    if (!m) { return 0; }
    return parseInt(m[1], 10) * 100 + parseInt((m[2] || '0').padEnd(2, '0'), 10);
  }
  function showError(msg) { var box = $('sale-msg'); box.textContent = msg; box.classList.toggle('hidden', !msg); }

  function render() {
    var tbody = $('cart'); tbody.textContent = '';
    var subtotal = 0;
    cart.forEach(function (it, idx) {
      var tr = document.createElement('tr');
      var line = it.qty * it.price; subtotal += line;
      var c1 = document.createElement('td'); c1.textContent = it.name + ' ' + it.strength + ' (stock ' + it.stock + ')';
      var c2 = document.createElement('td'); var inp = document.createElement('input');
      inp.type = 'number'; inp.min = '1'; inp.value = it.qty; inp.setAttribute('aria-label', 'Quantity');
      inp.addEventListener('change', function () { it.qty = Math.max(1, parseInt(inp.value, 10) || 1); render(); });
      c2.appendChild(inp);
      var c3 = document.createElement('td'); c3.textContent = fmt(it.price);
      var c4 = document.createElement('td'); c4.textContent = fmt(line);
      var c5 = document.createElement('td'); var rm = document.createElement('button');
      rm.type = 'button'; rm.className = 'btn small danger'; rm.textContent = 'Remove';
      rm.addEventListener('click', function () { cart.splice(idx, 1); render(); });
      c5.appendChild(rm);
      [c1, c2, c3, c4, c5].forEach(function (c) { tr.appendChild(c); });
      tbody.appendChild(tr);
    });
    var disc = Math.min(toCents($('discount').value), subtotal);
    $('subtotal').textContent = fmt(subtotal);
    $('total').textContent = fmt(subtotal - disc);
    $('empty-cart').classList.toggle('hidden', cart.length > 0);
  }

  function search() {
    var q = $('search').value.trim(); var box = $('results'); box.textContent = '';
    if (!q) { return; }
    fetch('/api/medicines/search?q=' + encodeURIComponent(q), { credentials: 'same-origin' })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (!data.ok || !data.results.length) { box.textContent = 'No medicines found.'; return; }
        data.results.forEach(function (m) {
          var b = document.createElement('button'); b.type = 'button'; b.className = 'btn';
          b.textContent = m.name + ' ' + m.strength + ' ' + m.brand + ' - stock ' + m.stock + (m.stock ? ' - ' + fmt(m.price_cents) : ' (unavailable)');
          b.disabled = m.stock <= 0;
          b.addEventListener('click', function () {
            var ex = cart.find(function (c) { return c.id === m.id; });
            if (ex) { ex.qty += 1; } else { cart.push({ id: m.id, name: m.name, strength: m.strength, stock: m.stock, price: m.price_cents, qty: 1 }); }
            showError(''); render();
          });
          box.appendChild(b);
        });
      }).catch(function () { box.textContent = 'Search failed. Please try again.'; });
  }

  $('search').addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(search, 250); });
  $('discount').addEventListener('input', render);
  $('checkout').addEventListener('click', function () {
    if (!cart.length) { showError('Add at least one medicine.'); return; }
    var btn = $('checkout'); btn.disabled = true; btn.textContent = 'Saving...';
    fetch('/api/sales', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      body: JSON.stringify({
        items: cart.map(function (c) { return { medicine_id: c.id, quantity: c.qty }; }),
        discount: $('discount').value, customer_name: $('customer').value
      })
    }).then(function (r) { return r.json(); }).then(function (data) {
      if (data.ok) { window.location = data.invoice_url; return; }
      showError(data.error || 'Sale failed.'); btn.disabled = false; btn.textContent = 'Complete sale';
    }).catch(function () { showError('Network error. Nothing was saved.'); btn.disabled = false; btn.textContent = 'Complete sale'; });
  });
  render();
});
