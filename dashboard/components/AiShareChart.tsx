"use client";

import {
  Bar,
  CartesianGrid,
  Cell,
  ComposedChart,
  LabelList,
  Legend,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { AiMonthCount } from "@/lib/api";
import { shareLabel } from "@/lib/format";
import { AXIS_TEXT, BAR_COLOR, CHART_HEIGHT, FALLBACK_SIZE, GRID_LINE, LINE_COLOR } from "./chartTheme";

const HATCH_ID = "ai-partial-month-hatch";

type DotProps = { cx?: number; cy?: number; payload?: AiMonthCount };

/** Share marker: filled circle, hollow when the month still has upcoming events (provisional). */
function ShareDot({ cx, cy, payload }: DotProps) {
  if (cx === undefined || cy === undefined || !payload || payload.ai_share === null) return <g />;
  return (
    <circle
      cx={cx}
      cy={cy}
      r={4}
      stroke={LINE_COLOR}
      strokeWidth={2}
      fill={payload.has_upcoming_events ? "#ffffff" : LINE_COLOR}
    />
  );
}

/** Bars: AI events per month (left axis). Line: AI's share of all events (right axis). */
export default function AiShareChart({ data }: { data: AiMonthCount[] }) {
  return (
    <ResponsiveContainer width="100%" height={CHART_HEIGHT} initialDimension={FALLBACK_SIZE}>
      <ComposedChart data={data} margin={{ top: 20, right: 8, bottom: 8, left: 0 }}>
        <defs>
          <pattern id={HATCH_ID} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect width="6" height="6" fill="#ffffff" />
            <rect width="3" height="6" fill={BAR_COLOR} />
          </pattern>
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
        <YAxis
          yAxisId="count"
          allowDecimals={false}
          tick={{ fill: AXIS_TEXT, fontSize: 12 }}
          width={36}
          label={{ value: "AI events", angle: -90, position: "insideLeft", fill: AXIS_TEXT, fontSize: 12, dx: 6 }}
        />
        <YAxis
          yAxisId="share"
          orientation="right"
          domain={[0, "auto"]}
          tickFormatter={(value) => `${Math.round(Number(value) * 100)}%`}
          tick={{ fill: AXIS_TEXT, fontSize: 12 }}
          width={44}
        />
        <Tooltip
          formatter={(value, name) => [name === "Share of all events" ? shareLabel(value as number | null) : value, name]}
          labelFormatter={(month, items) =>
            items?.[0]?.payload?.has_upcoming_events ? `${month} (includes upcoming events)` : String(month)
          }
        />
        <Legend verticalAlign="top" height={28} wrapperStyle={{ fontSize: 12, color: AXIS_TEXT }} />
        <Bar yAxisId="count" dataKey="ai_count" name="AI events" fill={BAR_COLOR} isAnimationActive={false}>
          {data.map((month) => (
            <Cell
              key={month.month}
              fill={month.has_upcoming_events ? `url(#${HATCH_ID})` : BAR_COLOR}
              stroke={BAR_COLOR}
              strokeWidth={month.has_upcoming_events ? 2 : 0}
            />
          ))}
          <LabelList dataKey="ai_count" position="top" fill={AXIS_TEXT} fontSize={11} />
        </Bar>
        <Line
          yAxisId="share"
          type="linear"
          dataKey="ai_share"
          name="Share of all events"
          stroke={LINE_COLOR}
          strokeWidth={2}
          connectNulls={false}
          dot={<ShareDot />}
          activeDot={{ r: 5, fill: LINE_COLOR }}
          isAnimationActive={false}
        />
      </ComposedChart>
    </ResponsiveContainer>
  );
}
