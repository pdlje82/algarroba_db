// Bounds are fractions of the original domain, measured from the left or bottom.
// Using fractions keeps a zoomed chart stable when the analysis drawer resizes.
export const fullAxis = Object.freeze({ start: 0, span: 1 });
const limit = (n, low, high) => Math.min(high, Math.max(low, n));

function axis(start, span) {
  return span >= 1 ? fullAxis : { start: limit(start, 0, 1 - span), span };
}

export function zoomAxis(initial, anchor, doublings, minSpan) {
  const span = limit(initial.span * 2 ** -doublings, Math.min(1, minSpan), 1);
  // The value under the initial pointer stays at that position as the scale changes.
  return axis(initial.start + limit(anchor, 0, 1) * (initial.span - span), span);
}

export function panAxis(initial, fraction) {
  return axis(initial.start - fraction * initial.span, initial.span);
}

export function revealValue(initial, fraction) {
  const margin = initial.span * .06;
  const start = limit(initial.start, fraction - initial.span + margin, fraction - margin);
  return start === initial.start ? initial : axis(start, initial.span);
}

export function plotZone(x, y, {left, right, top, bottom}) {
  // Keep the entire data rectangle clickable, including the first few
  // months of dense rainfall records and bars just above the baseline.
  if (x <= left && y <= bottom + 3) return "y";
  if (y >= bottom && x > left) return "x";
  return x > left && x <= right && y >= top ? "plot" : null;
}

// Label months once the visible range becomes too narrow for year-only ticks.
// Align to calendar boundaries so most labels slide smoothly during a pan.
const shortMonth = new Intl.DateTimeFormat("en-GB", {month:"short", timeZone:"UTC"});
export function timeTicks(rows, monthly, x, step, left, right) {
  const useMonths = monthly && step * 6 >= 52;
  const minSpacing = useMonths ? 52 : 38;
  const units = monthly && !useMonths ? 12 : 1;
  const spacing = Math.ceil(minSpacing / (step * units));
  const options = useMonths ? [1,2,3,6] : [1,2,5,10,20,25,50];
  const stride = options.find(s => s >= spacing) ?? spacing;
  const ticks = [];
  for (let i=0; i<rows.length; i++) {
    const pos = x(i);
    if (pos < left || pos > right) continue;
    const date = rows[i].date;
    const year = +date.slice(0,4);
    const month = +date.slice(5,7) - 1;
    if (useMonths ? month % stride : year % stride || (monthly && month)) continue;
    const label = useMonths ? shortMonth.format(Date.UTC(year, month)) + " ’" + date.slice(2,4) : String(year);
    ticks.push({pos,label});
  }
  if (!ticks.length && rows.length) {
    const i = limit(Math.round(((left+right)/2 - x(0))/step), 0, rows.length-1);
    ticks.push({pos:x(i), label:rows[i].date.slice(0,monthly ? 7 : 4)});
  }
  return ticks;
}
