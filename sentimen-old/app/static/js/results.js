(function () {
  'use strict';

  var wrap = document.querySelector('[data-prediction-values]');
  var canvas = document.getElementById('prediction-chart');
  if (!wrap || !canvas || typeof Chart === 'undefined') return;

  var values = wrap.dataset.predictionValues.split(',').map(Number);
  new Chart(canvas, {
    type: 'bar',
    data: {
      labels: ['Positif', 'Netral', 'Negatif'],
      datasets: [{
        data: values,
        backgroundColor: ['#10B981', '#F59E0B', '#EF4444'],
        borderRadius: 6,
        maxBarThickness: 64
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            label: function (context) {
              var total = context.dataset.data.reduce(function (sum, value) { return sum + value; }, 0);
              var percent = total ? Math.round(context.raw / total * 100) : 0;
              return context.label + ': ' + context.raw + ' (' + percent + '%)';
            }
          }
        }
      },
      scales: {
        y: {
          beginAtZero: true,
          ticks: { precision: 0 },
          grid: { color: 'rgba(23,27,32,.08)' }
        },
        x: { grid: { display: false } }
      }
    }
  });

  // Confusion matrix heat chart: y = aktual, x = prediksi, sel makin gelap makin banyak.
  var cmWrap = document.querySelector('[data-confusion-values]');
  var cmCanvas = document.getElementById('confusion-chart');
  if (!cmWrap || !cmCanvas || typeof Chart === 'undefined') return;

  var labels = ['Positif', 'Netral', 'Negatif'];
  var rows = cmWrap.dataset.confusionValues.split(';').map(function (row) {
    return row.split(',').map(Number);
  });
  if (!rows.length || rows[0].length !== labels.length) return;

  var points = [];
  rows.forEach(function (row, i) {
    row.forEach(function (count, j) {
      points.push({ x: labels[j], y: labels[i], v: count });
    });
  });
  var maxCount = Math.max.apply(null, points.map(function (p) { return p.v; })) || 1;

  new Chart(cmCanvas, {
    type: 'scatter',
    data: {
      datasets: [{
        label: 'Confusion',
        data: points,
        pointRadius: function (ctx) {
          return ctx.chart.chartArea ? Math.min(ctx.chart.chartArea.width, ctx.chart.chartArea.height) / (labels.length + 1.6) : 12;
        },
        pointStyle: 'rect',
        backgroundColor: function (ctx) {
          var v = points[ctx.dataIndex].v;
          var t = v / maxCount;
          // biru muda -> biru tua sesuai jumlah komentar
          return 'rgba(' + Math.round(255 - 200 * t) + ',' + Math.round(237 - 190 * t) + ',' + Math.round(254 - 160 * t) + ',' + (0.25 + 0.75 * t) + ')';
        },
        borderColor: 'rgba(23,27,32,.25)',
        borderWidth: 1
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: {
        legend: { display: false },
        tooltip: {
          callbacks: {
            title: function (items) {
              var p = points[items[0].dataIndex];
              return 'Aktual ' + p.y + ' / Prediksi ' + p.x;
            },
            label: function (context) {
              var p = points[context.dataIndex];
              var rowTotal = rows[labels.indexOf(p.y)].reduce(function (s, n) { return s + n; }, 0);
              var percent = rowTotal ? Math.round(p.v / rowTotal * 100) : 0;
              return p.v + ' komentar (' + percent + '% dari aktual ' + p.y + ')';
            }
          }
        }
      },
      scales: {
        x: {
          type: 'category',
          labels: labels,
          grid: { display: false }
        },
        y: {
          type: 'category',
          labels: labels.slice().reverse(),
          reversed: false,
          grid: { display: false }
        }
      }
    }
  });
})();
