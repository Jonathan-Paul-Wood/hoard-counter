"use client";

import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { CalendarDays, ChevronLeft, ChevronRight } from "lucide-react";
import { prettyDate, today } from "@/lib/api";
import type { SubscriptionOccurrence } from "@/lib/generated";
import { useLoad } from "./ui";

type Props = {
  subscriptionId: string;
  value: string;
  paymentDate?: string;
  onChange: (date: string) => void;
  label?: string;
};

export function OccurrenceDate(props: Props) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        className="occurrence-trigger"
        aria-label={props.label}
        aria-haspopup="dialog"
        onClick={() => setOpen(true)}
      >
        {props.value ? prettyDate(props.value) : "Choose date"}
        <CalendarDays size={15} />
      </button>
      {open &&
        createPortal(
          <Calendar {...props} close={() => setOpen(false)} />,
          document.body,
        )}
    </>
  );
}

function Calendar({
  subscriptionId,
  value,
  paymentDate,
  onChange,
  close,
}: Props & { close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [month, setMonth] = useState(() => {
    const initial = [value, paymentDate].find(
      (date) => date && /^[0-9]{4}-(0[1-9]|1[0-2])-\d{2}$/.test(date),
    );
    return (initial || today()).slice(0, 7);
  });
  const first = new Date(`${month}-01T00:00:00Z`);
  const last = new Date(first);
  last.setUTCMonth(last.getUTCMonth() + 1, 0);
  const end = last.toISOString().slice(0, 10);
  const { data, loading, error } = useLoad<{ items: SubscriptionOccurrence[] }>(
    `/subscriptions/${subscriptionId}/occurrences?start=${month}-01&end=${end}`,
    { items: [] },
  );
  const scheduled = new Map(
    loading || error ? [] : data.items.map((item) => [item.date, item]),
  );
  useEffect(() => {
    const node = dialog.current!;
    node.showModal();
    return () => node.close();
  }, []);
  function move(step: number) {
    const next = new Date(first);
    next.setUTCMonth(next.getUTCMonth() + step);
    setMonth(next.toISOString().slice(0, 7));
  }
  function choose(date: string) {
    onChange(date);
    close();
  }
  return (
    <dialog
      ref={dialog}
      className="occurrence-calendar"
      aria-label="Subscription occurrence date"
      onKeyDown={(e) => e.stopPropagation()}
      onCancel={close}
      onClick={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <div>
        <header>
          <button
            type="button"
            aria-label="Previous month"
            disabled={month === "0001-01"}
            onClick={() => move(-1)}
          >
            <ChevronLeft size={18} />
          </button>
          <input
            type="month"
            aria-label="Month"
            min="0001-01"
            max="9999-12"
            value={month}
            onChange={(e) => {
              if (e.target.value && e.target.validity.valid)
                setMonth(e.target.value);
            }}
          />
          <button
            type="button"
            aria-label="Next month"
            disabled={month === "9999-12"}
            onClick={() => move(1)}
          >
            <ChevronRight size={18} />
          </button>
        </header>
        <div className="occurrence-days">
          {["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"].map((day) => (
            <span key={day}>{day}</span>
          ))}
          {Array.from({ length: last.getUTCDate() }, (_, i) => {
            const date = `${month}-${String(i + 1).padStart(2, "0")}`;
            const occurrence = scheduled.get(date);
            return (
              <button
                key={date}
                type="button"
                style={
                  i === 0
                    ? { gridColumnStart: first.getUTCDay() + 1 }
                    : undefined
                }
                className={occurrence ? "scheduled" : ""}
                data-fulfilled={occurrence?.fulfilled}
                aria-label={
                  prettyDate(date) +
                  (occurrence?.fulfilled
                    ? ", fulfilled"
                    : occurrence
                      ? ", scheduled"
                      : "")
                }
                aria-pressed={date === value}
                onClick={() => choose(date)}
              >
                {i + 1}
              </button>
            );
          })}
        </div>
        <p role="status">
          {loading
            ? "Loading schedule…"
            : error
              ? "Schedule unavailable"
              : "Highlighted dates are scheduled. Crossed-out dates are fulfilled."}
        </p>
        <footer>
          <button type="button" onClick={() => choose("")}>
            Clear
          </button>
          <button type="button" onClick={() => choose(today())}>
            Today
          </button>
          <button type="button" onClick={close}>
            Cancel
          </button>
        </footer>
      </div>
    </dialog>
  );
}
