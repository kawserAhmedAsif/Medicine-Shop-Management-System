// Confirmation dialogs for destructive forms + print button (CSP forbids inline handlers).
document.addEventListener('submit', function (e) {
  var msg = e.target.getAttribute && e.target.getAttribute('data-confirm');
  if (msg && !window.confirm(msg)) { e.preventDefault(); }
});
document.addEventListener('click', function (e) {
  if (e.target && e.target.id === 'print-btn') { window.print(); }
});
