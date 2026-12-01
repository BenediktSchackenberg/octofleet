/**
 * One tooltip style for every recharts chart, from the theme tokens, so it is readable in light
 * and dark mode. The tokens are oklch colours: use them as `var(--x)`, never inside `hsl()`.
 *   <Tooltip {...chartTooltip} formatter={...} />
 */
import type { CSSProperties } from "react";

const contentStyle: CSSProperties = {
  backgroundColor: "var(--popover)",
  color: "var(--popover-foreground)",
  border: "1px solid var(--border)",
  borderRadius: 8,
  fontSize: 12,
  boxShadow: "0 4px 12px rgb(0 0 0 / 0.15)",
};

export const chartTooltip = {
  contentStyle,
  labelStyle: { color: "var(--popover-foreground)", fontWeight: 500 } as CSSProperties,
  // a series' own colour stays on its value; names without one take the text colour
  itemStyle: { padding: 0 } as CSSProperties,
  wrapperStyle: { outline: "none", zIndex: 20 } as CSSProperties,
} as const;

/** Axis ticks and grid lines in the theme's muted colours. */
export const chartAxisTick = { fill: "var(--muted-foreground)", fontSize: 11 } as const;
export const chartGridStroke = "var(--border)";
