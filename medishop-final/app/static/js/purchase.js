// Add / remove medicine lines in the purchase form.
document.addEventListener('DOMContentLoaded', function () {
  var body = document.getElementById('lines-body');
  if (!body) { return; }
  document.getElementById('add-line').addEventListener('click', function () {
    var clone = body.querySelector('tr.line').cloneNode(true);
    clone.querySelectorAll('input').forEach(function (i) { i.value = ''; });
    clone.querySelectorAll('select').forEach(function (s) { s.selectedIndex = 0; });
    body.appendChild(clone);
  });
  body.addEventListener('click', function (e) {
    if (e.target.classList.contains('remove-line') && body.querySelectorAll('tr.line').length > 1) {
      e.target.closest('tr').remove();
    }
  });
});
