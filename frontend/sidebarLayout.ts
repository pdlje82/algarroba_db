export const DEFAULT_INSPECTOR_WIDTH = 360;
export const DEFAULT_NAVIGATION_WIDTH = 260;
export function navigationLimits(viewportWidth: number) {
  return {min: 220, max: Math.max(220, Math.min(600, viewportWidth * 0.4))};
}
export function navigationWidth(preferred: number, viewportWidth: number) {
  const {min, max} = navigationLimits(viewportWidth);
  return Math.max(min, Math.min(max, preferred));
}
export function inspectorLimits(viewportWidth: number, navigation = DEFAULT_NAVIGATION_WIDTH) {
  return {min: 300, max: Math.max(300, Math.min(720, (viewportWidth - (viewportWidth >= 1200 ? navigation : 0)) / 2))};
}
export function inspectorWidth(preferred: number, viewportWidth: number, navigation = DEFAULT_NAVIGATION_WIDTH) {
  const {min, max} = inspectorLimits(viewportWidth, navigation);
  return Math.max(min, Math.min(max, preferred));
}
