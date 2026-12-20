// Render the server's accessible chart tables as interactive SVGs.
(function () {
  let overview = document.getElementById('overview');

  function svgEl(tag, attrs) {
    var el = document.createElementNS('http://www.w3.org/2000/svg', tag);
    Object.keys(attrs).forEach(function (k) { el.setAttribute(k, attrs[k]); });
    return el;
  }
  function pts2path(pts) {
    return pts.map(function (p, i) {
      return (i === 0 ? 'M' : 'L') + p[0].toFixed(1) + ',' + p[1].toFixed(1);
    }).join(' ');
  }
  function niceMax(v) {
    const unit = 10 ** Math.floor(Math.log10(Math.max(v / 4, 1)));
    return 4 * unit * Math.ceil(v / (4 * unit));
  }
  function tip(host) {
    var t = host.querySelector('.chart-tip');
    if (!t) {
      t = document.createElement('div');
      t.className = 'chart-tip';
      host.appendChild(t);
    }
    return t;
  }
  function moveTip(host, t, px, py) {
    var w = host.clientWidth;
    t.style.display = 'block';
    t.style.left = Math.min(px + 12, w - t.offsetWidth - 4) + 'px';
    t.style.top = Math.max(py - t.offsetHeight - 10, 2) + 'px';
  }
  function tipRow(t, color, label, value) {
    var row = document.createElement('div');
    row.className = 'tip-row';
    var dot = document.createElement('span');
    dot.className = 'tip-dot';
    dot.style.background = color;
    var txt = document.createElement('span');
    txt.textContent = label + ' ' + value;
    row.appendChild(dot); row.appendChild(txt);
    t.appendChild(row);
  }


  function drawGrid(svg, pad, width, height, innerW, innerH, maxV) {
    var yTicks = 4, yi, gy;
    for (yi = 0; yi <= yTicks; yi++) {
      var v = Math.round((maxV / yTicks) * yi);
      gy = pad.t + innerH - (v / maxV) * innerH;
      svg.appendChild(svgEl('line', {
        x1: pad.l, x2: width - pad.r, y1: gy, y2: gy,
        stroke: yi === 0 ? 'var(--grid-line-strong)' : 'var(--grid-line)',
        'stroke-width': 1
      }));
      var lbl = svgEl('text', {
        x: pad.l - 8, y: gy + 4, 'font-size': '11',
        fill: 'var(--text-subtle)', 'text-anchor': 'end',
        'font-family': 'var(--font-sans)'
      });
      lbl.textContent = v;
      svg.appendChild(lbl);
    }
  }

  /* ── Area / line chart with crosshair + measurement guides ─ */
  function drawAreaLine(containerId, data, series, height) {
    var wrap = document.getElementById(containerId);
    if (!wrap || !data.length) return;
    wrap.innerHTML = '';
    var pad = { l: 36, r: 24, t: 10, b: 29 };
    var width = Math.max(wrap.clientWidth || 600, 120);
    height = Math.max(wrap.clientHeight || height || 180, 120);
    var innerW = Math.max(50, width - pad.l - pad.r);
    var innerH = Math.max(40, height - pad.t - pad.b);

    var allVals = [];
    series.forEach(function (s) { data.forEach(function (d) { allVals.push(d[s.key] || 0); }); });
    var maxV = niceMax(Math.max.apply(null, allVals.concat([1])));

    var stepX = innerW / (data.length - 1 || 1);
    var toX = function (i) { return pad.l + i * stepX; };
    var toY = function (v) { return pad.t + innerH - (v / maxV) * innerH; };

    var svg = svgEl('svg', { width: width, height: height, viewBox: '0 0 ' + width + ' ' + height });
    drawGrid(svg, pad, width, height, innerW, innerH, maxV);

    const gradient = svgEl('linearGradient', {id:'call-fill', x1:0, x2:0, y1:0, y2:1});
    gradient.append(svgEl('stop',{offset:0, 'stop-color':'var(--chart-ok)', 'stop-opacity':0.28}),
      svgEl('stop',{offset:1, 'stop-color':'var(--chart-ok)', 'stop-opacity':0.02}));
    svg.append(gradient);
    var every = Math.max(1, Math.ceil(data.length / Math.max(2, Math.floor(innerW / 66))));
    data.forEach(function (d, i) {
      if (i % every !== 0) return;
      var lbl = svgEl('text', {
        x: toX(i), y: height - 4, 'font-size': '11',
        fill: 'var(--text-muted)', 'text-anchor': 'middle',
        'font-family': 'var(--font-sans)'
      });
      lbl.textContent = d.label || '';
      svg.appendChild(lbl);
    });

    series.forEach(function (s) {
      var pts = data.map(function (d, i) { return [toX(i), toY(d[s.key] || 0)]; });
      var lineD = pts2path(pts);
      if (s.fill) {
        var areaD = lineD +
          ' L' + toX(data.length - 1).toFixed(1) + ',' + toY(0).toFixed(1) +
          ' L' + toX(0).toFixed(1) + ',' + toY(0).toFixed(1) + ' Z';
        svg.appendChild(svgEl('path', { d: areaD, fill: s.fill }));
      }
      var line = svgEl('path', {
        d: lineD, fill: 'none', stroke: s.stroke,
        'stroke-width': s.key === 'ok' ? 2.7 : 1.8, 'stroke-linecap': 'round', 'stroke-linejoin': 'round'
      });
      svg.appendChild(line);
      if (s.key === 'err') line.setAttribute('stroke-dasharray', '5 4');
    });

    /* Hover layer: crosshair + dotted guides + tooltip */
    var hover = svgEl('g', { 'pointer-events': 'none', visibility: 'hidden' });
    var vline = svgEl('line', {
      y1: pad.t, y2: pad.t + innerH,
      stroke: 'var(--text-subtle)', 'stroke-width': 1, 'stroke-dasharray': '3 3'
    });
    hover.appendChild(vline);
    var guides = series.map(function (s) {
      var g = svgEl('line', {
        x1: pad.l, stroke: s.stroke, 'stroke-width': 1, 'stroke-dasharray': '2 3', opacity: 0.7
      });
      hover.appendChild(g);
      return g;
    });
    var dots = series.map(function (s) {
      var c = svgEl('circle', { r: 3.5, fill: s.stroke, stroke: 'var(--bg-elevated)', 'stroke-width': 2 });
      hover.appendChild(c);
      return c;
    });
    svg.appendChild(hover);

    var overlay = svgEl('rect', {
      x: pad.l, y: pad.t, width: innerW, height: innerH, fill: 'transparent'
    });
    svg.appendChild(overlay);
    var t = tip(wrap);

    function onMove(evt) {
      var rect = svg.getBoundingClientRect();
      var mx = evt.clientX - rect.left;
      var i = Math.round((mx - pad.l) / (stepX || 1));
      i = Math.max(0, Math.min(data.length - 1, i));
      var d = data[i];
      var x = toX(i);
      vline.setAttribute('x1', x); vline.setAttribute('x2', x);
      series.forEach(function (s, si) {
        var y = toY(d[s.key] || 0);
        dots[si].setAttribute('cx', x); dots[si].setAttribute('cy', y);
        guides[si].setAttribute('x2', x);
        guides[si].setAttribute('y1', y); guides[si].setAttribute('y2', y);
      });
      hover.setAttribute('visibility', 'visible');
      t.innerHTML = '';
      var lab = document.createElement('span');
      lab.className = 'tip-label';
      lab.textContent = d.detail || d.label || '';
      t.appendChild(lab);
      series.forEach(function (s) { tipRow(t, s.stroke, s.key === 'ok' ? 'Successful' : 'Other results', d[s.key] || 0); });
      moveTip(wrap, t, x, toY(Math.max.apply(null, series.map(function (s) { return d[s.key] || 0; }))));
    }
    function onLeave() {
      hover.setAttribute('visibility', 'hidden');
      t.style.display = 'none';
    }
    overlay.addEventListener('mousemove', onMove);
    overlay.addEventListener('mouseleave', onLeave);

    wrap.appendChild(svg);
  }

  /* ── Stacked bars: 2px surface gaps, rounded data-end, hover ─ */
  function drawStackedBars(containerId, data, keys, colors, height) {
    var wrap = document.getElementById(containerId);
    if (!wrap || !data.length) return;
    wrap.innerHTML = '';
    var pad = { l: 34, r: 10, t: 8, b: 22 };
    var width = Math.max(wrap.clientWidth || 400, 120);
    height = Math.max(wrap.clientHeight || height || 120, 100);
    var innerW = Math.max(50, width - pad.l - pad.r);
    var innerH = Math.max(40, height - pad.t - pad.b);

    var totals = data.map(function (d) {
      return keys.reduce(function (s, k) { return s + (d[k] || 0); }, 0);
    });
    var maxV = niceMax(Math.max.apply(null, totals.concat([1])));

    var bandW = innerW / data.length;
    var barW = Math.min(30, bandW * 0.5);

    var svg = svgEl('svg', { width: width, height: height });
    drawGrid(svg, pad, width, height, innerW, innerH, maxV);

    var t = tip(wrap);

    data.forEach(function (d, i) {
      var cx = pad.l + bandW * i + bandW / 2;
      var cy = pad.t + innerH;
      var segs = [];
      keys.forEach(function (k, ki) {
        var val = d[k] || 0;
        if (!val) return;
        var hPx = (val / maxV) * innerH;
        cy -= hPx;
        segs.push({ k: k, ki: ki, y: cy, h: hPx });
      });
      segs.forEach(function (s, si) {
        var isTop = si === segs.length - 1;
        var gap = si > 0 ? 1 : 0;   /* 2px visual gap = 1px shaved off both segs */
        var rect = svgEl('rect', {
          x: cx - barW / 2,
          y: s.y + gap,
          width: barW,
          height: Math.max(1, s.h - gap - (isTop ? 0 : 1)),
          fill: colors[s.ki],
          rx: isTop ? '4' : '0'
        });
        svg.appendChild(rect);
      });
      /* per-band hover target */
      var hit = svgEl('rect', {
        x: pad.l + bandW * i, y: pad.t, width: bandW, height: innerH, fill: 'transparent'
      });
      hit.addEventListener('mousemove', function (evt) {
        t.innerHTML = '';
        var lab = document.createElement('span');
        lab.className = 'tip-label';
        lab.textContent = d.detail || d.label || '';
        t.appendChild(lab);
        for (var ki = keys.length - 1; ki >= 0; ki--) {
          tipRow(t, colors[ki], keys[ki], d[keys[ki]] || 0);
        }
        moveTip(wrap, t, cx, pad.t + 10);
      });
      hit.addEventListener('mouseleave', function () { t.style.display = 'none'; });
      svg.appendChild(hit);

      var lbl = svgEl('text', {
        x: cx, y: height - 4, 'font-size': '11',
        fill: 'var(--text-muted)', 'text-anchor': 'middle',
        'font-family': 'var(--font-sans)'
      });
      lbl.textContent = d.label || '';
      svg.appendChild(lbl);
    });

    wrap.appendChild(svg);
  }

  function render() {
    drawAreaLine('chart-hourly', JSON.parse(overview.dataset.hourly), [
      {key:'ok', stroke:'var(--chart-ok)', fill:'url(#call-fill)'},
      {key:'err', stroke:'var(--chart-err)'}
    ]);
    drawStackedBars('chart-daily', JSON.parse(overview.dataset.daily),
      ['start','get','search'], ['var(--chart-cat-start)','var(--chart-cat-get)','var(--chart-cat-search)']);
  }

  const resize = new ResizeObserver(render);
  resize.observe(overview);
  const note = document.getElementById('refresh-note');
  let busy = false;
  async function poll() {
    if (busy || document.hidden) return;
    busy = true;
    try {
      const res = await fetch(location.href, {cache: 'no-store', signal: AbortSignal.timeout(10000)});
      if (!res.ok || res.redirected) throw new Error();
      const doc = new DOMParser().parseFromString(await res.text(), 'text/html');
      const next = doc.getElementById('overview');
      if (!next) throw new Error();
      // Do not interrupt keyboard navigation or a data-table inspection.
      if (overview.contains(document.activeElement) || overview.querySelector('details[open]')) return;
      resize.disconnect();
      overview.replaceWith(next);
      overview = next;
      resize.observe(overview);
      note.textContent = 'Updates every 30 seconds';
    } catch {
      note.textContent = 'Showing earlier data. Refresh failed. Retrying in 30 seconds.';
    } finally {
      busy = false;
    }
  }
  setInterval(poll, 30000);
  document.addEventListener('visibilitychange', poll);
})();
