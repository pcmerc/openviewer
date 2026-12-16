// Flat (azimuthal) positions of 10-20 and common 10-10 electrodes for scalp maps.
// x: left (-) to right (+), y: back (-) to nose (+); the head outline has radius 1.
// Names are as the server normalizes them (upper case, T7/T8/P7/P8 as T3/T4/T5/T6).

const LEFT: Record<string, [number, number]> = {
  FP1: [-0.25, 0.76], AF7: [-0.47, 0.65], AF3: [-0.27, 0.6],
  F7: [-0.65, 0.47], F5: [-0.49, 0.43], F3: [-0.33, 0.41], F1: [-0.16, 0.4],
  FT9: [-0.9, 0.3], FT7: [-0.76, 0.25], FC5: [-0.55, 0.21], FC3: [-0.36, 0.2], FC1: [-0.18, 0.2],
  T9: [-0.95, 0], T3: [-0.8, 0], C5: [-0.6, 0], C3: [-0.4, 0], C1: [-0.2, 0],
  TP9: [-0.9, -0.3], TP7: [-0.76, -0.25], CP5: [-0.55, -0.21], CP3: [-0.36, -0.2], CP1: [-0.18, -0.2],
  T5: [-0.65, -0.47], P5: [-0.49, -0.43], P3: [-0.33, -0.41], P1: [-0.16, -0.4],
  PO7: [-0.47, -0.65], PO3: [-0.27, -0.6], O1: [-0.25, -0.76],
};
const MID: Record<string, [number, number]> = {
  FPZ: [0, 0.8], AFZ: [0, 0.6], FZ: [0, 0.4], FCZ: [0, 0.2], CZ: [0, 0], CPZ: [0, -0.2], PZ: [0, -0.4], POZ: [0, -0.6], OZ: [0, -0.8],
};
const MIRROR: Record<string, string> = { "1": "2", "3": "4", "5": "6", "7": "8", "9": "10" };

export const ELECTRODE_POS: Record<string, [number, number]> = { ...MID };
for (const [name, [x, y]] of Object.entries(LEFT)) {
  ELECTRODE_POS[name] = [x, y];
  const m = /^(\D+)(\d+)$/.exec(name)!;
  ELECTRODE_POS[m[1] + MIRROR[m[2]]] = [-x, y];
}

type RGB = [number, number, number];
const hex = (h: string): RGB => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];
const mix = (a: RGB, b: RGB, k: number): RGB => [a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k];

function ramp(stops: string[]): (k: number) => RGB {
  const c = stops.map(hex);
  return (k) => {
    const x = Math.max(0, Math.min(1, k)) * (c.length - 1);
    const i = Math.min(c.length - 2, Math.floor(x));
    return mix(c[i], c[i + 1], x - i);
  };
}

// Sequential blue (magnitude); on a dark surface the low end recedes toward dark.
const BLUE = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"];
// Diverging blue <-> red with a neutral grey midpoint (polarity).
const DIV_LIGHT = ["#257de0", "#efefef", "#ec4647"];
const DIV_DARK = ["#338ced", "#383838", "#eb6263"];

/** Colour for k in [0, 1]: sequential low->high, or diverging negative->zero->positive. */
export function scaleColor(kind: "sequential" | "diverging", dark: boolean): (k: number) => RGB {
  if (kind === "diverging") return ramp(dark ? DIV_DARK : DIV_LIGHT);
  return ramp(dark ? [...BLUE].reverse() : BLUE);
}

export const rgb = (c: RGB) => `rgb(${Math.round(c[0])}, ${Math.round(c[1])}, ${Math.round(c[2])})`;
