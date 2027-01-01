"use client";

import { Bar, BarChart, CartesianGrid, Cell, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { SecurityMonth } from "@/lib/api";
import { AXIS_TEXT, BAR_COLOR, CHART_HEIGHT, FALLBACK_SIZE, GRID_LINE, LINE_COLOR } from "./chartTheme";

const SERIES = [
  { key: "memsec_count", name: "MemSec", color: BAR_COLOR, hatch: "security-partial-memsec" },
  { key: "other_count", name: "Everyone else", color: LINE_COLOR, hatch: "security-partial-other" },
] as const;

/** Stacked bars: security events per month. Hatched when the month still has upcoming events. */
export default function SecurityChart({ data }: { data: SecurityMonth[] }) {
  return (
    <ResponsiveContainer width="100%" height={CHART_HEIGHT} initialDimension={FALLBACK_SIZE}>
      <BarChart data={data} margin={{ top: 8, right: 8, bottom: 8, left: 0 }}>
        <defs>
          {SERIES.map((series) => (
            <pattern
              key={series.hatch}
              id={series.hatch}
              width="6"
              height="6"
              patternUnits="userSpaceOnUse"
              patternTransform="rotate(45)"
            >
              <rect width="6" height="6" fill="#ffffff" />
              <rect width="3" height="6" fill={series.color} />
            </pattern>
          ))}
        </defs>
        <CartesianGrid vertical={false} stroke={GRID_LINE} />
        <XAxis
          dataKey="month"
          angle={-45}
          textAnchor="end"
          height={60}
          interval={0}
          tick={{ fill: AXIS_TEXT, fontSize: 12 }}
        />
        <YAxis allowDecimals={false} tick={{ fill: AXIS_TEXT, fontSize: 12 }} width={36} />
        <Tooltip
          labelFormatter={(month, items) =>
            items?.[0]?.payload?.has_upcoming_events ? `${month} (includes upcoming events)` : String(month)
          }
        />
        <Legend verticalAlign="top" height={28} wrapperStyle={{ fontSize: 12, color: AXIS_TEXT }} />
        {SERIES.map((series) => (
          <Bar
            key={series.key}
            stackId="security"
            dataKey={series.key}
            name={series.name}
            fill={series.color}
            isAnimationActive={false}
          >
            {data.map((month) => (
              <Cell
                key={month.month}
                fill={month.has_upcoming_events ? `url(#${series.hatch})` : series.color}
                stroke={series.color}
                strokeWidth={month.has_upcoming_events ? 1 : 0}
              />
            ))}
          </Bar>
        ))}
      </BarChart>
    </ResponsiveContainer>
  );
}
