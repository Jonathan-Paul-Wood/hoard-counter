"use client";

import { useEffect, useRef } from "react";
import { ChevronRight } from "lucide-react";

// An empty selection means no filter (all records, including unassigned ones).
export function MultiSelect({
  label,
  options,
  value,
  onChange,
}: {
  label: string;
  options: { id: string; name: string }[];
  value: string[];
  onChange: (value: string[]) => void;
}) {
  const dropdown = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const close = (event: PointerEvent) => {
      if (dropdown.current && !dropdown.current.contains(event.target as Node))
        dropdown.current.open = false;
    };
    document.addEventListener("pointerdown", close);
    return () => document.removeEventListener("pointerdown", close);
  }, []);
  return (
    <details
      ref={dropdown}
      className="budget-category-filter multi-select"
      onKeyDown={(event) => {
        if (event.key === "Escape") {
          event.preventDefault();
          event.currentTarget.open = false;
          event.currentTarget.querySelector("summary")?.focus();
        }
      }}
    >
      <summary
        className="button secondary"
        aria-label={`Filter ${label.toLowerCase()}`}
      >
        {label} ({value.length ? value.length : "All"}){" "}
        <ChevronRight size={14} />
      </summary>
      <div className="budget-category-options">
        <button
          type="button"
          className="button secondary"
          onClick={() => onChange([])}
        >
          All {label.toLowerCase()}
        </button>
        {options.map((option) => (
          <label key={option.id}>
            <input
              type="checkbox"
              checked={value.includes(option.id)}
              onChange={(event) =>
                onChange(
                  event.target.checked
                    ? [...value, option.id]
                    : value.filter((id) => id !== option.id),
                )
              }
            />
            {option.name}
          </label>
        ))}
        {!options.length && <p>No {label.toLowerCase()} yet.</p>}
      </div>
    </details>
  );
}
