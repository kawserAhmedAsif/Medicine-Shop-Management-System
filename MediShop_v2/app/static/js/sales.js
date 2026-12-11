// POS cart. Numbers shown here are ESTIMATES only; the server recalculates everything (FEFO, expiry, discount, tax).
document.addEventListener('DOMContentLoaded', function () {
  var cart = [], pay = 'cash', timer = null;
  var $ = function (id) { return document.getElementById(id); };
  var csrf = document.querySelector('meta[name="csrf-token"]').content;
  var taxPct = parseFloat($('pos').getAttribute('data-tax')) || 0;
  $('taxrate').textContent = taxPct;

  function fmt(cents) { return (cents / 100).toFixed(2); }
  function toCents(text) {
    var m = /^\s*(\d+)(?:\.(\d{1,2}))?\s*$/.exec(text || '');
    return m ? parseInt(m[1], 10) * 100 + parseInt((m[2] || '0').padEnd(2, '0'), 10) : 0;
  }
  function el(tag, text, cls) { var n = document.createElement(tag); if (text !== undefined) { n.textContent = text; } if (cls) { n.className = cls; } return n; }
  function showError(msg) { var box = $('sale-msg'); box.textContent = msg; box.classList.toggle('hidden', !msg); }

  function render() {
    var tbody = $('cart'); tbody.textContent = '';
    var subtotal = 0;
    cart.forEach(function (it, idx) {
      var line = it.qty * it.price; subtotal += line;
      var tr = el('tr');
      var qty = el('div', undefined, 'qty');
      var minus = el('button', '\u2212'); minus.type = 'button'; minus.setAttribute('aria-label', 'Decrease quantity');
      var inp = el('input'); inp.type = 'number'; inp.min = '1'; inp.value = it.qty; inp.setAttribute('aria-label', 'Quantity');
      var plus = el('button', '+'); plus.type = 'button'; plus.setAttribute('aria-label', 'Increase quantity');
      minus.addEventListener('click', function () { it.qty = Math.max(1, it.qty - 1); render(); });
      plus.addEventListener('click', function () { it.qty += 1; render(); });
      inp.addEventListener('change', function () { it.qty = Math.max(1, parseInt(inp.value, 10) || 1); render(); });
      [minus, inp, plus].forEach(function (n) { qty.appendChild(n); });
      var rm = el('button', 'Remove', 'btn small danger'); rm.type = 'button';
      rm.addEventListener('click', function () { cart.splice(idx, 1); render(); });
      var cells = [el('td', String(idx + 1)), el('td', it.name + ' ' + it.strength), el('td', it.batch || '-', 'nowrap'), el('td', it.expiry || '-', 'nowrap'),
                   el('td'), el('td', fmt(it.price), 'num'), el('td', fmt(line), 'num'), el('td')];
      cells[4].appendChild(qty); cells[7].appendChild(rm);
      cells.forEach(function (c) { tr.appendChild(c); });
      tbody.appendChild(tr);
    });
    var disc = Math.min(toCents($('discount').value), subtotal);
    var tax = Math.round((subtotal - disc) * taxPct / 100);
    $('subtotal').textContent = fmt(subtotal);
    $('tax').textContent = fmt(tax);
    $('total').textContent = fmt(subtotal - disc + tax);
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
          var b = el('button', undefined, 'result'); b.type = 'button'; b.disabled = m.stock <= 0;
          var left = el('span'); left.appendChild(el('strong', m.name + ' ' + m.strength + ' ' + m.brand));
          left.appendChild(el('small', m.stock > 0 ? 'Batch ' + m.batch_no + ' \u00b7 exp ' + m.expiry_date + ' \u00b7 stock ' + m.stock : 'Out of stock / expired', 'muted'));
          b.appendChild(left); b.appendChild(el('strong', m.stock > 0 ? fmt(m.price_cents) : '-'));
          b.addEventListener('click', function () {
            var ex = cart.find(function (c) { return c.id === m.id; });
            if (ex) { ex.qty += 1; } else {
              cart.push({ id: m.id, name: m.name, strength: m.strength, price: m.price_cents, batch: m.batch_no, expiry: m.expiry_date, qty: 1 });
            }
            showError(''); render();
          });
          box.appendChild(b);
        });
      }).catch(function () { box.textContent = 'Search failed. Please try again.'; });
  }

  document.querySelectorAll('.paymode').forEach(function (btn) {
    btn.addEventListener('click', function () {
      pay = btn.getAttribute('data-pay');
      document.querySelectorAll('.paymode').forEach(function (o) { o.setAttribute('aria-pressed', String(o === btn)); });
    });
  });
  $('search').addEventListener('input', function () { clearTimeout(timer); timer = setTimeout(search, 250); });
  $('discount').addEventListener('input', render);
  $('clear').addEventListener('click', function () { cart = []; $('discount').value = '0'; showError(''); render(); });
  $('checkout').addEventListener('click', function () {
    if (!cart.length) { showError('Add at least one medicine.'); return; }
    var btn = $('checkout'); btn.disabled = true; btn.textContent = 'Saving...';
    fetch('/api/sales', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      body: JSON.stringify({
        items: cart.map(function (c) { return { medicine_id: c.id, quantity: c.qty }; }),
        discount: $('discount').value, customer_name: $('customer').value, payment_method: pay
      })
    }).then(function (r) { return r.json(); }).then(function (data) {
      if (data.ok) { window.location = data.invoice_url; return; }
      showError(data.error || 'Sale failed.'); btn.disabled = false; btn.textContent = 'Complete sale';
    }).catch(function () { showError('Network error. Nothing was saved.'); btn.disabled = false; btn.textContent = 'Complete sale'; });
  });
  render();
});
