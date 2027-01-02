"use client";

import { DateInput } from "./occurrence-date";
import { useMemo, useState } from "react";
import {
  runningBalances,
  money,
  prettyDate,
  query,
  today,
  type Entity,
} from "@/lib/api";
import type { BalanceHistory } from "@/lib/generated";
import { useApp, useLoad } from "./ui";

export function useBalanceHistory(path: string | null) {
  const { version } = useApp();
  const { data, loading, error } = useLoad<BalanceHistory | null>(
    path,
    null,
    version,
  );
  const points = useMemo(() => {
    if (!path || loading || error || !data) return;
    return runningBalances(data);
  }, [data, path, loading, error]);
  return {
    points,
    error,
    opening: data?.start_balance,
    currency: data?.currency,
  };
}

const day = 86400000;

export function BalanceChart({ account }: { account: Entity }) {
  const [end, setEnd] = useState<string>(account.as_of || today());
  const [start, setStart] = useState(() =>
    new Date(Date.parse(end) - 29 * day).toISOString().slice(0, 10),
  );
  const valid = start && end && start <= end;
  const { points, opening, currency, error } = useBalanceHistory(
    valid
      ? `/accounts/${account.id}/balance-history?${query({ start, end })}`
      : null,
  );
  return (
    <section className="stat balance-chart" aria-label="Balance history">
      <div className="balance-range">
        <label>
          Balance from
          <DateInput
            value={start}
            onChange={(nextDate) => setStart(nextDate)}
          />
        </label>
        <label>
          through
          <DateInput
            value={end}
            onChange={(nextDate) => setEnd(nextDate)}
          />
        </label>
      </div>
      {!valid ? (
        <small>Choose a valid date range.</small>
      ) : error ? (
        <small role="alert">{error}</small>
      ) : !points || opening === undefined ? (
        <small>Loading balances…</small>
      ) : (
        <BalanceLine
          key={start + end}
          start={start}
          end={end}
          opening={opening}
          points={points}
          currency={currency}
        />
      )}
    </section>
  );
}

type Points = ReturnType<typeof runningBalances>;

function BalanceLine({
  start,
  end,
  opening,
  points,
  currency,
}: {
  start: string;
  end: string;
  opening: string;
  points: Points;
  currency?: string;
}) {
  const [active, setActive] = useState<number | null>(null);
  const plot = useMemo(() => {
    const first = Date.parse(start);
    const days = (Date.parse(end) - first) / day + 1;
    const entries = [
      { date: start, balance: opening, formatted: money(opening, currency) },
      ...points,
    ];
    let low = Number(opening),
      high = low;
    const counts = new Map<string, number>();
    for (const point of points) {
      low = Math.min(low, Number(point.balance));
      high = Math.max(high, Number(point.balance));
      counts.set(point.date, (counts.get(point.date) || 0) + 1);
    }
    let position = 0;
    const marks = entries.map((point, i) => {
      // Space same-day entries within their day so each can be inspected.
      position =
        i && entries[i - 1].date === point.date ? position + 1 : i ? 1 : 0;
      const offset = (Date.parse(point.date) - first) / day;
      const fraction = position / ((counts.get(point.date) || 0) + 1);
      const x = 1 + (98 * (offset + fraction)) / days;
      const y =
        high === low
          ? 50
          : 91 - (82 * (Number(point.balance) - low)) / (high - low);
      return { ...point, x, y };
    });
    const last = marks[marks.length - 1];
    marks.push({ ...last, date: end, x: 99 });
    return { marks, line: marks.map(({ x, y }) => `${x},${y}`).join(" ") };
  }, [start, end, opening, points, currency]);
  const selected = active === null ? undefined : plot.marks[active];
  return (
    <div
      className="balance-plot"
      tabIndex={0}
      role="group"
      aria-label="Account balance. Use left and right arrows to inspect values."
      onPointerMove={(event) => {
        const rect = event.currentTarget.getBoundingClientRect();
        const x = (100 * (event.clientX - rect.left)) / rect.width;
        let left = 0,
          right = plot.marks.length - 1;
        while (left < right) {
          const mid = Math.floor((left + right) / 2);
          if (x > (plot.marks[mid].x + plot.marks[mid + 1].x) / 2)
            left = mid + 1;
          else right = mid;
        }
        setActive(left);
      }}
      onPointerLeave={() => setActive(null)}
      onFocus={() => setActive(0)}
      onBlur={() => setActive(null)}
      onKeyDown={(e) => {
        if (e.key === "Escape") setActive(null);
        if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
        e.preventDefault();
        setActive(
          Math.max(
            0,
            Math.min(
              plot.marks.length - 1,
              (active ?? 0) + (e.key === "ArrowLeft" ? -1 : 1),
            ),
          ),
        );
      }}
    >
      <svg width="100%" height="100%" aria-hidden="true">
        <svg viewBox="0 0 100 100" preserveAspectRatio="none">
          <polygon
            points={`1,100 ${plot.line} 99,100`}
            fill="var(--green-pale)"
          />
          <polyline
            points={plot.line}
            fill="none"
            stroke="var(--green)"
            strokeWidth="2"
            strokeLinejoin="round"
            vectorEffect="non-scaling-stroke"
          />
        </svg>
        {plot.marks.map(({ x, y }, i) => (
          <circle
            key={i}
            cx={x + "%"}
            cy={y + "%"}
            r={i === active ? 4 : 2}
            fill="var(--green)"
          />
        ))}
      </svg>
      {selected && (
        <span
          className="balance-tooltip"
          role="tooltip"
          aria-live="polite"
          style={{ [selected.x > 50 ? "left" : "right"]: 0 }}
        >
          {prettyDate(selected.date)} · {selected.formatted}
        </span>
      )}
      {!points.length && !selected && (
        <small>No activity · {money(opening, currency)}</small>
      )}
    </div>
  );
}
