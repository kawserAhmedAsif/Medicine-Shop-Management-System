// POS. Every number shown comes from the SERVER (/api/discount/preview). The browser never sends an amount or an
// allowance; it only sends: items, customer id, a requested discount percentage, payment mode and an approval id.
document.addEventListener('DOMContentLoaded', function () {
  var cart = [], pay = 'cash', customer = null, approvalId = null, needsApproval = false, timers = {};
  var $ = function (id) { return document.getElementById(id); };
  var csrf = document.querySelector('meta[name="csrf-token"]').content;
  $('taxrate').textContent = parseFloat($('pos').getAttribute('data-tax')) || 0;
  var LABELS = { customer: 'General customer', family: 'Employee family', promo: 'Promotion', manual: 'Manual', approved_exception: 'Approved exception', none: 'None' };

  function fmt(c) { return (c / 100).toFixed(2); }
  function pct(bp) { return (bp / 100).toFixed(2).replace(/\.?0+$/, '') + '%'; }
  function el(tag, text, cls) { var n = document.createElement(tag); if (text !== undefined) { n.textContent = text; } if (cls) { n.className = cls; } return n; }
  function showError(msg) { var b = $('sale-msg'); b.textContent = msg; b.classList.toggle('hidden', !msg); }
  function api(url, body) {
    return fetch(url, { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf }, body: JSON.stringify(body) })
      .then(function (r) { return r.json(); });
  }
  function payload() {
    return { items: cart.map(function (c) { return { medicine_id: c.id, quantity: c.qty }; }), customer_id: customer ? customer.id : null,
             discount_pct: $('discount-pct').value.trim(), approval_id: approvalId, payment_method: pay, rx_confirmed: $('rx').checked };
  }

  function renderCart() {
    var tbody = $('cart'); tbody.textContent = '';
    cart.forEach(function (it, idx) {
      var tr = el('tr'), qty = el('div', undefined, 'qty');
      var minus = el('button', '\u2212'); minus.type = 'button'; minus.setAttribute('aria-label', 'Decrease quantity');
      var inp = el('input'); inp.type = 'number'; inp.min = '1'; inp.value = it.qty; inp.setAttribute('aria-label', 'Quantity');
      var plus = el('button', '+'); plus.type = 'button'; plus.setAttribute('aria-label', 'Increase quantity');
      minus.addEventListener('click', function () { it.qty = Math.max(1, it.qty - 1); cartChanged(); });
      plus.addEventListener('click', function () { it.qty += 1; cartChanged(); });
      inp.addEventListener('change', function () { it.qty = Math.max(1, parseInt(inp.value, 10) || 1); cartChanged(); });
      [minus, inp, plus].forEach(function (n) { qty.appendChild(n); });
      var rm = el('button', 'Remove', 'btn small danger'); rm.type = 'button';
      rm.addEventListener('click', function () { cart.splice(idx, 1); cartChanged(); });
      var cells = [el('td', String(idx + 1)), el('td', it.name + ' ' + it.strength + (it.rx ? ' (Rx)' : '')), el('td', it.batch || '-', 'nowrap'), el('td', it.expiry || '-', 'nowrap'),
                   el('td'), el('td', fmt(it.price), 'num'), el('td', fmt(it.qty * it.price), 'num'), el('td')];
      cells[4].appendChild(qty); cells[7].appendChild(rm);
      cells.forEach(function (c) { tr.appendChild(c); });
      tbody.appendChild(tr);
    });
    $('empty-cart').classList.toggle('hidden', cart.length > 0);
    $('rx-row').classList.toggle('hidden', !cart.some(function (c) { return c.rx; }));
  }

  function renderPanel(res) {
    var c = customer;
    $('d-cat').textContent = c ? (c.category === 'family' ? 'Employee family' : 'General customer') : 'Walk-in';
    $('d-mem').textContent = c && c.membership_id ? c.membership_id : (c ? c.code : '-');
    $('d-emp').textContent = c && c.employee ? c.employee + ' \u00b7 ' + c.relationship : '-';
    $('d-app').textContent = res ? pct(res.applied_bp) : '0%';
    $('d-max').textContent = res && res.authority_bp !== undefined ? pct(res.authority_bp) : '-';
    $('d-rem').textContent = res && res.remaining_bp !== undefined ? pct(res.remaining_bp) : '-';
  }

  var previewSeq = 0;
  function preview() {
    renderCart();
    if (!cart.length) { ['subtotal', 'tax', 'total'].forEach(function (k) { $(k).textContent = '0.00'; }); $('discount-amt').textContent = '-0.00'; renderPanel(null); $('approval-box').classList.add('hidden'); return; }
    var seq = ++previewSeq;
    api('/api/discount/preview', payload()).then(function (r) {
      if (seq !== previewSeq) { return; }
      if (!r.ok) { showError(r.error); return; }
      if (r.error) {  // discount rejected (e.g. above authority): show the undiscounted figures and offer approval
        needsApproval = !!r.needs_approval; showError(r.error); $('subtotal').textContent = fmt(r.subtotal); $('discount-amt').textContent = '-0.00';
        $('tax').textContent = '-'; $('total').textContent = fmt(r.subtotal); $('disc-label').textContent = 'Discount (pending approval)';
        renderPanel({ applied_bp: r.requested_bp, authority_bp: r.authority_bp, remaining_bp: 0 }); $('d-app').textContent = pct(r.requested_bp) + ' requested';
        $('approval-box').classList.toggle('hidden', !needsApproval); return;
      }
      showError(''); needsApproval = false;
      $('approval-box').classList.toggle('hidden', !($('discount-pct').value.trim() && r.requested_bp > r.authority_bp));
      $('subtotal').textContent = fmt(r.subtotal); $('discount-amt').textContent = '-' + fmt(r.total); $('tax').textContent = fmt(r.tax); $('total').textContent = fmt(r.total_payable);
      $('disc-label').textContent = 'Discount (' + pct(r.applied_bp) + ' \u00b7 ' + (LABELS[r.category] || r.category) + ')';
      renderPanel(r);
    }).catch(function () { showError('Could not reach the server.'); });
  }
  function cartChanged() { approvalId = null; $('approval-status').textContent = ''; preview(); }
  function debounce(key, fn, ms) { clearTimeout(timers[key]); timers[key] = setTimeout(fn, ms); }

  // ---- medicine search (supports USB barcode scanners: they type the code and press Enter)
  function search(thenAddIfSingle) {
    var q = $('search').value.trim(), box = $('results'); box.textContent = '';
    if (!q) { return; }
    fetch('/api/medicines/search?q=' + encodeURIComponent(q), { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (data) {
      if (!data.ok || !data.results.length) { box.textContent = 'No medicines found.'; return; }
      var usable = data.results.filter(function (m) { return m.stock > 0; });
      if (thenAddIfSingle && usable.length === 1) { addMedicine(usable[0]); $('search').value = ''; box.textContent = ''; return; }
      data.results.forEach(function (m) {
        var b = el('button', undefined, 'result'); b.type = 'button'; b.disabled = m.stock <= 0;
        var left = el('span'); left.appendChild(el('strong', m.name + ' ' + m.strength + ' ' + m.brand + (m.rx_required ? '  (Rx)' : '')));
        left.appendChild(el('small', m.stock > 0 ? 'Batch ' + m.batch_no + ' \u00b7 exp ' + m.expiry_date + ' \u00b7 stock ' + m.stock : 'Out of stock / expired', 'muted'));
        b.appendChild(left); b.appendChild(el('strong', m.stock > 0 ? fmt(m.price_cents) : '-'));
        b.addEventListener('click', function () { addMedicine(m); });
        box.appendChild(b);
      });
    }).catch(function () { box.textContent = 'Search failed. Please try again.'; });
  }
  function addMedicine(m) {
    var ex = cart.find(function (c) { return c.id === m.id; });
    if (ex) { ex.qty += 1; } else { cart.push({ id: m.id, name: m.name, strength: m.strength, price: m.price_cents, batch: m.batch_no, expiry: m.expiry_date, qty: 1, rx: m.rx_required }); }
    cartChanged();
  }
  $('search').addEventListener('input', function () { debounce('s', function () { search(false); }, 250); });
  $('search').addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); clearTimeout(timers.s); search(true); } });

  // ---- customer lookup
  $('customer-search').addEventListener('input', function () {
    debounce('c', function () {
      var q = $('customer-search').value.trim(), box = $('customer-results'); box.textContent = '';
      if (q.length < 2) { return; }
      fetch('/api/customers/search?q=' + encodeURIComponent(q), { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (d) {
        if (!d.ok || !d.results.length) { box.textContent = 'No customer found. Register the customer first.'; return; }
        d.results.forEach(function (c) {
          var b = el('button', undefined, 'result'); b.type = 'button';
          var l = el('span'); l.appendChild(el('strong', c.name + ' \u00b7 ' + c.code));
          l.appendChild(el('small', (c.category === 'family' ? 'Employee family' : 'General') + (c.membership_id ? ' \u00b7 ' + c.membership_id : '') + ' \u00b7 ' + c.mobile, 'muted'));
          b.appendChild(l); b.appendChild(el('strong', c.entitlement_pct ? c.entitlement_pct + '%' : '-'));
          b.addEventListener('click', function () { selectCustomer(c); });
          box.appendChild(b);
        });
      });
    }, 250);
  });
  function selectCustomer(c) {
    customer = c; $('customer-results').textContent = ''; $('customer-search').value = ''; $('customer-chip').classList.remove('hidden');
    $('customer-text').textContent = c.name + ' (' + c.code + ')' + (c.membership_id ? ' \u00b7 ' + c.membership_id : '') + (c.entitlement_pct ? ' \u00b7 ' + c.entitlement_pct + '% discount' : '');
    cartChanged();
  }
  $('customer-clear').addEventListener('click', function () { customer = null; $('customer-chip').classList.add('hidden'); cartChanged(); });

  // ---- discount + approval
  $('discount-pct').addEventListener('input', function () { approvalId = null; $('approval-status').textContent = ''; debounce('d', preview, 350); });
  var pollTimer = null;
  $('request-approval').addEventListener('click', function () {
    var body = payload(); body.reason = 'POS discount request';
    api('/api/discount/request', body).then(function (r) {
      if (!r.ok) { showError(r.error); return; }
      approvalId = null; $('approval-status').textContent = 'Request #' + r.approval_id + ' sent. Waiting for approval...';
      clearInterval(pollTimer);
      pollTimer = setInterval(function () {
        fetch('/api/discount/approval/' + r.approval_id, { credentials: 'same-origin' }).then(function (x) { return x.json(); }).then(function (s) {
          if (s.status === 'approved') { clearInterval(pollTimer); approvalId = s.approval_id; $('approval-status').textContent = 'Approved (' + s.pct + '%). You can complete the sale now.'; preview(); }
          else if (s.status === 'rejected') { clearInterval(pollTimer); $('approval-status').textContent = 'Rejected' + (s.note ? ': ' + s.note : '.'); }
        });
      }, 4000);
    });
  });

  document.querySelectorAll('.paymode').forEach(function (btn) {
    btn.addEventListener('click', function () {
      pay = btn.getAttribute('data-pay');
      document.querySelectorAll('.paymode').forEach(function (o) { o.setAttribute('aria-pressed', String(o === btn)); });
    });
  });
  $('clear').addEventListener('click', function () { cart = []; customer = null; approvalId = null; $('discount-pct').value = ''; $('customer-chip').classList.add('hidden'); showError(''); preview(); });
  $('checkout').addEventListener('click', function () {
    if (!cart.length) { showError('Add at least one medicine.'); return; }
    var btn = $('checkout'); btn.disabled = true; btn.textContent = 'Saving...';
    api('/api/sales', payload()).then(function (data) {
      if (data.ok) { window.location = data.invoice_url; return; }
      showError(data.error || 'Sale failed.'); btn.disabled = false; btn.textContent = 'Complete sale';
    }).catch(function () { showError('Network error. Nothing was saved.'); btn.disabled = false; btn.textContent = 'Complete sale'; });
  });
  preview();
});
