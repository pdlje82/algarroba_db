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

// MapLibre's Mercator camera uses world pixels for x/y and metres for z.
// queryTerrainElevation already includes vertical exaggeration. Apply it only
// to the additional height, keeping the arrow tip at the original ground point.
export function terrainTarget(transform, coordinate, ground, exaggeration = 1) {
  const { modelViewProjectionMatrix: m, worldSize, width, height } = transform;
  const x = coordinate.x * worldSize, y = coordinate.y * worldSize;
  const z = ground + 500 * exaggeration;
  const clip = i => m[i] * x + m[i+4] * y + m[i+8] * z + m[i+12];
  // At extreme zoom the label can pass behind the camera. Keep its projected
  // direction so the layout can shorten the pointer at the viewport edge.
  const depth = Math.max(1e-6, clip(3));
  return { x: (1 + clip(0) / depth) * width / 2, y: (1 - clip(1) / depth) * height / 2 };
}

const inset = 10;
const gap = 8;
const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
const intersects = (a, b) => a.x < b.x + b.w + gap && b.x < a.x + a.w + gap &&
  a.y < b.y + b.h + gap && b.y < a.y + a.h + gap;
const side = (a, b, p) => (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x);
const crosses = (a, b, c, d) => side(a, b, c) * side(a, b, d) < 0 && side(c, d, a) * side(c, d, b) < 0;

export function leaderStart({ x, y, w, h, leaderX }, point) {
  // Leave the corners clear of the card's rounded border.
  if (Math.max(y - point.y, point.y - y - h) > Math.max(x - point.x, point.x - x - w)) {
    return { x: clamp(leaderX ?? point.x, x + 14, x + w - 14), y: point.y < y ? y : y + h };
  }
  return { x: point.x < x ? x : x + w, y: clamp(point.y, y + 12, y + h - 12) };
}

function positions(max, aligned, previous, preferAligned) {
  const values = new Set(preferAligned ? [aligned, inset, max] : [inset, max, clamp(aligned, inset, max)]);
  if (previous >= inset && previous <= max) values.add(previous);
  for (let value = inset + 20; value < max; value += 20) values.add(value);
  return values;
}

// A manual offset is relative to the fire, in screen pixels. Only the displayed
// box is constrained. Reuse the original offset whenever space becomes available.
function manualBox({ point, offset, w, h }, right, bottom, obstacles) {
  const x = clamp(point.x + offset.dx - w / 2, inset, right);
  const y = clamp(point.y + offset.dy - h / 2, inset, bottom);
  const desired = { x, y, w, h };
  if (!obstacles.some(rect => intersects(desired, rect))) return desired;

  // The closest free location lies on an obstacle boundary or the pane edge.
  const xs = new Set([x, inset, right]), ys = new Set([y, inset, bottom]);
  for (const rect of obstacles) {
    xs.add(rect.x - w - gap).add(rect.x + rect.w + gap);
    ys.add(rect.y - h - gap).add(rect.y + rect.h + gap);
  }
  let best = null, distance = Infinity;
  for (const left of xs) for (const top of ys) {
    if (left < inset || left > right || top < inset || top > bottom) continue;
    const d = (left - x) ** 2 + (top - y) ** 2;
    if (d >= distance) continue;
    const box = { x: left, y: top, w, h };
    if (obstacles.some(rect => intersects(box, rect))) continue;
    best = box;
    distance = d;
  }
  return best;
}

export function placeCallouts(width, height, items, obstacles, coverage) {
  const anchors = items.map(({ point: { x, y } }) => ({ x: x - 5, y: y - 5, w: 10, h: 10 }));
  const leaders = [];
  const blocked = [...obstacles];
  const span = Math.hypot(width, height);
  // Reserve the user's placements before laying out automatic cards. Keep
  // result indices in the original order, independent of placement priority.
  const priority = ({ offset }) => offset ? offset.priority ?? 0 : -1;
  const order = items.map((_, i) => i).sort((a, b) => priority(items[b]) - priority(items[a]));
  const result = Array(items.length).fill(null);
  for (const index of order) {
    const { point, w, h, previous, target, offset } = items[index];
    const right = width - w - inset, bottom = height - h - inset;
    if (right < inset || bottom < inset) continue;
    if (offset) {
      const box = manualBox(items[index], right, bottom, [...blocked, ...anchors]);
      if (box) {
        result[index] = box;
        blocked.push(box);
        leaders.push({ start: leaderStart(box, point), end: point });
      }
      continue;
    }
    // Fan the pointers out from close sites instead of running one through another.
    const nearby = items.map(item => item.point).filter(p =>
      p !== point && Math.hypot(p.x - point.x, p.y - point.y) < 30);
    let idealX = Math.round(point.x - w / 2), idealY = Math.round(point.y - h / 2), leaderX;
    if (target) {
      // The base of the card follows the projected vertical above the fire.
      // Shorten that line at the top and keep a readable arrow in plan views.
      const rise = point.y - target.y;
      const fraction = rise >= 24 ? clamp((point.y - h - inset) / rise, 0, 1) : 0;
      leaderX = point.x + fraction * (target.x - point.x);
      idealX = clamp(leaderX - w / 2, inset, right);
      idealY = clamp(Math.min(target.y, point.y - 24) - h, inset, bottom);
    }
    const xs = positions(right, idealX, previous?.x, target);
    const ys = positions(bottom, idealY, previous?.y, target);
    let best = null, cost = Infinity;
    candidates: for (const y of ys) for (const x of xs) {
      const box = { x, y, w, h };
      let score;
      if (target) {
        box.leaderX = leaderX;
        score = Math.hypot(x - idealX, y - idealY);
        if (y + h > point.y) score += h;
      } else {
        // Prefer a free margin. When the whole pane is imagery, hug the closest edge.
        const edge = Math.min(x - inset, y - inset, right - x, bottom - y);
        const covered = coverage(box);
        score = (covered ? 1 + 3 * covered : 0) * span + edge * 4;
        if (x === previous?.x && y === previous?.y) score -= 65;
      }
      if (score >= cost || blocked.some(other => intersects(box, other)) ||
          anchors.some(other => intersects(box, other))) continue;
      const start = leaderStart(box, point);
      const length = Math.hypot(point.x - start.x, point.y - start.y);
      if (!target) score += length + Math.max(0, 25 - length) * 4;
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
        if (target && cost === 0) break candidates;
      }
    }
    if (best) {
      blocked.push(best);
      leaders.push({ start: leaderStart(best, point), end: point });
    }
    result[index] = best;
  }
  return result;
}

// With both endpoints outside, a segment through a card crosses one of its diagonals.
function intersectsPath(a, b, rect) {
  const { x, y, w, h } = rect;
  return crosses(a, b, rect, { x: x+w, y: y+h }) ||
    crosses(a, b, { x: x+w, y }, { x, y: y+h });
}
