"use client";

import { money, prettyDate } from "@/lib/api";
import { Empty } from "./ui";

export function PeriodChange({
  value,
  previous,
  inverse = false,
}: {
  value?: string | null;
  previous?: string;
  inverse?: boolean;
}) {
  if (previous === undefined) return null;
  const change = Number(value);
  const tone =
    value == null || change === 0
      ? "neutral"
      : (inverse ? change < 0 : change > 0)
        ? "positive"
        : "negative";
  return (
    <span
      className={`period-change ${tone}`}
      title={`Previous period: ${money(previous)}`}
    >
      {value == null
        ? "New"
        : `${change > 0 ? "↑ +" : change < 0 ? "↓ " : ""}${change.toLocaleString("en-US", { maximumFractionDigits: 1 })}%`}
      <span className="period-change-context"> vs previous period</span>
    </span>
  );
}

export function ReportSpending({
  items,
  kind,
}: {
  items: any[];
  kind: string;
}) {
  const maximum = Math.max(
    ...items.map((item) => Math.abs(Number(item.amount))),
    1,
  );
  if (!items.length)
    return (
      <Empty
        title={`No ${kind} spending`}
        message="No non-zero spending matches this period and these filters."
      />
    );
  return (
    <div
      className="report-spending-scroll"
      role="region"
      aria-label={`Spending by ${kind}`}
      tabIndex={0}
    >
      <div className="spending-bars">
        {items.map((item) => (
          <div
            className="spending-row"
            key={item[`${kind}_id`] || "uncategorized"}
          >
            <div>
              <span>{item.name}</span>
              <strong>{money(item.amount)}</strong>
            </div>
            <div className="bar-track">
              <span
                style={{
                  width: `${(Math.abs(Number(item.amount)) / maximum) * 100}%`,
                }}
              />
            </div>
            <PeriodChange
              value={item.percent_change}
              previous={item.previous}
              inverse
            />
          </div>
        ))}
      </div>
    </div>
  );
}

export function NetWorthChart({ items }: { items: any[] }) {
  const valid = items.filter((item) => !item.incomplete);
  if (!valid.length)
    return (
      <Empty
        title="Net worth is unavailable"
        message="Add the missing dated exchange rates to value this period."
      />
    );
  const values = valid.map((item) => Number(item.net_worth));
  const low = Math.min(...values),
    high = Math.max(...values),
    span = high - low || Math.max(Math.abs(high) * 0.1, 1);
  const x = (i: number) => 100 + (i / Math.max(items.length - 1, 1)) * 560;
  const y = (value: number) => 175 - ((value - low) / span) * 140;
  return (
    <div className="chart net-worth-chart">
      <svg
        viewBox="0 0 700 220"
        role="img"
        aria-label="Weekly net worth trend in USD"
      >
        {[low, low + span / 2, low + span].map((value, i) => (
          <g key={i}>
            <text
              x="90"
              y={y(value) + 4}
              textAnchor="end"
              fontSize="11"
              fill="currentColor"
            >
              {money(String(value))}
            </text>
            <line
              x1="100"
              x2="660"
              y1={y(value)}
              y2={y(value)}
              stroke="#e8e8df"
              strokeDasharray="3 5"
            />
          </g>
        ))}
        {items.map((item, i) =>
          item.incomplete ? null : (
            <g key={item.date}>
              {i > 0 && !items[i - 1].incomplete && (
                <line
                  x1={x(i - 1)}
                  y1={y(Number(items[i - 1].net_worth))}
                  x2={x(i)}
                  y2={y(Number(item.net_worth))}
                  stroke="#315b46"
                  strokeWidth="3"
                />
              )}
              <circle
                cx={x(i)}
                cy={y(Number(item.net_worth))}
                r="3"
                fill="#315b46"
              >
                <title>
                  {prettyDate(item.date)}: {money(item.net_worth)}
                </title>
              </circle>
            </g>
          ),
        )}
        <text x="100" y="210" fontSize="11" fill="currentColor">
          {prettyDate(items[0].date)}
        </text>
        <text
          x="660"
          y="210"
          textAnchor="end"
          fontSize="11"
          fill="currentColor"
        >
          {prettyDate(items.at(-1).date)}
        </text>
      </svg>
      {items.some((item) => item.incomplete) && (
        <p className="muted">Gaps indicate missing exchange rates.</p>
      )}
    </div>
  );
}
