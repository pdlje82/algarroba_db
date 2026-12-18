"""Terrain-only screening at the native half-metre spacing. No site or probe inputs."""
from collections import deque
from heapq import heapify, heappop, heappush
import json
from pathlib import Path

import numpy as np
from scipy import ndimage as ndi

# The drawing preview and the terrain worker must use the same grid.
GRID = json.loads((Path(__file__).parent / "src/lidar-grid.json").read_bytes())
STEP = GRID["step"]
# Clockwise from east in row/column coordinates. 8 = outlet, 255 = missing.
OFFSETS = ((0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0), (-1, 1))
MIN_AREA = 50
TERMS = ("step", "span", "banks", "bench", "series")
WEIGHTS = (35, 25, 15, 15, 10)


def _spill(z, edge, check):
    """Priority flood. Flat ties drain to an earlier visited, connected cell."""
    w = z.shape[1]
    heights = z.ravel().copy()
    visited = bytearray((~np.isfinite(heights) | edge.ravel()).tobytes())
    levels = memoryview(heights)
    queue = [(levels[i], i) for i in np.flatnonzero(edge).tolist()]
    heapify(queue)
    parent = bytearray([8]) * heights.size
    pit = deque()
    # Pad the domain with a missing ring before calling to avoid row wrap.
    steps = [(r*w+c, (j+4) % 8) for j, (r, c) in enumerate(OFFSETS)]
    n = 0
    while queue or pit:
        level, i = pit.popleft() if pit else heappop(queue)
        for delta, direction in steps:
            j = i + delta
            if visited[j]:
                continue
            visited[j] = 1
            parent[j] = direction
            if levels[j] <= level:
                levels[j] = level
                pit.append((level, j))
            else:
                heappush(queue, (levels[j], j))
        n += 1
        if n % 100000 == 0:
            check()
    return heights.reshape(z.shape), np.frombuffer(parent, np.uint8).reshape(z.shape)


def route(elevation, check=lambda: None):
    z = np.pad(np.asarray(elevation, np.float32), 1, constant_values=np.nan)
    valid = np.isfinite(z)
    edge = valid & ~ndi.binary_erosion(valid, np.ones((3, 3)))
    filled, flow = _spill(z, edge, check)
    steepest = np.zeros_like(z)
    for k, (dr, dc) in enumerate(OFFSETS):
        slope = (filled - np.roll(filled, (-dr, -dc), axis=(0, 1))) / np.hypot(dr, dc)
        better = slope > steepest
        flow[better] = k
        steepest[better] = slope[better]
    flow[~valid] = 255
    inner = np.s_[1:-1, 1:-1]
    return filled[inner].copy(), flow[inner].copy(), edge[inner].copy()


def accumulate(flow, edge):
    """Topological D8 sum. A truncated headwater taints every receiver below it."""
    f = flow.ravel()
    delta = np.array([dr*flow.shape[1]+dc for dr, dc in OFFSETS]+[0], np.int32)
    dest = np.arange(f.size, dtype=np.int32) + delta[np.minimum(f, 8)]
    donors = np.bincount(dest[f < 8], minlength=f.size).astype(np.int8)
    counts = (f != 255).astype(np.int32)
    cut = edge.ravel().copy()
    trunk = np.arange(f.size, dtype=np.int32)
    best = np.zeros_like(counts)
    heads = np.flatnonzero((donors == 0) & (f < 8))
    # Process each edge once. Multiple donors can meet in the same round.
    while heads.size:
        targets = dest[heads]
        np.add.at(counts, targets, counts[heads])
        np.logical_or.at(cut, targets, cut[heads])
        np.maximum.at(best, targets, counts[heads])
        take = counts[heads] == best[targets]
        trunk[targets[take]] = heads[take]
        np.subtract.at(donors, targets, 1)
        heads = np.unique(targets[(donors[targets] == 0) & (f[targets] < 8)])
    if donors.any():
        raise ValueError("Flow routing contains a cycle.")
    area = counts.astype(np.float32).reshape(flow.shape) * STEP**2
    return area, cut.reshape(flow.shape), dest, trunk


def terrain(z):
    """Derive morphology from the unfilled DEM only."""
    from scipy.ndimage import gaussian_filter as smooth
    ok = np.isfinite(z)
    data = np.where(ok, z, 0)
    def blur(sigma):
        return smooth(data, sigma) / np.maximum(smooth(ok.astype(np.float32), sigma), 1.e-6)
    y, x = np.gradient(z, STEP)
    normal = np.sqrt(1 + x*x + y*y)
    yield "slope", np.degrees(np.arctan(np.hypot(x, y)))
    # Four north-weighted lights. Row index increases towards the south.
    light = np.zeros_like(z)
    for azimuth in (225, 270, 315, 360):
        a = np.radians(azimuth)
        light += np.maximum(0, (1 - np.sin(a)*x + np.cos(a)*y) / (np.sqrt(2)*normal))
    yield "shade", light * 25
    yield "relief", z - blur(10)
    curvature = ndi.laplace(blur(2)) / STEP**2
    curvature[~ndi.binary_erosion(ok, iterations=4)] = np.nan
    yield "curvature", curvature


def _faces(z, indices, dest, trunk, area, cut):
    """Contrast the channel drop across 1.5 m with both adjacent 2 m reaches."""
    w = z.shape[1]
    up = down = indices
    for _ in range(6):
        up, down = trunk[up], dest[down]
    r, c = np.divmod(indices, w)
    dy, dx = down//w-up//w, down%w-up%w
    axis = np.arctan2(dy, dx)
    def sample(along, across=0):
        return ndi.map_coordinates(z, [r+(along*si+across*co)/STEP, c+(along*co-across*si)/STEP],
                                   order=1, cval=np.nan)
    best = np.zeros(len(indices))
    records = {}
    for angle in (0, -20, 20, -40, 40):
        si, co = np.sin(axis+np.radians(angle)), np.cos(axis+np.radians(angle))
        crest, toe = sample(-.75), sample(.75)
        drop = crest - toe
        before = (sample(-2.75)-crest)/2
        after = (toe-sample(2.75))/2
        excess = drop - 1.5*np.maximum(0, (before+after)*.5)
        # A step should cut across a bed, rather than reflect one steep pixel.
        sides = []
        banks = []
        for sign in (-1, 1):
            widths = np.zeros(len(indices))
            connected = np.ones(len(indices), bool)
            for d in (.5, 1., 1.5, 2., 2.5, 3.):
                side_drop = sample(-.75, sign*d) - sample(.75, sign*d)
                connected &= side_drop >= np.maximum(.25, .42*drop)
                widths += connected*.5
            sides.append(widths)
            banks.append(np.maximum(sample(1, sign*3), sample(1, sign*5)) - sample(1))
        width = sides[0] + sides[1] + STEP
        bank = np.minimum(*banks)
        evidence = np.array([np.clip(excess/1., 0, 1), np.clip(width/4, 0, 1),
                             np.clip(bank/1.5, 0, 1), np.clip(1-abs(before)/.4, 0, 1)])
        score = np.dot(WEIGHTS[:4], evidence)
        keep = ((drop >= .45) & (excess >= .22) & (width >= 1.5) & (bank > .1) &
                (score > best) & (up != down))
        best[keep] = score[keep]
        for j in np.flatnonzero(keep):
            i = int(indices[j])
            records[i] = dict(i=i, drop=round(float(drop[j]), 2), excess=round(float(excess[j]), 2),
                              span=float(width[j]), banks=round(float(bank[j]), 2),
                              grade=round(float(before[j])*100, 1), area=float(area.flat[i]),
                              cut=bool(cut.flat[i]), bearing=round(float(np.degrees(axis[j])+angle+90)%360, 1),
                              left=float(sides[0][j]), right=float(sides[1][j]),
                              terms=np.round(evidence[:, j], 3).tolist(), raw=float(score[j]))
    return list(records.values())


def screen(z, inside, area, cut, dest, trunk, check=lambda: None):
    """Generate a high-recall shortlist. No seeds, target counts or trained classifier."""
    cells = np.flatnonzero(inside & (area >= MIN_AREA))
    raw = []
    for pos in range(0, len(cells), 25000):
        raw.extend(_faces(z, cells[pos:pos+25000], dest, trunk, area, cut))
        check()
    # Suppress duplicate samples of a single face within 2.5 m.
    w = z.shape[1]
    taken = np.zeros_like(inside)
    hits = {}
    for item in sorted(raw, key=lambda a: (-a["raw"], a["i"])):
        i = item["i"]
        r, c = divmod(i, w)
        if taken[r, c]:
            continue
        hits[i] = item
        rr, cc = np.ogrid[max(r-5,0):r+6, max(c-5,0):c+6]
        patch = taken[max(r-5,0):r+6, max(c-5,0):c+6]
        patch |= ((rr-r)**2 + (cc-c)**2 <= 25)[:patch.shape[0], :patch.shape[1]]
    linked = set()
    for i in hits:
        j = i
        for _ in range(80):
            if dest[j] == j:
                break
            j = int(dest[j])
            if j in hits:
                linked.update((i, j))
                break
    for i, item in hits.items():
        item.pop("raw")
        item["terms"].append(int(i in linked))
        item["score"] = round(sum(v*w for v, w in zip(item["terms"], WEIGHTS)), 1)
    return sorted(hits.values(), key=lambda a: (-a["score"], a["i"]))
