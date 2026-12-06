import { amount, dailyLabel, esc } from './view.js';

export const colors = ['#7bb7ff','#b6a4f9','#73c4c4','#e8be71','#f1997f','#82c992','#dd9fd5','#aab9ce'];
export const section = (title, subtitle, body, controls = '') =>
  '<section class="section"><div class="between section-title"><div><h2>' + esc(title) +
  '</h2><p class="caption">' + esc(subtitle) + '</p></div>' + controls + '</div>' + body + '</section>';
export function frame(id, label, tall = false) {
  return '<div class="chart-frame"><canvas id="' + id + '" aria-label="' + esc(label) +
    '. Use arrow keys to inspect values." aria-describedby="' + id + '-tip" role="img" tabindex="0" class="' + (tall ? 'tall' : '') +
    '"></canvas><div id="' + id + '-tip" class="chart-hover" role="tooltip" hidden></div></div>';
}
export const options = (values, chosen) => values.map(([value, label]) =>
  '<option value="' + esc(value) + '"' + (value === chosen ? ' selected' : '') + '>' + esc(label) + '</option>').join('');

function roundTop(value) {
  if (!(value > 0)) return 1;
  const magnitude = 10 ** Math.floor(Math.log10(value));
  return Math.ceil(value / magnitude * 2) * magnitude / 2;
}

function xLabels(ctx, labels, x, bottom, available, margin) {
  const gap = 9;
  const right = margin + available;
  const last = labels.length - 1;
  const lastWidth = Math.min(available,ctx.measureText(labels[last]).width);
  const lastStart = last === 0 ? margin : right - lastWidth;
  const skip = Math.max(1, Math.ceil(labels.length / Math.max(2, Math.floor(available / 55))));
  let nextLeft = margin;
  ctx.textAlign = 'left';
  labels.forEach((label, idx) => {
    if (idx === last && last > 0) {
      ctx.fillText(label,lastStart,bottom + 14,lastWidth);
      return;
    }
    if (idx % skip !== 0) return;
    const width = Math.min(available,ctx.measureText(label).width);
    const start = Math.max(margin, Math.min(right - width, x(idx) - width/2));
    if (start < nextLeft || (last > 0 && start + width + gap > lastStart)) return;
    ctx.fillText(label,start,bottom + 14,width);
    nextLeft = start + width + gap;
  });
}

/**
 * Draw one chart on a canvas and make it interactive: hover and arrow keys inspect values,
 * clicking a legend entry in the same card hides or shows that series, Ctrl + wheel (plain
 * wheel in the Focus dialog) or + and - zoom the date axis, dragging pans it, and Reset restores it.
 */
export function plots(canvas, spec) {
  if (!canvas || !spec.labels.length) return () => {};
  const tooltip = canvas.nextElementSibling;
  const frameElement = canvas.parentElement;
  const total = spec.labels.length;
  const zoomable = spec.mode !== 'range' && total > 4;
  const hidden = new Set();
  let from = 0, to = total - 1;
  let active = -1;
  let coordinates = [];
  let rangeRows = [];
  let bounds;
  let shown = {labels:spec.labels, series:spec.series || [], offset:0};
  const dateLabel = (label) => /^\d{4}-\d{2}-\d{2}$/.test(label) ? dailyLabel(label) : label;
  const format = spec.format || amount;
  const detailFormat = spec.detailFormat || format;
  const zoomed = () => from > 0 || to < total - 1;

  const reset = document.createElement('button');
  reset.type = 'button';
  reset.className = 'chart-reset';
  reset.textContent = 'Reset';
  reset.hidden = true;
  reset.title = 'Show every series and the whole date range';
  reset.onclick = () => {
    from = 0;
    to = total - 1;
    hidden.clear();
    for (const item of legendItems) item.classList.remove('off'), item.setAttribute('aria-pressed','true');
    refresh();
  };
  frameElement?.append(reset);
  if (zoomable) canvas.title = 'Ctrl + scroll or + and − to zoom · drag to pan';

  // Legend entries in the same card, matched to series by their text.
  const names = new Set((spec.series || []).map((item) => item.label));
  const legendItems = spec.mode === 'range' ? [] : [...(canvas.closest('.card, dialog')?.querySelectorAll('.legend-item') || [])]
    .filter((item) => names.has(item.textContent.trim()));
  for (const item of legendItems) {
    const name = item.textContent.trim();
    item.dataset.series = name;
    item.tabIndex = 0;
    item.setAttribute('role','button');
    item.setAttribute('aria-pressed','true');
    item.title = 'Hide or show ' + name;
    const toggle = () => {
      if (hidden.has(name)) hidden.delete(name); else hidden.add(name);
      item.classList.toggle('off',hidden.has(name));
      item.setAttribute('aria-pressed',String(!hidden.has(name)));
      refresh();
    };
    item.onclick = toggle;
    item.onkeydown = (event) => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      event.preventDefault();
      toggle();
    };
  }

  function refresh() {
    active = -1;
    tooltip.hidden = true;
    reset.hidden = !(zoomed() || hidden.size);
    draw();
  }

  function zoom(factor, anchor) {
    if (!zoomable) return;
    const length = to - from + 1;
    const next = Math.max(3, Math.min(total, Math.round(length * factor)));
    if (next === length) return;
    const center = anchor ?? from + length / 2;
    const ratio = (center - from) / length;
    from = Math.round(center - next * ratio);
    from = Math.max(0, Math.min(total - next, from));
    to = from + next - 1;
    refresh();
  }

  function view() {
    const labels = spec.labels.slice(from, to + 1);
    const series = (spec.series || []).filter((item) => !hidden.has(item.label)).map((item) => ({
      ...item, values:item.values.slice(from, to + 1), inferred:item.inferred?.slice(from, to + 1),
      resets:item.resets ? new Set([...item.resets].map((index) => index - from).filter((index) => index >= 0 && index < labels.length)) : undefined
    }));
    return {labels, series, offset:from};
  }

  function draw() {
    const { width, height } = canvas.getBoundingClientRect();
    if (!width || !height) return;
    shown = spec.mode === 'range' ? {labels:spec.labels, series:[], offset:0} : view();
    const labels = shown.labels;
    const scale = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    const ctx = canvas.getContext('2d');
    const vars = getComputedStyle(document.documentElement);
    const ink = vars.getPropertyValue('--ink').trim();
    const muted = vars.getPropertyValue('--muted').trim();
    const line = vars.getPropertyValue('--border').trim();
    const plot = vars.getPropertyValue('--plot').trim();
    ctx.scale(scale, scale);
    ctx.fillStyle = plot;
    ctx.fillRect(0,0,width,height);
    ctx.font = '11px Segoe UI, system-ui, sans-serif';
    ctx.textBaseline = 'middle';
    const top = 15, bottom = height - 23;
    const ranging = spec.mode === 'range';
    const domain = bottom-top;
    const series = shown.series;
    const columns = spec.mode === 'stack' ? labels.map((_,index) =>
      series.reduce((sum,item) => sum + (item.values[index] || 0),0)) :
      series.flatMap((item) => item.values.filter((value) => value !== null));
    // A shared scale (spec.high) keeps cards comparable; zooming or hiding series rescales to what is shown.
    const fixed = spec.high && (spec.high === 100 || !(zoomed() || hidden.size));
    const limit = fixed ? spec.high : roundTop(ranging ? Math.max(...spec.rows.map((item) => item.max)) :
      Math.max(0, ...columns));
    const ticks = Array.from({length:5}, (_,index) => {
      const value = limit*index/4;
      return {value,label:format(value)};
    });
    const tickWidth = Math.max(...ticks.map(({label}) => ctx.measureText(label).width));
    const left = ranging ? Math.min(155,width*.39) : Math.min(width*.45,Math.ceil(tickWidth) + 13);
    const available = Math.max(1,width-left-11);
    bounds = {left,right:left+available,top,bottom,width,height};
    const type = spec.mode || 'bars';
    const step = available/labels.length;
    bounds.step = step;
    const lineMode = type === 'line' || type === 'step';
    const x = (index) => lineMode ? left + ((available - 6) * index / (labels.length-1 || 1)) + 3 :
      left + step*(index+.5);
    const y = (value) => bottom - value/limit*domain;
    coordinates = labels.map((_,index) => x(index));
    const gridline = (x1,y1,x2,y2) => {
      ctx.beginPath();
      ctx.moveTo(x1,y1);
      ctx.lineTo(x2,y2);
      ctx.stroke();
    };
    for (const {value,label} of ticks) {
      ctx.strokeStyle = line;
      ctx.fillStyle = muted;
      if (ranging) {
        const tick = left + value/limit*available;
        gridline(tick,top,tick,bottom);
      } else {
        gridline(left,y(value),left+available,y(value));
        ctx.textAlign = 'right';
        ctx.fillText(label,left-6,y(value),Math.max(1,left-9));
      }
    }
    if (ranging) {
      xLabels(ctx,ticks.map(({label}) => label),index => left + available*index/4,bottom,available,left);
      rangeRows = [];
      spec.rows.forEach((row,index) => {
        const center = top + (index+.5)*domain/spec.rows.length;
        rangeRows.push(center);
        const position = (value) => left + available*value/limit;
        ctx.textAlign = 'left';
        ctx.fillStyle = ink;
        ctx.fillText(row.label,4,center,left-8);
        if (active === index) {
          ctx.fillStyle = vars.getPropertyValue('--selected').trim();
          ctx.fillRect(left,center-7,available,14);
        }
        ctx.strokeStyle = row.color;
        ctx.lineWidth = 3;
        gridline(position(row.min),center,position(row.max),center);
        ctx.fillStyle = row.color;
        ctx.beginPath();
        ctx.arc(position(row.median),center,4,0,2*Math.PI);
        ctx.fill();
      });
      return;
    }
    if (!series.length) {
      ctx.fillStyle = muted;
      ctx.textAlign = 'center';
      ctx.fillText('Every series is hidden. Select a legend entry or Reset.',left + available/2,top + domain/2);
      return;
    }
    if (active >= 0) {
      ctx.save();
      ctx.strokeStyle = muted;
      ctx.setLineDash([3,3]);
      gridline(x(active),top,x(active),bottom);
      ctx.restore();
    }
    const barOffsets = Array(labels.length).fill(0);
    series.forEach((item, seriesIndex) => {
      ctx.fillStyle = item.color;
      ctx.strokeStyle = item.color;
      if (lineMode) {
        ctx.lineWidth = 1.7;
        ctx.beginPath();
        let prev = null;
        item.values.forEach((value,index) => {
          if (value === null) { prev = null; return; }
          const resetHere = item.resets?.has(index);
          if (prev === null || resetHere) ctx.moveTo(x(index),y(value));
          else {
            if (type === 'step') ctx.lineTo(x(index),y(item.values[prev]));
            ctx.lineTo(x(index),y(value));
          }
          prev = index;
        });
        ctx.stroke();
        item.values.forEach((value, index) => {
          if (value === null) return;
          ctx.beginPath();
          ctx.arc(x(index), y(value), 2.5, 0, 2*Math.PI);
          ctx.fill();
          if (item.resets?.has(index)) {
            ctx.save();
            ctx.setLineDash([3,3]);
            gridline(x(index),top,x(index),bottom);
            ctx.restore();
          }
        });
        return;
      }
      if (type === 'stack') {
        const bar = Math.min(42,step*.58);
        item.values.forEach((value,index) => {
          if (!value) return;
          const previous = barOffsets[index];
          barOffsets[index] += value;
          ctx.fillRect(x(index)-bar/2,y(barOffsets[index]),bar,y(previous)-y(barOffsets[index]));
        });
        return;
      }
      const bar = Math.min(36, Math.max(1,step*.81/(spec.sparse ? 1 : series.length)-1));
      item.values.forEach((value,index) => {
        if (value === null || value === 0) return;
        const x0 = spec.sparse ? x(index)-bar/2 : x(index) + (seriesIndex-series.length/2)*(bar+1);
        const inferred = item.inferred?.[index] || 0;
        ctx.fillRect(x0, y(value-inferred), bar, bottom-y(value-inferred));
        if (!inferred) return;
        const top = y(value), edge = y(value-inferred);
        ctx.save();
        ctx.globalAlpha = .42;
        ctx.fillRect(x0,top,bar,edge-top);
        ctx.globalAlpha = 1;
        ctx.beginPath();
        ctx.rect(x0,top,bar,edge-top);
        ctx.clip();
        ctx.lineWidth = 1;
        for (let offset = -(edge-top); offset < bar; offset += 4) {
          gridline(x0+offset,edge,x0+offset+edge-top,top);
        }
        ctx.restore();
      });
    });
    ctx.fillStyle = muted;
    xLabels(ctx, labels.map(dateLabel), x, bottom, available, left);
  }

  function inspect(index, point) {
    const count = spec.mode === 'range' ? spec.rows.length : shown.labels.length;
    const next = Math.max(0, Math.min(count - 1,index));
    const update = active !== next || tooltip.hidden;
    active = next;
    const caption = dateLabel(shown.labels[active]);
    if (update && spec.mode === 'range') {
      const row = spec.rows[active];
      tooltip.textContent = caption + '\nMedian ' + format(row.median) + ' · middle 50% ' +
        format(row.min) + '–' + format(row.max) + (row.n == null ? '' : '\n' + row.n + ' observed tasks');
    } else if (update) {
      tooltip.textContent = [caption,...shown.series.filter((item) => !spec.sparse || item.values[active] != null).map((item) => {
        const value = item.values[active];
        const inferred = item.inferred?.[active] || 0;
        const resetNote = item.resets?.has(active) ? ' · Reset recorded' : '';
        return item.label + ': ' + (value == null ? 'No reading' : detailFormat(value)) +
          (inferred ? ' (' + detailFormat(inferred) + ' estimated attribution)' : '') + resetNote;
      }),...(spec.tooltipDetails?.(active + shown.offset) || [])].join('\n');
    }
    tooltip.hidden = false;
    if (bounds) {
      const {width,height,top,right} = bounds;
      const x = point?.x ?? (spec.mode === 'range' ? right : coordinates[active]) ?? 0;
      const y = point?.y ?? (spec.mode === 'range' ? rangeRows[active] : top) ?? 0;
      const left = x + 13 + tooltip.offsetWidth < width ? x + 13 : x - tooltip.offsetWidth - 12;
      const above = y - tooltip.offsetHeight - 9;
      tooltip.style.left = Math.max(4, Math.min(left,width-tooltip.offsetWidth-4)) + 'px';
      tooltip.style.top = Math.max(4, Math.min(above >= 4 ? above : y + 12,height-tooltip.offsetHeight-4)) + 'px';
    }
    if (update) draw();
  }

  const hide = () => {
    if (active < 0 && tooltip.hidden) return;
    active = -1;
    tooltip.hidden = true;
    draw();
  };
  canvas.onkeydown = (event) => {
    if (zoomable && ['+','=','-','_'].includes(event.key)) {
      event.preventDefault();
      zoom(event.key === '+' || event.key === '=' ? .7 : 1 / .7, active >= 0 ? from + active : undefined);
      return;
    }
    if (!['ArrowRight','ArrowLeft','Home','End','Escape'].includes(event.key)) return;
    if (event.key === 'Escape') { hide(); return; }
    event.preventDefault();
    const last = (spec.mode === 'range' ? spec.rows.length : shown.labels.length) - 1;
    inspect(event.key === 'Home' ? 0 : event.key === 'End' ? last : active + (event.key === 'ArrowRight' ? 1 : -1));
  };
  // The page scrolls with the wheel; zooming needs Ctrl there, but not in the Focus dialog.
  canvas.onwheel = (event) => {
    if (!zoomable || !bounds || !(event.ctrlKey || canvas.closest('dialog'))) return;
    event.preventDefault();
    const anchor = from + Math.max(0, Math.min(to - from, (event.offsetX - bounds.left) / bounds.step));
    zoom(event.deltaY < 0 ? .8 : 1.25, anchor);
  };
  let drag = null;
  canvas.onpointerdown = (event) => {
    if (!zoomable || !zoomed() || event.button !== 0) return;
    drag = {x:event.clientX, from};
    canvas.setPointerCapture(event.pointerId);
    canvas.classList.add('panning');
  };
  canvas.onpointerup = canvas.onpointercancel = (event) => {
    if (!drag) return;
    drag = null;
    canvas.releasePointerCapture?.(event.pointerId);
    canvas.classList.remove('panning');
  };
  canvas.onpointermove = (event) => {
    if (drag && bounds) {
      const length = to - from + 1;
      const shift = Math.round((drag.x - event.clientX) / bounds.step);
      const next = Math.max(0, Math.min(total - length, drag.from + shift));
      if (next !== from) {
        from = next;
        to = from + length - 1;
        active = -1;
        tooltip.hidden = true;
        draw();
      }
      return;
    }
    const x = event.offsetX, y = event.offsetY;
    if (!bounds || x > bounds.right || (spec.mode !== 'range' && x < bounds.left) ||
        y < bounds.top || y > bounds.bottom) { hide(); return; }
    const axis = spec.mode === 'range' ? rangeRows : coordinates;
    const point = spec.mode === 'range' ? y : x;
    const idx = axis.reduce((best,value,index) =>
      Math.abs(value-point) < Math.abs(axis[best]-point) ? index : best, 0);
    if (axis.length) inspect(idx,{x,y});
  };
  canvas.onpointerleave = canvas.onblur = hide;
  const watcher = new ResizeObserver(draw);
  watcher.observe(canvas);
  draw();
  return () => {
    watcher.disconnect();
    reset.remove();
  };
}
