// Dashboard charts. Data arrives as a JSON block (not executable, so CSP-safe); Chart.js is served locally.
document.addEventListener('DOMContentLoaded', function () {
  var node = document.getElementById('dash-data');
  if (!node || typeof Chart === 'undefined') { return; }
  var d = JSON.parse(node.textContent);
  var cur = d.currency || '';
  var palette = ['#0D9488', '#3B82F6', '#8B5CF6', '#F59E0B', '#EF4444', '#10B981', '#EC4899', '#64748B'];
  var money = function (v) { return cur + Number(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }); };
  Chart.defaults.font.family = 'Inter, system-ui, sans-serif';
  Chart.defaults.color = '#64748B';

  function empty(id, msg) {
    var c = document.getElementById(id); var p = document.createElement('p');
    p.className = 'empty'; p.textContent = msg; c.parentNode.replaceChild(p, c);
  }

  if (d.category.length) {
    new Chart(document.getElementById('chart-category'), {
      type: 'doughnut',
      data: { labels: d.category.map(function (x) { return x.label; }),
              datasets: [{ data: d.category.map(function (x) { return x.value; }), backgroundColor: palette, borderWidth: 2, borderColor: '#fff' }] },
      options: { maintainAspectRatio: false, cutout: '58%',
        plugins: { legend: { position: 'right' }, tooltip: { callbacks: { label: function (c) { return ' ' + c.label + ': ' + money(c.parsed); } } } } }
    });
  } else { empty('chart-category', 'No sales in the last 90 days.'); }

  if (d.top.length) {
    new Chart(document.getElementById('chart-top'), {
      type: 'bar',
      data: { labels: d.top.map(function (x) { return x.label; }),
              datasets: [{ label: 'Units sold', data: d.top.map(function (x) { return x.value; }), backgroundColor: '#0D9488', borderRadius: 6 }] },
      options: { maintainAspectRatio: false, plugins: { legend: { display: false } },
        scales: { x: { grid: { display: false } }, y: { beginAtZero: true, ticks: { precision: 0 }, grid: { color: '#E2E8F0', borderDash: [4, 4] } } } }
    });
  } else { empty('chart-top', 'No sales in the last 90 days.'); }

  new Chart(document.getElementById('chart-trend'), {
    type: 'line',
    data: { labels: d.trend.map(function (x) { return x.label; }),
            datasets: [{ label: 'Sales', data: d.trend.map(function (x) { return x.value; }), borderColor: '#0D9488', backgroundColor: 'rgba(13,148,136,.12)',
                         fill: true, tension: 0.4, pointRadius: 3, pointBackgroundColor: '#fff', pointBorderColor: '#0D9488', pointBorderWidth: 2 }] },
    options: { maintainAspectRatio: false, plugins: { legend: { display: false }, tooltip: { callbacks: { label: function (c) { return ' ' + money(c.parsed.y); } } } },
      scales: { x: { grid: { color: '#E2E8F0', borderDash: [4, 4] } }, y: { beginAtZero: true, grid: { color: '#E2E8F0', borderDash: [4, 4] } } } }
  });
});
