// Angles use the same tenths-of-degrees encoding as eco_terrain.py.
export const bearings = ["N", "NE", "E", "SE", "S", "SW", "W", "NW", "Flat"];
export const north = [0, 1, 7], south = [3, 4, 5];
export const allTerrain = {
  directions: bearings.map((_, i) => i), minSlope: 0, maxSlope: 90, minElevation: 0, maxElevation: 4000,
};
export const restricted = filter => filter.directions.length < 9 || filter.minSlope > 0 ||
  filter.maxSlope < 90 || filter.minElevation > 0 || filter.maxElevation < 4000;
export const sector = (slope, aspect) => slope < 50 ? 8 : Math.floor((aspect + 225) / 450) % 8;
export function accepted(data, index, filter) {
  const offset = index * 3;
  return data[offset] >= filter.minElevation && data[offset] <= filter.maxElevation &&
    data[offset + 1] >= 10 * filter.minSlope && data[offset + 1] <= 10 * filter.maxSlope &&
    filter.directions.includes(sector(data[offset + 1], data[offset + 2]));
}

// Transverse Mercator for ETRS89 / UTM zone 30N in the Andarax study area.
// The browser uses longitude/latitude for both tilted and flat map picks.
export function surveyXY(lng, lat) {
  const rad = Math.PI / 180, phi = rad * lat;
  const e2 = 0.0066943800229, ep2 = e2 / (1 - e2), e4 = e2 * e2, e6 = e2 * e4;
  const t = Math.tan(phi), T = t * t, C = ep2 * Math.cos(phi) ** 2;
  const A = (lng + 3) * rad * Math.cos(phi);
  const N = 6378137 / Math.sqrt(1 - e2 * Math.sin(phi) ** 2);
  const M = 6378137 * ((1 - e2/4 - 3*e4/64 - 5*e6/256) * phi
    - (3*e2/8 + 3*e4/32 + 45*e6/1024) * Math.sin(2*phi)
    + (15*e4/256 + 45*e6/1024) * Math.sin(4*phi) - 35*e6/3072 * Math.sin(6*phi));
  const x = 500000 + .9996*N*(A + (1-T+C)*A**3/6 + (5-18*T+T*T+72*C-58*ep2)*A**5/120);
  const y = .9996*(M + N*t*(A*A/2 + (5-T+9*C+4*C*C)*A**4/24 + (61-58*T+T*T+600*C-330*ep2)*A**6/720));
  return [x, y];
}

export function gridXY(grid, lng, lat) {
  const [x,y] = surveyXY(lng, lat);
  return [(x-grid.bounds[0])/grid.resolution, (grid.bounds[3]-y)/grid.resolution];
}

export function terrainAt(grid, point) {
  if (!grid || !point) return null;
  const [col, row] = gridXY(grid, point.lng, point.lat).map(Math.floor);
  if (col < 0 || row < 0 || col >= grid.width || row >= grid.height) return null;
  const index = row * grid.width + col;
  const [elevation, slope, aspect] = grid.data.subarray(3*index, 3*index+3);
  if (elevation === grid.missing) return null;
  return { index, elevation, slope: slope / 10, aspect: aspect / 10, direction: bearings[sector(slope, aspect)] };
}

// A single four-corner stretch of the UTM raster drifts at the centre.
// Resample in Web Mercator once, using short linear spans along each row.
export function maskProjection(grid, maxSize = Infinity) {
  const scale = Math.min(1.5, maxSize / Math.max(grid.width, grid.height));
  const width = Math.ceil(grid.width * scale), height = Math.ceil(grid.height * scale);
  const lon = grid.corners.map(p => p[0]), lat = grid.corners.map(p => p[1]);
  const w = Math.min(...lon), e = Math.max(...lon), n = Math.max(...lat), s = Math.min(...lat);
  const merc = a => Math.asinh(Math.tan(a*Math.PI/180));
  const inverse = a => Math.atan(Math.sinh(a))*180/Math.PI;
  const rows = new Int32Array(width * height);
  const top = merc(n), delta = (merc(s) - top)/height;
  for (let r = 0; r < height; ++r) {
    const latitude = inverse(top + (r+.5)*delta);
    const project = j => gridXY(grid, w + (j+.5)*(e-w)/width, latitude);
    let [x, y] = project(0);
    for (let j = 0; j < width; j+=32) {
      const [u, v] = project(j + 32);
      for (let k=0; k<32 && j+k<width; ++k) {
        const col = Math.floor(x+(u-x)*k/32), row = Math.floor(y+(v-y)*k/32);
        rows[r*width+j+k] = col>=0 && col<grid.width && row>=0 && row<grid.height ? row*grid.width+col : -1;
      }
      x=u; y=v;
    }
  }
  return { rows, width, height, coordinates: [[w,n],[e,n],[e,s],[w,s]] };
}

export function pixelIndex(block, point) {
  if (!block.available) return 0;
  const a = point.lng - block.lon, b = point.lat - block.lat;
  const coord = c => Math.floor(c[0]+c[1]*a+c[2]*b+c[3]*a*a+c[4]*a*b+c[5]*b*b);
  const x = coord(block.x), y = coord(block.y);
  return x >= 0 && y >= 0 && x < block.width && y < block.height ? y*block.width + x : -1;
}

export function pixelDetails(block, i) {
  if (!block?.available || i < 0) return null;
  const day = offset => {
    const stamp = Date.parse(block.epoch) + 86400000 * offset;
    if (Number.isFinite(offset) && Number.isFinite(stamp)) return new Date(stamp).toISOString().slice(0, 10);
  };
  const raw = block.values[i], code = block.evidence?.[i];
  const status = block.evidenceLabels?.[code];
  const dates = [day(block.firstDay?.[i]), day(block.lastDay?.[i])].filter(Boolean);
  return { raw, label: block.labels?.[raw], status, dates: [...new Set(dates)], count: block.counts?.[i],
    lower: block.lower?.[i], upper: block.upper?.[i], years: block.years?.[i],
    earlier: block.earlier?.[i], later: block.later?.[i] };
}
