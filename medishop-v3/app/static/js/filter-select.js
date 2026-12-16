// Narrows a <select> as you type in the search box above it (works without JS too: the full list stays usable).
document.addEventListener('DOMContentLoaded', function () {
  var box = document.getElementById('mfr-filter'), sel = document.getElementById('manufacturer_id');
  if (!box || !sel) { return; }
  box.addEventListener('input', function () {
    var q = box.value.trim().toLowerCase();
    Array.prototype.forEach.call(sel.options, function (o) { o.hidden = q !== '' && o.value !== '' && o.text.toLowerCase().indexOf(q) === -1 && !o.selected; });
  });
});
