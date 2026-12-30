"use client";

import { useState } from "react";
import { OccurrenceDate } from "./occurrence-date";
import { api, Entity, errorMessage, query } from "@/lib/api";
import type {
  StatementTransaction,
  TransactionBulkPreview,
} from "@/lib/generated";
import { bulkFields } from "@/lib/transaction-bulk-fields";
import { Button, ErrorBox, Field, Loading, Modal, useApp, useLoad } from "./ui";

export function TransactionBulkEdit({
  filters,
  onClose,
}: {
  filters: Record<string, string>;
  onClose: () => void;
}) {
  const { accounts, categories, tags, subscriptions, meta, notify, refresh } =
    useApp();
  // Keep the preview fixed for this modal, including IDs and revisions across all pages.
  const [previewFilters] = useState(filters);
  const {
    data,
    loading,
    error: loadError,
  } = useLoad<TransactionBulkPreview>(
    `/transactions/bulk-edit/preview?${query(previewFilters)}`,
    { targets: [], total: 0 },
  );
  const [field, setField] = useState<keyof StatementTransaction>("category_id");
  const [value, setValue] = useState("");
  const [tagIds, setTagIds] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const optional = [
    "notes",
    "category_id",
    "budget_id",
    "subscription_id",
    "subscription_date",
    "destination_amount",
    "destination_currency",
    "tag_ids",
  ].includes(field);
  const currencies = (meta?.currencies || [{ code: "USD" }]).map((c: any) => ({
    value: typeof c === "string" ? c : c.code,
    label: typeof c === "string" ? c : c.code,
  }));
  const options: { value: string; label: string }[] | undefined =
    field === "type"
      ? ["Income", "Expense", "Transfer"].map((value) => ({
          value,
          label: value,
        }))
      : field === "source_account_id" || field === "destination_account_id"
        ? accounts.map((a: Entity) => ({
            value: a.id,
            label: `${a.name} (${a.currency})${a.closed_on ? " — archived" : ""}`,
          }))
        : field === "currency" || field === "destination_currency"
          ? currencies
          : field === "category_id"
            ? categories.map((c: Entity) => ({ value: c.id, label: c.name }))
            : field === "subscription_id"
              ? subscriptions.map((s: Entity) => ({
                  value: s.id,
                  label: s.name,
                }))
              : field === "is_refund" || field === "investment_fee"
                ? [
                    { value: "true", label: "Yes" },
                    { value: "false", label: "No" },
                  ]
                : undefined;

  async function apply(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const result = await api<{ total: number }>("/transactions/bulk-edit", {
        method: "POST",
        body: JSON.stringify({
          targets: data.targets,
          field,
          value:
            field === "tag_ids"
              ? tagIds
              : field === "is_refund" || field === "investment_fee"
                ? value === "true"
                : [
                      "category_id",
                      "budget_id",
                      "subscription_id",
                      "subscription_date",
                    ].includes(field)
                  ? value || null
                  : value,
        }),
      });
      notify(
        `Updated ${result.total} transaction${result.total === 1 ? "" : "s"}.`,
      );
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
      title="Edit filtered transactions"
      onClose={() => {
        if (!busy) onClose();
      }}
    >
      <form onSubmit={apply}>
        {loading ? (
          <Loading />
        ) : (
          <p className="dialog-copy">
            This will edit {data.total} transaction{data.total === 1 ? "" : "s"}{" "}
            matching your filters, across all pages.
          </p>
        )}
        <ErrorBox error={loadError || error} />
        <fieldset
          className="plain-fieldset"
          disabled={busy || loading || !!loadError}
        >
          <div className="form-grid">
            <Field label="Field to edit">
              <select
                value={field}
                onChange={(e) => {
                  setField(e.target.value as keyof StatementTransaction);
                  setValue("");
                  setTagIds([]);
                  setError("");
                }}
              >
                {Object.entries(bulkFields).map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
            </Field>
            <Field
              label={field === "tag_ids" ? "Replace tags" : "New value"}
              hint={
                field === "tag_ids"
                  ? "Replaces existing tags. Select none to clear tags."
                  : optional
                    ? "Leave blank to clear this field."
                    : undefined
              }
            >
              {field === "tag_ids" ? (
                <select
                  multiple
                  value={tagIds}
                  onChange={(e) =>
                    setTagIds(
                      Array.from(e.target.selectedOptions, (o) => o.value),
                    )
                  }
                >
                  {tags.map((tag: Entity) => (
                    <option key={tag.id} value={tag.id}>
                      {tag.name}
                    </option>
                  ))}
                </select>
              ) : options ? (
                <select
                  value={value}
                  required={!optional}
                  onChange={(e) => setValue(e.target.value)}
                >
                  <option value="">
                    {optional ? "None" : "Choose a value"}
                  </option>
                  {options.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              ) : field === "subscription_date" &&
                previewFilters.subscription_id &&
                !previewFilters.subscription_id.includes(",") ? (
                <OccurrenceDate
                  subscriptionId={previewFilters.subscription_id}
                  value={value}
                  onChange={setValue}
                />
              ) : (
                <input
                  type={
                    field === "date" || field === "subscription_date"
                      ? "date"
                      : "text"
                  }
                  inputMode={
                    field === "amount" || field === "destination_amount"
                      ? "decimal"
                      : undefined
                  }
                  required={!optional}
                  value={value}
                  onChange={(e) => setValue(e.target.value)}
                />
              )}
            </Field>
          </div>
        </fieldset>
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
            disabled={
              loading ||
              !!loadError ||
              !data.total ||
              (!optional && !value.trim())
            }
          >
            Apply to {data.total} transaction{data.total === 1 ? "" : "s"}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
