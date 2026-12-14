export const MIN_FOCAL_LENGTH = 18;
export const MAX_FOCAL_LENGTH = 120;
export const DEFAULT_FOCAL_LENGTH = 24;
// MapLibre's original field of view is 2 * atan(1 / 3), including for older saved cameras.
export const ORIGINAL_FOCAL_LENGTH = 36;

export function validFocalLength(mm) {
  return Number.isInteger(mm) && mm >= MIN_FOCAL_LENGTH && mm <= MAX_FOCAL_LENGTH;
}

export function verticalFieldOfView(mm) {
  // A 24 mm high virtual sensor. MapLibre keeps scale at the centre fixed
  // by adjusting the camera distance as the field of view changes.
  return 2 * Math.atan(12 / mm) * 180 / Math.PI;
}
