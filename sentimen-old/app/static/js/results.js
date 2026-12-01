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

  // Confusion matrix heatmap gaya seaborn/scikit-learn (seperti di Google Colab):
// sel persegi berwarna biru-ungu, angka di dalam sel, bar diagonal paling terang.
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
  var grandTotal = points.reduce(function (s, p) { return s + p.v; }, 0);

  // colormap mirip plt.cm.Blues terbalik intensitasnya: makin banyak makin pekat
  function blues(t) {
    // t=0 -> nyaris putih, t=1 -> biru gelap (skala colormap Blues)
    var r = Math.round(247 - 214 * t);
    var g = Math.round(251 - 150 * t);
    var b = Math.round(255 - 60 * t);
    return 'rgb(' + r + ',' + g + ',' + b + ')';
  }

  new Chart(cmCanvas, {
    type: 'scatter',
    data: {
      datasets: [{
        label: 'Confusion',
        data: points,
        pointRadius: function (ctx) {
          // sel persegi penuh seperti heatmap
          return ctx.chart.chartArea ? Math.min(ctx.chart.chartArea.width, ctx.chart.chartArea.height) / (labels.length + 0.4) : 20;
        },
        pointStyle: 'rect',
        backgroundColor: function (ctx) {
          return blues(points[ctx.dataIndex].v / maxCount);
        },
        borderColor: '#FFFFFF',
        borderWidth: 2
      }]
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      layout: { padding: 6 },
      plugins: {
        legend: { display: false },
        tooltip: {
          backgroundColor: 'rgba(23,27,32,.92)',
          callbacks: {
            title: function (items) {
              var p = points[items[0].dataIndex];
              return 'Aktual ' + p.y + ' → Prediksi ' + p.x;
            },
            label: function (context) {
              var p = points[context.dataIndex];
              var rowTotal = rows[labels.indexOf(p.y)].reduce(function (s, n) { return s + n; }, 0);
              var percent = rowTotal ? (p.v / rowTotal * 100).toFixed(1) : '0.0';
              return [p.v + ' komentar', percent + '% dari aktual ' + p.y];
            }
          }
        }
      },
      scales: {
        x: {
          type: 'category',
          labels: labels,
          grid: { display: false },
          ticks: { color: '#1F2937', font: { size: 12 } },
          title: { display: true, text: 'Label Prediksi', color: '#374151', font: { size: 13, weight: 'bold' } }
        },
        y: {
          type: 'category',
          labels: labels.slice().reverse(),
          grid: { display: false },
          ticks: { color: '#1F2937', font: { size: 12 } },
          title: { display: true, text: 'Label Aktual', color: '#374151', font: { size: 13, weight: 'bold' } }
        }
      },
      animation: { duration: 300 }
    },
    plugins: [{
      id: 'cellNumbers',
      afterDatasetsDraw: function (chart) {
        var ctx = chart.ctx;
        var meta = chart.getDatasetMeta(0);
        ctx.save();
        ctx.textAlign = 'center';
        ctx.textBaseline = 'middle';
        meta.data.forEach(function (bar, index) {
          var p = points[index];
          var t = p.v / maxCount;
          // teks putih di sel pekat, gelap di sel terang — gaya seaborn annot
          ctx.fillStyle = t > 0.55 ? '#FFFFFF' : '#1F2937';
          ctx.font = 'bold 13px Inter, sans-serif';
          ctx.fillText(String(p.v), bar.x, bar.y);
        });
        ctx.restore();
      }
    }]
  });
})();
