// Screen pixels, independent of the map's rendering resolution. Scan the projected
// study rings with even/odd filling, including holes and off-screen edges. A summed
// area table makes each candidate rectangle a constant-time lookup.
export function studyCoverage(width, height, rings) {
  const step = 5;
  const cols = Math.ceil(width / step), rows = Math.ceil(height / step);
  const cuts = Array.from({ length: rows }, () => []);
  const cell = value => Math.ceil(value / step - 0.5);
  for (const ring of rings) {
    for (let i = 1; i < ring.length; i++) {
      let a = ring[i - 1], b = ring[i];
      if (a.y > b.y) [a, b] = [b, a];
      const end = Math.min(rows, cell(b.y));
      for (let y = Math.max(0, cell(a.y)); y < end; y++) {
        const t = ((y + 0.5) * step - a.y) / (b.y - a.y);
        cuts[y].push(cell(a.x + t * (b.x - a.x)));
      }
    }
  }
  const stride = cols + 1;
  const sum = new Uint32Array(stride * (rows + 1));
  cuts.forEach((xs, y) => {
    xs.sort((a, b) => a - b);
    let next = 0, filled = 0;
    for (let x = 0; x < cols; x++) {
      while (xs[next] <= x) next++;
      filled += next % 2;
      const i = y * stride + x + 1;
      sum[i + stride] = sum[i] + filled;
    }
  });
  return ({ x, y, w, h }) => {
    const l = cell(x), r = cell(x + w), t = cell(y), b = cell(y + h);
    const area = (r - l) * (b - t);
    return area ? (sum[b*stride+r] - sum[b*stride+l] - sum[t*stride+r] + sum[t*stride+l]) / area : 0;
  };
}

const inset = 10;
const gap = 8;
const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
const intersects = (a, b) => a.x < b.x + b.w + gap && b.x < a.x + a.w + gap &&
  a.y < b.y + b.h + gap && b.y < a.y + a.h + gap;
const side = (a, b, p) => (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x);
const crosses = (a, b, c, d) => side(a, b, c) * side(a, b, d) < 0 && side(c, d, a) * side(c, d, b) < 0;

export function leaderStart({ x, y, w, h }, point) {
  // Leave the corners clear of the card's rounded border.
  if (Math.max(y - point.y, point.y - y - h) > Math.max(x - point.x, point.x - x - w)) {
    return { x: clamp(point.x, x + 14, x + w - 14), y: point.y < y ? y : y + h };
  }
  return { x: point.x < x ? x : x + w, y: clamp(point.y, y + 12, y + h - 12) };
}

function positions(max, aligned, previous) {
  const values = new Set([inset, max, clamp(Math.round(aligned), inset, max)]);
  if (previous >= inset && previous <= max) values.add(previous);
  for (let value = inset + 20; value < max; value += 20) values.add(value);
  return values;
}

export function placeCallouts(width, height, items, obstacles, coverage) {
  const anchors = items.map(({ point: { x, y } }) => ({ x: x - 5, y: y - 5, w: 10, h: 10 }));
  const leaders = [];
  const blocked = [...obstacles];
  const span = Math.hypot(width, height);
  return items.map(({ point, w, h, previous }) => {
    // Fan the pointers out from close sites instead of running one through another.
    const nearby = items.map(item => item.point).filter(p =>
      p !== point && Math.hypot(p.x - point.x, p.y - point.y) < 30);
    const right = width - w - inset, bottom = height - h - inset;
    if (right < inset || bottom < inset) return null;
    const xs = positions(right, point.x - w / 2, previous?.x);
    const ys = positions(bottom, point.y - h / 2, previous?.y);
    let best = null, cost = Infinity;
    for (const y of ys) for (const x of xs) {
      const edge = Math.min(x - inset, y - inset, right - x, bottom - y);
      const box = { x, y, w, h };
      const covered = coverage(box);
      // Prefer a free margin. When the whole pane is imagery, hug the closest edge.
      let score = (covered ? 1 + 3 * covered : 0) * span + edge * 4;
      if (x === previous?.x && y === previous?.y) score -= 65;
      if (score >= cost || blocked.some(other => intersects(box, other)) ||
          anchors.some(other => intersects(box, other))) continue;
      const start = leaderStart(box, point);
      const length = Math.hypot(point.x - start.x, point.y - start.y);
      score += length + Math.max(0, 25 - length) * 4;
      if (score >= cost) continue;
      for (const p of nearby) {
        const along = ((start.x - point.x) * (p.x - point.x) + (start.y - point.y) * (p.y - point.y)) / length;
        score += Math.max(0, along / Math.max(1, Math.hypot(p.x - point.x, p.y - point.y))) * 240;
      }
      for (const line of leaders) {
        if (crosses(start, point, line.start, line.end)) score += 220;
        if (intersectsPath(line.start, line.end, box)) score += 2 * span;
      }
      for (const other of blocked) {
        if (intersectsPath(start, point, other)) score += 2 * span;
      }
      if (score < cost) {
        cost = score;
        best = box;
      }
    }
    if (best) {
      blocked.push(best);
      leaders.push({ start: leaderStart(best, point), end: point });
    }
    return best;
  });
}

// With both endpoints outside, a segment through a card crosses one of its diagonals.
function intersectsPath(a, b, rect) {
  const { x, y, w, h } = rect;
  return crosses(a, b, rect, { x: x+w, y: y+h }) ||
    crosses(a, b, { x: x+w, y }, { x, y: y+h });
}
