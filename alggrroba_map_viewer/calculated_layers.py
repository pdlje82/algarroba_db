"""Weighted raster models shared with the layer editor.

Definitions are application assets. Requests supply only bounded weights and
a missing-data policy. Source files are resolved by each product's adapter.
"""
import json
from pathlib import Path

DEFINITIONS = json.loads((Path(__file__).parent / "src/calculated-layer-specs.json").read_bytes())


class WeightedLayer:
    def __init__(self, spec):
        self.spec = spec
        self.scales = {item["key"]: item["scale"] for item in spec["inputs"]}
        self.anchors = {item["key"] for item in spec["inputs"] if item.get("anchor")}
        if set(self.scales) != set(spec["defaults"]) or any(a == b for a, b in self.scales.values()):
            raise ValueError("Check the layer's input weights and scale endpoints.")

    def normalise(self, key, values):
        import numpy as np
        low, high = self.scales[key]
        return np.clip((values-low)/(high-low), 0, 1)

    def combine(self, inputs, weights, *, require_all=False):
        import numpy as np
        shape = next(iter(inputs.values())).shape
        total, numerator, squared = (np.zeros(shape, np.float32) for _ in range(3))
        anchor = np.zeros(shape, bool)
        if require_all:
            complete = np.full(shape, all(not w or k in inputs for k, w in weights.items()), bool)
        for key, values in inputs.items():
            w = weights[key]
            if not w:
                continue
            valid = np.isfinite(values)
            if require_all:
                complete &= valid
            if key in self.anchors:
                anchor |= valid
            scaled = np.where(valid, self.normalise(key, values), 0)
            numerator += scaled * w
            squared += scaled * scaled * w
            total += valid * w
        supported = total > 0
        if require_all:
            supported &= complete
        if any(weights[k] for k in self.anchors):
            supported &= anchor
        denom = np.where(supported, total, 1)
        average = numerator / denom
        spread = np.sqrt(np.maximum(0, squared / denom - average**2))
        quality = 100 * total / sum(weights.values()) * np.maximum(0, 1-spread)
        return np.where(supported, 100*average, np.nan), np.where(supported, quality, np.nan)


TREE = WeightedLayer(DEFINITIONS["eco-score"])
HISTORY = WeightedLayer(DEFINITIONS["eco-history-score"])
