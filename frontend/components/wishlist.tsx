"use client";

import { useEffect, useState } from "react";
import { Archive, ArchiveRestore, Check, Pencil, Star } from "lucide-react";
import {
  api,
  decimalSum,
  Entity,
  errorMessage,
  money,
  prettyDate,
  today,
} from "@/lib/api";
import { compareAmounts, toggleSort, type TableSort } from "@/lib/table-sort";
import type {
  Wish,
  WishPlan,
  WishlistSummary,
  WishSummary,
} from "@/lib/generated";
import {
  AddButton,
  Button,
  Empty,
  ErrorBox,
  Field,
  Loading,
  Modal,
  PageHead,
  Panel,
  Stat,
  useApp,
  useLoad,
} from "./ui";
import { TransactionEditor } from "./editors";

const statusLabels: Record<WishSummary["status"], string> = {
  upcoming: "Upcoming",
  on_track: "On track",
  behind: "Behind schedule",
  funded: "Target reached",
  archived: "Archived",
  fulfilled: "Fulfilled",
};

export function Wishlist() {
  const { version, categories, notify, refresh } = useApp();
  const [asOf, setAsOf] = useState(today);
  const [showArchived, setShowArchived] = useState(false);
  const [sort, setSort] = useState<TableSort>({
    key: "name",
    direction: "asc",
  });
  const [editor, setEditor] = useState<Wish | null | undefined>();
  const [transferWish, setTransferWish] = useState<WishSummary | null>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState("");
  const { data, loading, error } = useLoad<WishlistSummary>(
    `/wishlist-summary?as_of=${asOf}`,
    { items: [], as_of: asOf },
    version,
  );
  const categoryName = (id?: string | null) =>
    categories.find((c: Entity) => c.id === id)?.name || "Uncategorized";
  const items = data.items
    .filter((wish) => showArchived || !wish.archived)
    .sort((a, b) => {
      const value = (wish: WishSummary) =>
        sort.key === "category"
          ? categoryName(wish.category_id)
          : String(wish[sort.key as keyof WishSummary] || "");
      const result =
        sort.key === "amount"
          ? compareAmounts(a.amount, b.amount)
          : value(a).localeCompare(value(b), undefined, {
              numeric: true,
              sensitivity: "base",
            });
      return (
        result * (sort.direction === "asc" ? 1 : -1) || a.id.localeCompare(b.id)
      );
    });
  async function update(wish: WishSummary, changes: Partial<Wish>) {
    setBusy(true);
    setActionError("");
    try {
      await api(`/wishlists/${wish.id}`, {
        method: "PATCH",
        body: JSON.stringify({ ...changes, revision: wish.revision }),
      });
      refresh();
      notify(
        changes.archived !== undefined
          ? changes.archived
            ? "Wish archived."
            : "Wish restored."
          : changes.fulfilled
            ? "Wish fulfilled."
            : "Wish reopened.",
      );
    } catch (e) {
      setActionError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  function sortHeading(label: string, key: string) {
    return (
      <th
        aria-sort={
          sort.key === key
            ? sort.direction === "asc"
              ? "ascending"
              : "descending"
            : "none"
        }
      >
        <button
          className="sort-header"
          onClick={() => setSort(toggleSort(sort, key))}
        >
          {label}
          <span aria-hidden="true">
            {sort.key === key ? (sort.direction === "asc" ? "↑" : "↓") : "↕"}
          </span>
        </button>
      </th>
    );
  }
  return (
    <>
      <PageHead
        title="Wishlist"
        subtitle="Each wish is tracked separately. Transactions add or remove from the totals"
      />
      <div className="wishlist-toolbar">
        <AddButton onClick={() => setEditor(null)}>New wish</AddButton>
        <div className="wishlist-filters">
          <label className="checkbox-line">
            <input
              type="checkbox"
              checked={showArchived}
              onChange={(e) => setShowArchived(e.target.checked)}
            />
            Show archived
          </label>
          <Field label="Savings as of">
            <input
              type="date"
              required
              value={asOf}
              onChange={(e) => {
                if (e.target.value) setAsOf(e.target.value);
              }}
            />
          </Field>
        </div>
      </div>
      <ErrorBox error={error || actionError} />
      <div className="stats three">
        <Stat
          label="Target savings"
          value={money(decimalSum(items.map((w) => w.amount)))}
          icon={<Star size={20} />}
        />
        <Stat
          label="Saved"
          value={money(decimalSum(items.map((w) => w.saved)))}
          accent
        />
        <Stat
          label="Remaining to save"
          value={money(decimalSum(items.map((w) => w.remaining)))}
          hint={`As of ${prettyDate(asOf)}`}
        />
      </div>
      <Panel
        title="Wishes"
        subtitle="Bars track progress towards target savings. Link transactions to increase balances"
      >
        {loading ? (
          <Loading />
        ) : items.length ? (
          <div className="table-wrap">
            <table className="wishlist-table">
              <thead>
                <tr>
                  {sortHeading("Wishlist item", "name")}
                  {sortHeading("Category", "category")}
                  {sortHeading("Target date", "end_date")}
                  {sortHeading("Target amount", "amount")}
                  <th>Saved</th>
                  <th>Progress</th>
                  <th>
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {items.map((wish) => {
                  const percent = Math.max(
                    0,
                    Math.min(100, Number(wish.progress)),
                  );
                  return (
                    <tr key={wish.id}>
                      <td>
                        <button
                          className="table-link"
                          onClick={() => setEditor(wish)}
                        >
                          {wish.name}
                        </button>
                        <div className="cell-sub">
                          {money(wish.per_period)} every {wish.frequency}{" "}
                          {wish.period}
                          {wish.frequency === 1 ? "" : "s"}
                        </div>
                      </td>
                      <td>{categoryName(wish.category_id)}</td>
                      <td className="nowrap">{prettyDate(wish.end_date)}</td>
                      <td className="number">{money(wish.amount)}</td>
                      <td
                        className={`number ${Number(wish.saved) < 0 ? "negative" : ""}`}
                      >
                        {money(wish.saved)}
                      </td>
                      <td className="wish-progress">
                        <div className="budget-title">
                          <span
                            className={
                              wish.status === "behind" ? "negative" : ""
                            }
                          >
                            {statusLabels[wish.status]}
                          </span>
                          <span>{Number(wish.progress).toFixed(1)}%</span>
                        </div>
                        <div
                          className="budget-spending-bar"
                          role="progressbar"
                          aria-label={`${wish.name} savings progress`}
                          aria-valuemin={0}
                          aria-valuemax={100}
                          aria-valuenow={percent}
                          aria-valuetext={`${money(wish.saved)} saved of ${money(wish.amount)}. ${statusLabels[wish.status]}`}
                        >
                          <span
                            style={{
                              width: `${percent}%`,
                              backgroundColor:
                                wish.status === "behind"
                                  ? "#ee7d62"
                                  : "#315b46",
                            }}
                          />
                        </div>
                        <div className="cell-sub">
                          Expected by this date: {money(wish.expected_saved)}
                        </div>
                      </td>
                      <td>
                        <div className="wish-actions">
                          <button
                            className="icon-button"
                            aria-label={`Edit ${wish.name}`}
                            title="Edit wish"
                            onClick={() => setEditor(wish)}
                          >
                            <Pencil size={15} />
                          </button>
                          <button
                            className="icon-button"
                            disabled={busy}
                            aria-label={`${wish.archived ? "Restore" : "Archive"} ${wish.name}`}
                            title={
                              wish.archived ? "Restore wish" : "Archive wish"
                            }
                            onClick={() =>
                              update(wish, { archived: !wish.archived })
                            }
                          >
                            {wish.archived ? (
                              <ArchiveRestore size={15} />
                            ) : (
                              <Archive size={15} />
                            )}
                          </button>
                          <Button
                            variant="text"
                            disabled={busy}
                            onClick={() =>
                              update(wish, { fulfilled: !wish.fulfilled })
                            }
                          >
                            {wish.fulfilled ? (
                              "Reopen"
                            ) : (
                              <>
                                <Check size={14} />
                                Mark fulfilled
                              </>
                            )}
                          </Button>
                          {!wish.archived && !wish.fulfilled && (
                            <Button
                              variant="text"
                              onClick={() => setTransferWish(wish)}
                            >
                              Add transfer
                            </Button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <Empty
            title={
              data.items.length
                ? "No wishes match this view"
                : "Make your first wish"
            }
            message={
              data.items.length
                ? "Show archived wishes to see more."
                : "Set a savings target, then link transfers to add or remove savings."
            }
          />
        )}
      </Panel>
      {editor !== undefined && (
        <WishEditor
          record={editor || undefined}
          onClose={() => setEditor(undefined)}
        />
      )}
      {transferWish && (
        <TransactionEditor
          preset={{
            type: "Transfer",
            wish_id: transferWish.id,
            wish_direction: "add",
            description: `Savings for ${transferWish.name}`,
          }}
          onClose={() => setTransferWish(null)}
        />
      )}
    </>
  );
}

function WishEditor({
  record,
  onClose,
}: {
  record?: Wish;
  onClose: () => void;
}) {
  const { categories, notify, refresh } = useApp();
  const [values, setValues] = useState({
    name: record?.name || "",
    amount: record?.amount || "",
    category_id: record?.category_id || "",
    start_date: record?.start_date || today(),
    end_date: record?.end_date || "",
    frequency: String(record?.frequency || 1),
    period: record?.period || "month",
  });
  const [plan, setPlan] = useState<WishPlan | null>(null);
  const [planError, setPlanError] = useState("");
  const [calculating, setCalculating] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const put = (field: keyof typeof values, value: string) =>
    setValues((current) => ({ ...current, [field]: value }));
  const schedule = JSON.stringify({
    amount: values.amount,
    start_date: values.start_date,
    end_date: values.end_date,
    frequency: Number(values.frequency),
    period: values.period,
  });
  useEffect(() => {
    let active = true;
    setPlan(null);
    setPlanError("");
    const fields = JSON.parse(schedule);
    if (
      !fields.amount ||
      !fields.start_date ||
      !fields.end_date ||
      !fields.frequency ||
      !fields.period
    ) {
      setCalculating(false);
      return;
    }
    setCalculating(true);
    const timer = setTimeout(() => {
      api<WishPlan>("/wishlists/estimate", { method: "POST", body: schedule })
        .then((result) => {
          if (active) setPlan(result);
        })
        .catch((e) => {
          if (active) setPlanError(errorMessage(e));
        })
        .finally(() => {
          if (active) setCalculating(false);
        });
    }, 250);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [schedule]);
  async function save(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api(`/wishlists${record ? `/${record.id}` : ""}`, {
        method: record ? "PATCH" : "POST",
        body: JSON.stringify({
          ...values,
          frequency: Number(values.frequency),
          category_id: values.category_id || null,
          ...(record ? { revision: record.revision } : {}),
        }),
      });
      notify(record ? "Wish updated." : "Wish created.");
      refresh();
      onClose();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal
      title={record ? "Edit wish" : "New wish"}
      onClose={() => {
        if (!busy) onClose();
      }}
    >
      <form onSubmit={save}>
        <fieldset className="plain-fieldset" disabled={busy}>
          <div className="form-grid">
            <Field label="Wishlist Item" wide>
              <input
                required
                maxLength={160}
                value={values.name}
                onChange={(e) => put("name", e.target.value)}
              />
            </Field>
            <Field label="Target Amount (USD)">
              <input
                required
                type="number"
                min="0.01"
                step="0.01"
                value={values.amount}
                onChange={(e) => put("amount", e.target.value)}
              />
            </Field>
            <Field label="Category">
              <select
                value={values.category_id}
                onChange={(e) => put("category_id", e.target.value)}
              >
                <option value="">Uncategorized</option>
                {categories.map((c: Entity) => (
                  <option key={c.id} value={c.id}>
                    {c.name}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Start Date">
              <input
                required
                type="date"
                value={values.start_date}
                max={values.end_date || undefined}
                onChange={(e) => put("start_date", e.target.value)}
              />
            </Field>
            <Field label="Target Date">
              <input
                required
                type="date"
                min={values.start_date}
                value={values.end_date}
                onChange={(e) => put("end_date", e.target.value)}
              />
            </Field>
            <Field label="Repeat Every">
              <input
                required
                type="number"
                min="1"
                step="1"
                value={values.frequency}
                onChange={(e) => put("frequency", e.target.value)}
              />
            </Field>
            <Field label="Period">
              <select
                required
                value={values.period}
                onChange={(e) => put("period", e.target.value)}
              >
                {["day", "week", "month", "year"].map((period) => (
                  <option key={period} value={period}>
                    {period[0].toUpperCase() + period.slice(1)}
                  </option>
                ))}
              </select>
            </Field>
            <div className="full wish-estimate" aria-live="polite">
              {calculating ? (
                "Calculating savings…"
              ) : plan ? (
                <>
                  <strong>
                    Save {money(plan.per_period)} every {values.frequency}{" "}
                    {values.period}
                    {values.frequency === "1" ? "" : "s"}
                  </strong>
                  <p>
                    {plan.planned_deposits} planned deposit
                    {plan.planned_deposits === 1 ? "" : "s"}, starting{" "}
                    {prettyDate(values.start_date)}, to reach{" "}
                    {money(values.amount)} by {prettyDate(values.end_date)}.
                    Link transfers to record each deposit.
                  </p>
                </>
              ) : (
                "Enter a target amount and schedule to calculate savings per period."
              )}
              <ErrorBox error={planError} />
            </div>
          </div>
        </fieldset>
        <ErrorBox error={error} />
        <div className="modal-footer">
          <Button
            type="button"
            variant="secondary"
            disabled={busy}
            onClick={onClose}
          >
            Cancel
          </Button>
          <Button
            type="submit"
            busy={busy}
            disabled={!plan || calculating || !!planError}
          >
            {record ? "Save wish" : "Create wish"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
