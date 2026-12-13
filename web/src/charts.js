import {
  CategoryScale, Chart, Filler, LinearScale, LineController, LineElement, PointElement, Tooltip,
} from 'chart.js';

Chart.register(CategoryScale, Filler, LinearScale, LineController, LineElement, PointElement, Tooltip);

const money = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const shortDate = new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short', timeZone: 'Asia/Kolkata' });
const fullDate = new Intl.DateTimeFormat('en-IN', {
  day: 'numeric', month: 'short', year: 'numeric', timeZone: 'Asia/Kolkata',
});
const closeColor = '#166787';
const estimateColor = '#8a4f0e';
const rangeColor = '#ecc77f';

export function formatMoney(value) {
  return money.format(value);
}

export function formatDay(value, includeYear = true) {
  const date = new Date(`${value}T00:00:00Z`);
  return (includeYear ? fullDate : shortDate).format(date);
}

export function drawChart(canvas, widget) {
  const forecast = widget.type === 'forecast';
  const closes = new Map(widget.closes.map((point) => [point.date, point.close]));
  const bands = new Map((widget.bands ?? []).map((point) => [point.date, point]));
  const labels = [...new Set([...closes.keys(), ...bands.keys(), ...(widget.missing_dates ?? [])])].sort();
  const closeLabel = widget.series_labels?.closes || 'Verified closes';
  const datasets = [{
    label: closeLabel,
    data: labels.map((day) => closes.get(day) ?? null),
    borderColor: closeColor,
    backgroundColor: closeColor,
    borderWidth: 2,
    pointRadius: forecast ? 0 : 2.7,
    pointHitRadius: 7,
  }];

  if (forecast) {
    datasets.push(
      {
        label: 'Lower bound',
        data: labels.map((day) => bands.get(day)?.lower ?? null),
        borderColor: rangeColor,
        borderWidth: 1,
        pointRadius: 0,
      },
      {
        label: 'Upper bound',
        data: labels.map((day) => bands.get(day)?.upper ?? null),
        borderColor: rangeColor,
        backgroundColor: '#ecc77f60',
        borderWidth: 1,
        pointRadius: 0,
        fill: '-1',
      },
      {
        label: widget.series_labels?.middle || 'Middle estimate',
        data: labels.map((day) => bands.get(day)?.middle ?? null),
        borderColor: estimateColor,
        backgroundColor: estimateColor,
        borderWidth: 2,
        borderDash: [5, 4],
        pointRadius: 4,
        pointHitRadius: 7,
      },
    );
  }

  const plugins = [];
  if (bands.size === 1) {
    const [band] = bands.values();
    plugins.push(singleDateInterval(band, labels.indexOf(band.date)));
  }

  return new Chart(canvas, {
    type: 'line',
    data: { labels, datasets },
    plugins,
    options: {
      animation: false,
      responsive: true,
      maintainAspectRatio: false,
      spanGaps: false,
      interaction: { mode: 'index', intersect: false },
      scales: {
        x: {
          offset: true,
          border: { display: false },
          grid: { display: false },
          ticks: {
            color: '#4e6070', maxTicksLimit: forecast ? 5 : 6, maxRotation: 0,
            callback(index) { return formatDay(labels[index], false); },
          },
        },
        y: {
          border: { display: false },
          grid: { color: '#e4eaed' },
          ticks: { color: '#4e6070', maxTicksLimit: 5, callback: (value) => `₹${value}` },
        },
      },
      plugins: {
        tooltip: {
          callbacks: {
            title: (items) => formatDay(items[0].label),
            label: (item) => `${item.dataset.label} ${formatMoney(item.parsed.y)}`,
          },
        },
      },
    },
  });
}

function singleDateInterval(band, index) {
  return {
    id: 'singleDateInterval',
    beforeDatasetsDraw({ ctx, scales }) {
      const x = scales.x.getPixelForValue(index);
      const top = scales.y.getPixelForValue(band.upper);
      const bottom = scales.y.getPixelForValue(band.lower);
      const cap = 5;
      ctx.save();
      ctx.lineWidth = 2;
      ctx.strokeStyle = estimateColor;
      ctx.beginPath();
      ctx.moveTo(x, top);
      ctx.lineTo(x, bottom);
      ctx.moveTo(x - cap, top);
      ctx.lineTo(x + cap, top);
      ctx.moveTo(x - cap, bottom);
      ctx.lineTo(x + cap, bottom);
      ctx.stroke();
      ctx.restore();
    },
  };
}
