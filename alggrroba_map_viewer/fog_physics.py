"""Terrain-conditioned fog potential. All rules are exploratory, not probabilities."""
import numpy as np
from fog_model import _from, _project

BITS = {"all": 7, "radiation": 1, "advection": 2, "orographic": 4}
# Bit layout in the historical cache: three hits, three usable tests, four
# wind sector bits, profile extrapolation, inversion, lift and windward flow.
EXTRAPOLATED, INVERSION, LIFT, WINDWARD = 1024, 2048, 4096, 8192
AIR_VALID, WIND_VALID = 16384, 32768
# Only ancillary display fields are quantised. Screens operate on full precision.
PACK = {"humidity": (0, .5), "cloud": (0, .5), "speed": (0, .2), "spread": (0, .2),
        "adjustment": (-25, .2), "liquid": (0, .01), "direction": (0, 360/254)}


def weights(weather, cells):
    """Continuous modified Shepard weights on the local tangent plane.

    Fade the fourth neighbour towards zero as it approaches the fifth.
    At a source point the weights reduce exactly to that observation.
    """
    a = np.column_stack((weather["lon"]*.8, weather["lat"]))
    b = np.column_stack((cells["lon"]*.8, cells["lat"]))
    if not len(a) or not np.isfinite(a).all():
        raise ValueError("Invalid atmospheric coordinates.")
    refs, ratios = [], []
    for start in range(0, len(b), 512):
        p = b[start:start+512]
        d = np.hypot(p[:, 0, None]-a[:, 0], p[:, 1, None]-a[:, 1])
        idx = np.argsort(d, axis=1)[:, :5]
        dist = np.take_along_axis(d, idx, axis=1)
        if len(a) > 4:
            # At exact multiple ties fall back to the equally near neighbours.
            edge = np.maximum(dist[:, 4:], 1.e-10)
            dist, idx = dist[:, :4], idx[:, :4]
            weight = np.maximum(0, 1/np.maximum(dist, 1.e-10) - 1/edge)**2
            weight[weight.sum(axis=1) == 0] = 1
        else:
            weight = 1 / np.maximum(dist, 1.e-10)**2
        w = weight / weight.sum(axis=1, keepdims=True)
        same = dist < 1.e-8
        w[same.any(axis=1)] = same[same.any(axis=1)]
        refs.append(idx)
        ratios.append(w.astype("f"))
    return np.vstack(refs), np.vstack(ratios)


def _blend(field, refs, ratios):
    """Renormalise over finite contributors. Never invent a missing field."""
    out = np.zeros((len(refs),) + field.shape[1:], "f")
    total = np.zeros_like(out)
    for indices, w in zip(refs.T, ratios.T):
        part = field[indices]
        weight = w.reshape((-1,) + (1,) * (part.ndim-1))
        ok = np.isfinite(part)
        out += np.where(ok, part, 0) * weight
        total += ok * weight
    return np.divide(out, total, out=np.full_like(out, np.nan), where=total > 0)


def _vertical(weather, refs, ratios, z, t, d):
    """Interpolate to 2 m above actual terrain along the blended profile.

    At either end cap extrapolation to +/- 1 km. Below model ground use
    a bounded near-surface gradient. Flag extrapolation separately from
    an inversion (warming with height on the selected segment).
    """
    surface = _blend(weather["height"], refs, ratios)[:, None]+2
    target = z[:, None]+2
    dz = target-surface
    prev = np.broadcast_to(surface, t.shape)
    pt, pd = t, d
    dt = np.zeros_like(t)
    dd = np.zeros_like(t)
    gt, gd = np.full_like(t, -.0065), np.full_like(t, -.002)
    liquid = np.full_like(t, np.nan)
    nearest = np.full_like(t, np.inf)
    inversion = np.zeros_like(t, bool)
    for k in range(weather["level_z"].shape[-1] if "level_z" in weather else 0):
        raw = [weather[key][..., k] for key in ("level_z", "level_t", "level_d")]
        # Shared contributors prevent a level's height and temperature
        # coming from different sides of a mountain.
        ok = np.isfinite(raw[0]) & np.isfinite(raw[1]) & np.isfinite(raw[2])
        h, temp, dew = [_blend(np.where(ok, v, np.nan), refs, ratios) for v in raw]
        valid = (h > prev+1) & np.isfinite(h)
        gap = np.where(valid, h-prev, 1)
        stay = valid & (target > prev)
        gt = np.where(valid & ((prev == surface) | stay), np.clip((temp-pt)/gap, -.0098, .01), gt)
        gd = np.where(valid & ((prev == surface) | stay), np.clip((dew-pd)/gap, -.01, .01), gd)
        ratio = np.where(stay, np.minimum(1, (target-prev)/gap), 0)
        dt += np.where(stay, (temp-pt)*ratio, 0)
        dd += np.where(stay, (dew-pd)*ratio, 0)
        inversion |= valid & (temp > pt) & (((target >= prev) & (target <= h)) |
                                             ((target < surface) & (prev == surface)))
        if "liquid" in weather:
            amount = _blend(weather["liquid"][..., k], refs, ratios)
            dist = np.abs(h-target)
            use = valid & np.isfinite(amount) & (dist < nearest) & (dist <= 100)
            liquid[use] = amount[use]
            nearest[use] = dist[use]
        prev, pt, pd = (np.where(valid, new, old) for new, old in ((h, prev), (temp, pt), (dew, pd)))
    extra = np.clip(np.minimum(0, dz) + np.maximum(0, target-prev), -1000, 1000)
    dt += extra*gt
    dd += extra*gd
    return t+dt, np.minimum(t+dt, d+dd), dt, extra != 0, inversion, liquid


def classify(weather, cells, refs, ratios):
    """Weather includes one preceding hour for the moving-air test."""
    def get(name):
        return _blend(weather[name], refs, ratios)

    t, d, adjustment, extra, inversion, liquid = _vertical(
        weather, refs, ratios, cells["height"], get("t"), get("d"))
    prev, t, d = t[:, :-1], t[:, 1:], d[:, 1:]
    u, v, low, cloud, solar = (get(k)[:, 1:] for k in ("u", "v", "low", "cloud", "solar"))
    speed, diff = np.hypot(u, v), t-d
    base = np.isfinite(diff) & np.isfinite(speed)
    valid = [base & np.isfinite(solar) & np.isfinite(cloud),
             base & np.isfinite(prev) & np.isfinite(low), base & np.isfinite(low)]
    lift = _project(cells, np.arange(len(refs)), u, v)
    hit = [(solar <= 10) & (cloud <= 50) & (speed <= 3) & (diff <= 1+1.5*cells["cold"][:, None]),
           (speed >= 2) & (speed <= 10) & (low >= 30) & (t < prev) &
           (diff <= 1+cells["exposure"][:, None]),
           (low >= 20) & (lift >= .2) & (diff <= 1.5+np.clip(cells["height"][:, None]/1000, 0, 1.5))]
    direction = np.where(speed >= .5, _from(u, v), np.nan)
    flags = np.where(np.isfinite(direction), ((direction+22.5)//45) % 8, 8).astype("u2") << 6
    for bit, use, positive in zip((1, 2, 4), valid, hit):
        flags[use] |= bit << 3
        flags[use & positive] |= bit
    valid_air = np.isfinite(t) & np.isfinite(adjustment[:, 1:])
    flags[valid_air] |= AIR_VALID
    flags[np.isfinite(speed)] |= WIND_VALID
    flags[extra[:, 1:] & valid_air] |= EXTRAPOLATED
    flags[inversion[:, 1:] & valid_air] |= INVERSION
    flags[lift >= .2] |= LIFT
    flags[(lift > 0) & (speed >= .5)] |= WINDWARD
    rh = 100 * np.minimum(1, np.exp(17.625 * (d / (243.04+d) - t / (243.04+t))))
    return dict(flags=flags, humidity=rh, spread=diff, speed=speed, direction=direction, cloud=low,
                adjustment=adjustment[:, 1:], liquid=liquid[:, 1:])


def select(flags, kind):
    mask = BITS[kind]
    # A positive mechanism suffices for the union. A definite negative
    # requires evidence for every selected mechanism.
    codes = flags & mask
    valid = ((flags >> 3) & mask == mask) | (codes != 0)
    return valid, np.where(codes >= 4, 3, np.minimum(codes, 2)).astype("u1")


def pack(data):
    for key, (base, step) in PACK.items():
        value = data[key]
        data[key] = np.where(np.isfinite(value), np.clip(np.rint((value-base)/step), 0, 254), 255).astype("u1")
    return data


def unpack(key, values):
    base, step = PACK[key]
    return np.where(values == 255, np.nan, values.astype("f")*step+base)


def compute(weather, cells, indices, check, compact=False):
    """Limit peak memory even for a 31-day month. Keep one block of profiles in RAM."""
    subset = {key: cells[key][indices] for key in ("lon", "lat", "height", "cold", "exposure", "slope", "aspect")}
    refs, ratios = weights(weather, subset)
    n = weather["t"].shape[1]-1
    result = {}
    batch = max(1, 180_000//n)
    for start in range(0, len(indices), batch):
        check()
        sl = slice(start, start+batch)
        out = classify(weather, {k: v[sl] for k, v in subset.items()}, refs[sl], ratios[sl])
        if compact:
            pack(out)
        for key, values in out.items():
            if key not in result:
                result[key] = np.empty((len(indices), n), values.dtype)
            result[key][sl] = values
    return result
