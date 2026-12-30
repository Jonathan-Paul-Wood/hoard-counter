"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { FileUp, Trash2, Undo2, X } from "lucide-react";
import { OccurrenceDate } from "./occurrence-date";
import { api, ApiError, Entity, errorMessage } from "@/lib/api";
import {
  orderReviewRows,
  clearResolvedReviewErrors,
  approvalRowFailures,
  bulkEditReviewRows,
  editReviewTransaction,
  orientExpense,
  validRefundAccount,
  type ReviewOrder,
} from "@/lib/import-review";
import { bulkFields } from "@/lib/transaction-bulk-fields";
import { useImportSummary } from "./import-summary";
import {
  hasActiveImportJobs,
  hasNewImportResults,
  type ReviewSummary,
} from "@/lib/import-polling";
import { createOperationId } from "@/lib/operation-id";
import type {
  StatementPreview,
  StatementRow,
  StatementTransaction,
  StatementImportResult,
  PendingReview,
  ImportJob,
  ImportJobFile,
} from "@/lib/generated";
import {
  combineTransfer,
  combineExistingTransfer,
  submitStatementDocuments,
} from "@/lib/statement-import";
import { Button, ErrorBox, Field, Modal, useApp } from "./ui";

const importSteps = [
  "processing_file",
  "extracting_transactions",
  "identifying_accounts",
  "determining_categories",
] as const;

function ImportStepDots({
  file,
  active,
}: {
  file: ImportJobFile;
  active: boolean;
}) {
  const current = importSteps.findIndex((step) => step === file.status);
  return (
    <span className="import-step-dots" aria-hidden="true">
      {importSteps.map((step, index) => {
        const complete =
          file.state !== "queued" &&
          (file.state === "succeeded" ||
            file.status === "completed" ||
            index < current ||
            (index === current &&
              file.state === "running" &&
              file.total !== null &&
              file.completed >= file.total));
        const running =
          !complete && active && file.state === "running" && index === current;
        return (
          <span
            key={step}
            className={`import-step-dot${complete ? " complete" : running ? " running" : ""}`}
          />
        );
      })}
    </span>
  );
}

export function TransactionImport({
  onClose,
  reviewOnly = false,
}: {
  onClose: () => void;
  reviewOnly?: boolean;
}) {
  const { accounts, categories, tags, subscriptions, meta, notify, refresh } =
    useApp();
  const [files, setFiles] = useState<File[]>([]);
  const [accountId, setAccountId] = useState("");
  const [preview, setPreview] = useState<StatementPreview | null>(null);
  const [rows, setRowsInternal] = useState<StatementRow[]>([]);
  const [order, setOrder] = useState<ReviewOrder>("date");
  const [direction, setDirection] = useState<"asc" | "desc">("asc");
  const [bulkField, setBulkField] =
    useState<keyof StatementTransaction>("category_id");
  const [bulkValue, setBulkValue] = useState("");
  const [bulkTags, setBulkTags] = useState<string[]>([]);
  const [searchOpen, setSearchOpen] = useState(true);
  const [bulkEditOpen, setBulkEditOpen] = useState(true);
  const [showReviewWarning, setShowReviewWarning] = useState(true);
  const [deleteIds, setDeleteIds] = useState<string[]>([]);
  const cancelDelete = useCallback(() => setDeleteIds([]), []);
  const rowElements = useRef(new Map<string, HTMLTableRowElement>());
  const [focusedError, setFocusedError] = useState<string | null>(null);
  const [jobs, setJobs] = useState<ImportJob[]>([]);
  const lastSummary = useRef<ReviewSummary | null>(null);
  const [summaryVersion, setSummaryVersion] = useState(0);
  const [debouncedFilters, setDebouncedFilters] = useState({
    search: "",
    account: "",
    type: "",
    category: "",
    start: "",
    end: "",
  });

  const [filters, setFilters] = useState({
    search: "",
    account: "",
    type: "",
    category: "",
    start: "",
    end: "",
  });
  function filterBy(field: keyof typeof filters, value: string) {
    setFilters((current) => ({ ...current, [field]: value }));
    setAcknowledged(false);
    setFocusedError(null);
    setRowsInternal((current) =>
      current.map((row) => ({ ...row, selected: false, errors: [] })),
    );
    setUndo([]);
  }
  const [dirty, setDirty] = useState(false);
  const baseline = useRef(new Map<string, StatementRow>());
  const hidden = useRef(new Set<string>());
  const saveRequest = useRef<{ body: string; operationId: string } | null>(
    null,
  );
  const loadSequence = useRef(0);
  const saving = useRef(false);
  const setRows: typeof setRowsInternal = (value) => {
    setDirty(true);
    setRowsInternal((current) => {
      const next = typeof value === "function" ? value(current) : value;
      return clearResolvedReviewErrors(current, next);
    });
  };
  const [reviewing, setReviewing] = useState(reviewOnly);
  const [undo, setUndo] = useState<StatementRow[][]>([]);
  const [busy, setBusy] = useState(false);
  const close = useCallback(() => {
    if (
      !busy &&
      (!dirty ||
        window.confirm(
          "Discard unsaved changes? Saved drafts and background imports will remain.",
        ))
    )
      onClose();
  }, [busy, dirty, onClose]);
  const [error, setError] = useState("");
  const [acknowledged, setAcknowledged] = useState(false);
  const financialIds = new Set<string>(
    accounts
      .filter((a: Entity) => ["asset", "liability"].includes(a.account_class))
      .map((a: Entity) => a.id),
  );
  const currencies: string[] = (meta?.currencies || []).map(
    (c: { code: string }) => c.code,
  );

  function change(
    id: string,
    field: keyof StatementTransaction,
    value: unknown,
  ) {
    setRows((current) =>
      current.map((row) =>
        row.id === id
          ? {
              ...row,
              transaction: editReviewTransaction(
                row.transaction,
                field,
                value,
                accounts,
              ),
              errors: [],
            }
          : row,
      ),
    );
  }
  async function loadReview(reset = false) {
    if (saving.current && !reset) return;
    const sequence = ++loadSequence.current;
    const result = await api<PendingReview>("/transactions/import/review");
    if (sequence !== loadSequence.current || (saving.current && !reset)) return;
    // Older saved drafts may have the refund flag but still point out of the account.
    for (const row of result.rows) {
      if (row.transaction.type === "Expense" && row.transaction.is_refund)
        row.transaction = orientExpense(row.transaction, accounts);
    }
    setJobs(result.jobs);
    lastSummary.current = {
      pending_count: result.pending_count,
      jobs: result.jobs,
    };
    setPreview({ batch_id: "pending", rows: result.rows, warnings: [] });
    setRowsInternal((current) => {
      if (reset) {
        baseline.current = new Map(result.rows.map((row) => [row.id, row]));
        hidden.current.clear();
        return result.rows;
      }
      const remote = new Map(result.rows.map((row) => [row.id, row]));
      const retained = current.flatMap((row) => {
        const original = baseline.current.get(row.id);
        if (original && JSON.stringify(original) === JSON.stringify(row)) {
          const updated = remote.get(row.id);
          if (!updated) {
            baseline.current.delete(row.id);
            return [];
          }
          baseline.current.set(row.id, updated);
          return [updated];
        }
        return [row];
      });
      const existing = new Set(retained.map((row) => row.id));
      const added = result.rows.filter(
        (row) => !existing.has(row.id) && !hidden.current.has(row.id),
      );
      added.forEach((row) => baseline.current.set(row.id, row));
      return [...retained, ...added];
    });
  }
  useEffect(() => {
    if (!reviewing) return;
    void loadReview().catch((e) => setError(errorMessage(e)));
    return () => {
      ++loadSequence.current;
    };
  }, [reviewing]);
  const importSummary = useImportSummary(
    reviewing,
    summaryVersion,
    async (next) => {
      const previous = lastSummary.current;
      lastSummary.current = next;
      setJobs(next.jobs);
      if (previous && hasNewImportResults(previous, next)) await loadReview();
    },
  );
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedFilters(filters);
      if (
        reviewing &&
        JSON.stringify(filters) !== JSON.stringify(debouncedFilters)
      )
        void loadReview().catch((e) => setError(errorMessage(e)));
    }, 2000);
    return () => clearTimeout(timer);
  }, [filters, reviewing]);
  useEffect(() => {
    if (!dirty) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  async function analyze(e: React.FormEvent) {
    e.preventDefault();
    if (busy || !files.length) return;
    setBusy(true);
    setError("");
    try {
      const results = await submitStatementDocuments(files, accountId, (body) =>
        api<{ already_received?: boolean }>("/transactions/import/jobs", {
          method: "POST",
          body,
        }),
      );
      const failed = results.flatMap((result, index) =>
        result.status === "rejected"
          ? [`${files[index].name}: ${errorMessage(result.reason)}`]
          : [],
      );
      if (failed.length) {
        setError(failed.join(" "));
        setFiles(
          files.filter((_, index) => results[index].status === "rejected"),
        );
        notify(
          `${results.length - failed.length} files submitted. Retry the remaining files.`,
        );
        refresh();
        return;
      }
      if (
        results.some(
          (result) =>
            result.status === "fulfilled" && result.value.already_received,
        )
      )
        notify(
          "Previously received files were skipped. Existing drafts are available in Review Imports.",
        );
      setReviewing(true);
      setSummaryVersion((value) => value + 1);
      setDirty(false);
      refresh();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  async function saveReview(approve: boolean) {
    saving.current = true;
    ++loadSequence.current;
    setBusy(true);
    setError("");
    const submissionRows = approve
      ? rows.map((row) => ({ ...row, errors: [] }))
      : rows;
    if (approve) {
      setRowsInternal(submissionRows);
      setFocusedError(null);
    }
    try {
      const deleted = [...baseline.current.values()]
        .filter((row) => !rows.some((current) => current.id === row.id))
        .map((row) => ({ id: row.id, revision: row.revision }));
      const changes = submissionRows.filter(
        (row) =>
          (approve && row.selected) ||
          JSON.stringify(row) !== JSON.stringify(baseline.current.get(row.id)),
      );
      if (!changes.length && !deleted.length) {
        setDirty(false);
        return;
      }
      const submitted = changes.map((row) => ({
        ...row,
        selected: approve && visibleIds.has(row.id) && !!row.selected,
      }));
      const body = JSON.stringify({ rows: submitted, deleted, approve });
      if (!saveRequest.current || saveRequest.current.body !== body)
        saveRequest.current = { body, operationId: createOperationId() };
      const result = await api<StatementImportResult>(
        "/transactions/import/review/save",
        {
          method: "POST",
          body: JSON.stringify({
            operation_id: saveRequest.current.operationId,
            rows: submitted,
            deleted,
            approve,
          }),
        },
      );
      notify(
        result.total
          ? `Saved drafts and accepted ${result.total} transactions.`
          : "Pending changes saved.",
      );
      saveRequest.current = null;
      setUndo([]);
      setDirty(false);
      setAcknowledged(false);
      refresh();
      onClose();
    } catch (e) {
      setError(errorMessage(e));
      if (approve) {
        const failures = approvalRowFailures(
          e instanceof ApiError ? e.details?.error?.details : undefined,
          errorMessage(e),
          selected.map((row) => row.id),
        );
        const byId = new Map(
          failures.map((failure) => [failure.row_id, failure]),
        );
        setRowsInternal((current) =>
          current.map((row) => {
            const failure = byId.get(row.id);
            return failure
              ? {
                  ...row,
                  errors: failure.errors,
                  ...(failure.duplicate_ids
                    ? { duplicate_ids: failure.duplicate_ids }
                    : {}),
                }
              : row;
          }),
        );
      }
    } finally {
      saving.current = false;
      setBusy(false);
    }
  }
  async function cancelChecks(id: string) {
    try {
      await api(`/transactions/import/jobs/${id}/cancel`, { method: "POST" });
      setSummaryVersion((value) => value + 1);
    } catch (e) {
      setError(errorMessage(e));
    }
  }
  async function clearJob(id: string) {
    setBusy(true);
    setError("");
    try {
      await api(`/transactions/import/jobs/${id}`, { method: "DELETE" });
      setSummaryVersion((value) => value + 1);
      refresh();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  async function retryJob(id: string) {
    setBusy(true);
    setError("");
    try {
      await api(`/transactions/import/jobs/${id}/retry`, { method: "POST" });
      setSummaryVersion((value) => value + 1);
      refresh();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  function removeDraft(id: string) {
    hidden.current.add(id);
    setRows((current) => current.filter((row) => row.id !== id));
    setUndo([]);
  }
  function merge(left: string, right: string, existing = false) {
    let next = existing
      ? combineExistingTransfer(rows, left, right, financialIds)
      : combineTransfer(rows, left, right, financialIds);
    if (next === rows) {
      setError(
        "These edited rows no longer match a transfer. Review their accounts, currencies, amounts, and dates.",
      );
      return;
    }
    const removed = rows.filter(
      (row) => !next.some((item) => item.id === row.id),
    );
    removed.forEach((row) => hidden.current.add(row.id));
    next = next.map((row) =>
      row.transaction.type === "Transfer" &&
      row.sources.length >
        (rows.find((item) => item.id === row.id)?.sources.length || 0)
        ? {
            ...row,
            combined_ids: [
              ...new Set([
                ...(row.combined_ids || []),
                ...removed.flatMap((item) => [
                  item.id,
                  ...(item.combined_ids || []),
                ]),
              ]),
            ],
          }
        : row,
    );
    setUndo([...undo, rows]);
    setRows(next);
    setError("");
  }
  const orderedRows = orderReviewRows(rows, order, direction, accounts);
  const visibleRows = orderedRows.filter((row) => {
    const tx = row.transaction;
    const text = [
      tx.description,
      tx.notes,
      tx.amount,
      ...row.sources.map((source) => source.filename),
      ...accounts
        .filter((a: Entity) =>
          [tx.source_account_id, tx.destination_account_id].includes(a.id),
        )
        .map((a: Entity) => a.name),
      categories.find((c: Entity) => c.id === tx.category_id)?.name,
      ...tags
        .filter((tag: Entity) => tx.tag_ids?.includes(tag.id))
        .map((tag: Entity) => tag.name),
    ]
      .join(" ")
      .toLowerCase();
    return (
      (!debouncedFilters.search ||
        text.includes(debouncedFilters.search.toLowerCase())) &&
      (!debouncedFilters.account ||
        (debouncedFilters.account === "none"
          ? !tx.source_account_id || !tx.destination_account_id
          : [tx.source_account_id, tx.destination_account_id].includes(
              debouncedFilters.account,
            ))) &&
      (!debouncedFilters.type ||
        (debouncedFilters.type === "none"
          ? !tx.type
          : tx.type === debouncedFilters.type)) &&
      (!debouncedFilters.category ||
        (debouncedFilters.category === "none"
          ? !tx.category_id
          : tx.category_id === debouncedFilters.category)) &&
      (!debouncedFilters.start || tx.date >= debouncedFilters.start) &&
      (!debouncedFilters.end || tx.date <= debouncedFilters.end)
    );
  });
  const erroredRows = orderedRows.filter((row) => row.errors?.length);
  function nextError() {
    if (!erroredRows.length) return;
    const index = erroredRows.findIndex((row) => row.id === focusedError);
    const next = erroredRows[(index + 1) % erroredRows.length];
    if (!visibleRows.some((row) => row.id === next.id))
      setFilters({
        search: "",
        account: "",
        type: "",
        category: "",
        start: "",
        end: "",
      });
    setFocusedError(next.id);
    // Also scroll when cycling back to the same, sole error.
    rowElements.current
      .get(next.id)
      ?.scrollIntoView({ behavior: "smooth", block: "center" });
    rowElements.current.get(next.id)?.focus({ preventScroll: true });
  }
  useEffect(() => {
    if (!focusedError) return;
    const element = rowElements.current.get(focusedError);
    element?.scrollIntoView({ behavior: "smooth", block: "center" });
    element?.focus({ preventScroll: true });
  }, [focusedError, filters, order, direction]);
  const visibleIds = new Set(visibleRows.map((row) => row.id));
  const selected = visibleRows.filter((row) => row.selected);
  const selectedSubscription = selected[0]?.transaction.subscription_id;
  const includesRefund = selected.some((row) => row.transaction.is_refund);
  const selectedDuplicates = selected.filter(
    (row) => row.duplicate_ids?.length,
  );
  const bulkOptions: { value: string; label: string }[] | undefined =
    bulkField === "type"
      ? ["Income", "Expense", "Transfer"].map((value) => ({
          value,
          label: value,
        }))
      : bulkField === "source_account_id" ||
          bulkField === "destination_account_id"
        ? accounts
            .filter(
              (a: Entity & { account_class: string }) =>
                !includesRefund || validRefundAccount(a, bulkField),
            )
            .map((a: Entity) => ({
              value: a.id,
              label: `${a.name} (${a.currency})${a.closed_on ? " — archived" : ""}`,
            }))
        : bulkField === "currency" || bulkField === "destination_currency"
          ? currencies.map((value) => ({ value, label: value }))
          : bulkField === "category_id"
            ? categories.map((c: Entity) => ({ value: c.id, label: c.name }))
            : bulkField === "subscription_id"
              ? subscriptions.map((s: Entity) => ({
                  value: s.id,
                  label: s.name,
                }))
              : bulkField === "is_refund" || bulkField === "investment_fee"
                ? [
                    { value: "true", label: "Yes" },
                    { value: "false", label: "No" },
                  ]
                : undefined;
  const bulkCanBeEmpty = [
    "description",
    "notes",
    "category_id",
    "subscription_id",
    "subscription_date",
    "destination_amount",
    "destination_currency",
    "tag_ids",
  ].includes(bulkField);
  function applyBulkEdit() {
    const value =
      bulkField === "tag_ids"
        ? bulkTags
        : bulkField === "is_refund" || bulkField === "investment_fee"
          ? bulkValue === "true"
          : ["category_id", "subscription_id", "subscription_date"].includes(
                bulkField,
              )
            ? bulkValue || null
            : bulkValue;
    setRows((current) =>
      bulkEditReviewRows(
        current,
        new Set(selected.map((row) => row.id)),
        bulkField,
        value,
        accounts,
      ),
    );
    setAcknowledged(false);
    setUndo([]);
  }
  async function runRules() {
    setBusy(true);
    setError("");
    saving.current = true;
    ++loadSequence.current;
    try {
      const result = await api<{ transactions: StatementTransaction[] }>(
        "/rules/apply-drafts",
        {
          method: "POST",
          body: JSON.stringify({
            transactions: visibleRows.map((row) => row.transaction),
          }),
        },
      );
      const updates = new Map(
        visibleRows.map((row, index) => [row.id, result.transactions[index]]),
      );
      setRows((current) =>
        current.map((row) =>
          updates.has(row.id)
            ? { ...row, transaction: updates.get(row.id)!, errors: [] }
            : row,
        ),
      );
      setAcknowledged(false);
      notify(
        `Rules applied and subscription matching attempted for ${visibleRows.length} drafts. Save Draft or Approve to save changes.`,
      );
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      saving.current = false;
      setBusy(false);
    }
  }
  const updateCount = selected.filter(
    (row) => row.existing_transaction_id,
  ).length;
  const createCount = selected.length - updateCount;
  const unacknowledgedDuplicates = selected.some((row) =>
    row.duplicate_ids?.some((id) => !row.acknowledged_duplicates?.includes(id)),
  );

  if (deleteIds.length)
    return (
      <Modal title="Delete selected drafts?" onClose={cancelDelete}>
        <p>
          Delete {deleteIds.length} selected draft
          {deleteIds.length === 1 ? "" : "s"}? Save Draft or Approve to save
          this deletion. Saved transactions will not be deleted.
        </p>
        <div className="modal-footer">
          <Button variant="secondary" onClick={cancelDelete}>
            Cancel
          </Button>
          <Button
            variant="danger"
            onClick={() => {
              const ids = new Set(deleteIds);
              ids.forEach((id) => hidden.current.add(id));
              setRows((current) => current.filter((row) => !ids.has(row.id)));
              setUndo([]);
              setAcknowledged(false);
              setDeleteIds([]);
            }}
          >
            Delete drafts
          </Button>
        </div>
      </Modal>
    );

  return (
    <Modal
      title={reviewing ? "Review Imports" : "Import Transactions"}
      subtitle={
        reviewing
          ? "Edit drafts, save progress, or approve selected transactions. Closing discards unsaved edits."
          : "Upload statements, CSV lists or receipts for background processing."
      }
      onClose={close}
      wide
      className="statement-import-modal"
    >
      <div className="statement-import-body">
        {reviewing && (
          <div className="toolbar utility-actions">
            <span>
              {importSummary.checking
                ? "Checking import jobs…"
                : hasActiveImportJobs(jobs)
                  ? "Active import jobs"
                  : "No active jobs"}
            </span>
            <Button
              type="button"
              variant="secondary"
              disabled={importSummary.checking}
              onClick={importSummary.check}
            >
              Check summary
            </Button>
          </div>
        )}
        <ErrorBox error={importSummary.error} />
        {reviewing &&
          jobs.map((job) => (
            <section
              className="notice"
              key={job.id}
              aria-label="Import progress"
            >
              <strong>
                {job.state === "ack_pending"
                  ? "Results saved"
                  : job.state.replaceAll("_", " ")}
              </strong>
              <span>
                {" "}
                —{" "}
                {job.files.filter((file) => file.state === "succeeded").length}/
                {job.files.length} files completed
              </span>
              {job.files.map((file) => (
                <p className="small import-job-progress" key={file.run_id}>
                  <ImportStepDots
                    file={file}
                    active={["processing", "delayed"].includes(job.state)}
                  />
                  <span>
                    {file.filename}:{" "}
                    {file.state === "queued"
                      ? "Queued"
                      : file.state === "failed"
                        ? "Failed"
                        : file.status.replaceAll("_", " ")}
                    {file.state !== "failed" &&
                      ` — ${file.completed}/${file.total ?? "?"}`}
                    {file.error != null &&
                      typeof file.error === "object" &&
                      "message" in file.error &&
                      ` — ${String(file.error.message)}`}
                  </span>
                </p>
              ))}
              {job.error && <p role="alert">{job.error}</p>}
              {job.warnings?.map((warning, index) => (
                <p key={index}>{warning}</p>
              ))}
              {job.state === "delayed" && (
                <Button
                  variant="secondary"
                  disabled={busy}
                  onClick={() => void cancelChecks(job.id)}
                >
                  Cancel checks
                </Button>
              )}
              {["completed", "failed", "cancelled"].includes(job.state) && (
                <Button
                  variant="secondary"
                  disabled={busy}
                  onClick={() => void clearJob(job.id)}
                >
                  Clear status
                </Button>
              )}
              {(job.state === "failed" ||
                (job.state === "completed" &&
                  job.files.some((file) => file.state === "failed"))) && (
                <Button
                  variant="secondary"
                  disabled={busy}
                  onClick={() => void retryJob(job.id)}
                >
                  Retry
                </Button>
              )}
            </section>
          ))}
        {!reviewing ? (
          <form onSubmit={analyze}>
            <Field
              label="Account (optional)"
              hint="Assign every uploaded document to this account and skip automatic account identification."
            >
              <select
                value={accountId}
                onChange={(e) => setAccountId(e.target.value)}
                disabled={busy}
              >
                <option value="">Identify automatically</option>
                {accounts
                  .filter((account: Entity) => financialIds.has(account.id))
                  .map((account: Entity) => (
                    <option key={account.id} value={account.id}>
                      {account.name}
                    </option>
                  ))}
              </select>
            </Field>
            <Field
              label="Statements, transaction lists or receipts"
              hint="PDF, CSV, PNG, JPEG, TIFF or WebP. Select multiple files; each is submitted as a separate job using the selected account. Limit: 20 MiB per file including context; processor limits may be lower."
            >
              <input
                type="file"
                multiple
                required
                disabled={busy}
                accept="text/csv,.csv,application/pdf,image/png,image/jpeg,image/tiff,image/webp,.pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp"
                onChange={(e) => setFiles(Array.from(e.target.files || []))}
              />
            </Field>
            <p className="muted small">
              Files, account details, categories and rules will be sent to OCR
              Processor and its SystemOne model. Original files are discarded
              after analysis.
            </p>
            {files.map((file, i) => (
              <p key={i} className="small">
                {file.name}
              </p>
            ))}
            {busy && (
              <p role="status">
                Analyzing statements… This can take several minutes. Keep this
                window open.
              </p>
            )}
            <ErrorBox error={error} />
            <div className="modal-footer">
              <Button
                type="button"
                variant="secondary"
                onClick={onClose}
                disabled={busy}
              >
                Cancel
              </Button>
              <Button type="submit" busy={busy} disabled={!files.length}>
                <FileUp size={16} /> Analyze statements
              </Button>
            </div>
          </form>
        ) : (
          <>
            {showReviewWarning && (
              <div className="notice import-review-warning">
                <button
                  type="button"
                  className="icon-button"
                  aria-label="Dismiss review warning"
                  onClick={() => setShowReviewWarning(false)}
                >
                  <X size={16} />
                </button>
                Review dates, amounts, accounts, and categories before
                accepting. Save Draft keeps transactions pending. Approve moves
                selected transactions to the ledger and saves other draft edits.
                Deletions take effect when saved. Transfer suggestions require
                explicit combination. Matching a saved transaction updates it
                into a transfer when approved.
              </div>
            )}
            {preview?.warnings.map((warning, i) => (
              <p className="muted small" key={i}>
                {warning}
              </p>
            ))}
            {!rows.length && (
              <p>
                No pending transactions. Background results will appear here
                when ready.
              </p>
            )}
            {!!undo.length && (
              <Button
                variant="secondary"
                disabled={busy}
                onClick={() => {
                  setRows(undo[undo.length - 1]);
                  setUndo(undo.slice(0, -1));
                }}
              >
                <Undo2 size={15} /> Undo combine
              </Button>
            )}
            <fieldset disabled={busy} className="import-fieldset">
              <details
                className="import-review-section"
                open={searchOpen}
                onToggle={(e) => setSearchOpen(e.currentTarget.open)}
              >
                <summary>Search drafts</summary>
                <div className="import-review-section-content">
                  <div className="form-grid">
                    <Field label="Search drafts">
                      <input
                        value={filters.search}
                        onChange={(e) => filterBy("search", e.target.value)}
                        placeholder="Description, notes, amount, source..."
                      />
                    </Field>
                    <Field label="Filter account">
                      <select
                        value={filters.account}
                        onChange={(e) => filterBy("account", e.target.value)}
                      >
                        <option value="">All accounts</option>
                        <option value="none">
                          Undefined (missing account)
                        </option>
                        {accounts.map((a: Entity) => (
                          <option key={a.id} value={a.id}>
                            {a.name}
                          </option>
                        ))}
                      </select>
                    </Field>
                    <Field label="Filter type">
                      <select
                        value={filters.type}
                        onChange={(e) => filterBy("type", e.target.value)}
                      >
                        <option value="">All types</option>
                        <option value="none">Undefined</option>
                        {["Income", "Expense", "Transfer"].map((type) => (
                          <option key={type}>{type}</option>
                        ))}
                      </select>
                    </Field>
                    <Field label="Filter category">
                      <select
                        value={filters.category}
                        onChange={(e) => filterBy("category", e.target.value)}
                      >
                        <option value="">All categories</option>
                        <option value="none">Undefined (uncategorized)</option>
                        {categories.map((c: Entity) => (
                          <option key={c.id} value={c.id}>
                            {c.name}
                          </option>
                        ))}
                      </select>
                    </Field>
                    <Field label="From date">
                      <input
                        type="date"
                        value={filters.start}
                        onChange={(e) => filterBy("start", e.target.value)}
                      />
                    </Field>
                    <Field label="Through date">
                      <input
                        type="date"
                        value={filters.end}
                        onChange={(e) => filterBy("end", e.target.value)}
                      />
                    </Field>
                  </div>
                  <div className="form-grid">
                    <Field label="Order by">
                      <select
                        value={order}
                        onChange={(e) =>
                          setOrder(e.target.value as ReviewOrder)
                        }
                      >
                        <option value="date">Date</option>
                        <option value="amount">Amount</option>
                        <option value="account">Account</option>
                        <option value="upload-file">Upload file</option>
                      </select>
                    </Field>
                    <Field label="Order direction">
                      <select
                        value={direction}
                        onChange={(e) =>
                          setDirection(e.target.value as "asc" | "desc")
                        }
                      >
                        <option value="asc">Ascending</option>
                        <option value="desc">Descending</option>
                      </select>
                    </Field>
                  </div>
                </div>
              </details>
              <details
                className="import-review-section"
                open={bulkEditOpen}
                onToggle={(e) => setBulkEditOpen(e.currentTarget.open)}
              >
                <summary>Edit selected field</summary>
                <div className="import-bulk-edit import-review-section-content">
                  <Field label="Edit selected field">
                    <select
                      value={bulkField}
                      onChange={(e) => {
                        setBulkField(
                          e.target.value as keyof StatementTransaction,
                        );
                        setBulkValue("");
                        setBulkTags([]);
                      }}
                    >
                      {Object.entries(bulkFields).map(([value, label]) => (
                        <option key={value} value={value}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </Field>
                  <Field
                    label={
                      bulkField === "tag_ids"
                        ? "Replace tags (select multiple or none)"
                        : "New value"
                    }
                  >
                    {bulkField === "tag_ids" ? (
                      <select
                        multiple
                        value={bulkTags}
                        onChange={(e) =>
                          setBulkTags(
                            Array.from(
                              e.target.selectedOptions,
                              (option) => option.value,
                            ),
                          )
                        }
                      >
                        {tags.map((tag: Entity) => (
                          <option key={tag.id} value={tag.id}>
                            {tag.name}
                          </option>
                        ))}
                      </select>
                    ) : bulkOptions ? (
                      <select
                        value={bulkValue}
                        onChange={(e) => setBulkValue(e.target.value)}
                      >
                        <option value="">
                          {bulkField === "category_id"
                            ? "Uncategorized"
                            : bulkField === "subscription_id"
                              ? "No subscription"
                              : bulkField === "destination_currency"
                                ? "Account currency"
                                : "Choose value…"}
                        </option>
                        {bulkOptions.map((option) => (
                          <option key={option.value} value={option.value}>
                            {option.label}
                          </option>
                        ))}
                      </select>
                    ) : bulkField === "subscription_date" &&
                      selectedSubscription &&
                      selected.every(
                        (row) =>
                          row.transaction.subscription_id ===
                          selectedSubscription,
                      ) ? (
                      <OccurrenceDate
                        subscriptionId={selectedSubscription}
                        paymentDate={selected[0].transaction.date}
                        value={bulkValue}
                        onChange={setBulkValue}
                      />
                    ) : (
                      <input
                        type={
                          bulkField === "date" ||
                          bulkField === "subscription_date"
                            ? "date"
                            : "text"
                        }
                        value={bulkValue}
                        onChange={(e) => setBulkValue(e.target.value)}
                      />
                    )}
                  </Field>
                  <Button
                    variant="secondary"
                    disabled={
                      !selected.length || (!bulkCanBeEmpty && !bulkValue)
                    }
                    onClick={applyBulkEdit}
                  >
                    Apply to selected
                    {selected.length ? ` (${selected.length})` : ""}
                  </Button>
                </div>
              </details>
              <div className="import-review-actions">
                <Button
                  variant="secondary"
                  disabled={!visibleRows.length}
                  onClick={() => {
                    setRows((current) =>
                      current.map((row) =>
                        visibleIds.has(row.id)
                          ? { ...row, selected: true }
                          : { ...row, selected: false },
                      ),
                    );
                    setAcknowledged(false);
                  }}
                >
                  Select all
                </Button>
                <span>
                  {visibleRows.length} of {rows.length} drafts
                </span>
                <Button
                  variant="secondary"
                  disabled={!selected.length}
                  onClick={() => {
                    setRows((current) =>
                      current.map((row) => ({ ...row, selected: false })),
                    );
                    setAcknowledged(false);
                  }}
                >
                  Deselect all
                </Button>
                <div className="import-review-rule-actions">
                  <Button
                    variant="secondary"
                    disabled={!selectedDuplicates.length}
                    onClick={() =>
                      setDeleteIds(selectedDuplicates.map((row) => row.id))
                    }
                  >
                    Remove selected potential duplicates (
                    {selectedDuplicates.length})
                  </Button>
                  <Button
                    variant="secondary"
                    aria-label="Delete selected drafts"
                    title="Delete selected drafts"
                    disabled={!selected.length}
                    onClick={() => setDeleteIds(selected.map((row) => row.id))}
                  >
                    <Trash2 size={16} />
                  </Button>
                  <Button
                    variant="secondary"
                    disabled={!visibleRows.length}
                    onClick={runRules}
                  >
                    Run rules
                  </Button>
                </div>
              </div>
              {!!rows.length && !visibleRows.length && (
                <p>No drafts match these filters.</p>
              )}
              <div className="statement-preview-scroll">
                <table className="statement-preview">
                  <thead>
                    <tr>
                      <th>Approve</th>
                      <th>Date / description</th>
                      <th>Type / accounts</th>
                      <th>Amounts / currencies</th>
                      <th>Category / tags / notes</th>
                      <th>Source / review</th>
                    </tr>
                  </thead>
                  <tbody>
                    {visibleRows.map((row) => {
                      const index = rows.indexOf(row);
                      const t = row.transaction;
                      const input = (
                        field: keyof StatementTransaction,
                        label: string,
                        type = "text",
                      ) => (
                        <label className="field">
                          <span>{label}</span>
                          <input
                            aria-label={`${label} row ${index + 1}`}
                            type={type}
                            value={String(t[field] ?? "")}
                            onChange={(e) =>
                              change(row.id, field, e.target.value)
                            }
                          />
                        </label>
                      );
                      const accountSelect = (
                        field: "source_account_id" | "destination_account_id",
                        label: string,
                      ) => (
                        <label className="field">
                          <span>{label}</span>
                          <select
                            aria-label={`${label} row ${index + 1}`}
                            value={t[field]}
                            onChange={(e) =>
                              change(row.id, field, e.target.value)
                            }
                          >
                            <option value="">Choose account…</option>
                            {accounts
                              .filter(
                                (a: Entity & { account_class: string }) =>
                                  !t.is_refund || validRefundAccount(a, field),
                              )
                              .map((a: Entity) => (
                                <option key={a.id} value={a.id}>
                                  {a.name} ({a.currency})
                                  {a.closed_on ? " — archived" : ""}
                                </option>
                              ))}
                          </select>
                        </label>
                      );
                      return (
                        <tr
                          key={row.id}
                          ref={(element) => {
                            if (element)
                              rowElements.current.set(row.id, element);
                            else rowElements.current.delete(row.id);
                          }}
                          tabIndex={-1}
                          aria-label={`Transaction row ${index + 1}${row.errors?.length ? ", has errors" : ""}`}
                          className={
                            row.errors?.length ? "import-row-error" : ""
                          }
                        >
                          <td>
                            <input
                              type="checkbox"
                              aria-label={`Approve row ${index + 1}`}
                              checked={!!row.selected}
                              onChange={(e) =>
                                setRows(
                                  rows.map((r) =>
                                    r.id === row.id
                                      ? { ...r, selected: e.target.checked }
                                      : r,
                                  ),
                                )
                              }
                            />
                          </td>
                          <td>
                            {input("date", "Date", "date")}
                            {input("description", "Description")}
                          </td>
                          <td>
                            <label className="field">
                              <span>Type</span>
                              <select
                                aria-label={`Type row ${index + 1}`}
                                value={t.type}
                                onChange={(e) =>
                                  change(row.id, "type", e.target.value)
                                }
                              >
                                <option value="">Choose type…</option>
                                {["Income", "Expense", "Transfer"].map((v) => (
                                  <option key={v}>{v}</option>
                                ))}
                              </select>
                            </label>
                            {accountSelect("source_account_id", "Source")}
                            {accountSelect(
                              "destination_account_id",
                              "Destination",
                            )}
                            {t.type === "Expense" && (
                              <label className="checkbox-line">
                                <input
                                  type="checkbox"
                                  checked={!!t.is_refund}
                                  onChange={(e) =>
                                    change(
                                      row.id,
                                      "is_refund",
                                      e.target.checked,
                                    )
                                  }
                                />{" "}
                                Refund
                              </label>
                            )}
                          </td>
                          <td>
                            {input("amount", "Amount")}
                            <label className="field">
                              <span>Currency</span>
                              <select
                                aria-label={`Currency row ${index + 1}`}
                                value={t.currency}
                                onChange={(e) =>
                                  change(row.id, "currency", e.target.value)
                                }
                              >
                                <option value="">Choose currency…</option>
                                {currencies.map((v) => (
                                  <option key={v}>{v}</option>
                                ))}
                              </select>
                            </label>
                            {t.type === "Transfer" && (
                              <>
                                {input(
                                  "destination_amount",
                                  "Destination amount",
                                )}
                                <label className="field">
                                  <span>Destination currency</span>
                                  <select
                                    value={t.destination_currency || ""}
                                    onChange={(e) =>
                                      change(
                                        row.id,
                                        "destination_currency",
                                        e.target.value,
                                      )
                                    }
                                  >
                                    <option value="">Account currency</option>
                                    {currencies.map((v) => (
                                      <option key={v}>{v}</option>
                                    ))}
                                  </select>
                                </label>
                              </>
                            )}
                          </td>
                          <td>
                            <label className="field">
                              <span>Category</span>
                              <select
                                aria-label={`Category row ${index + 1}`}
                                value={t.category_id || ""}
                                onChange={(e) =>
                                  change(
                                    row.id,
                                    "category_id",
                                    e.target.value || null,
                                  )
                                }
                              >
                                <option value="">Uncategorized</option>
                                {categories.map((c: Entity) => (
                                  <option key={c.id} value={c.id}>
                                    {c.name}
                                  </option>
                                ))}
                              </select>
                            </label>
                            <fieldset className="import-fieldset">
                              <legend>Tags</legend>
                              {tags.map((tag: Entity) => (
                                <label key={tag.id} className="checkbox-line">
                                  <input
                                    type="checkbox"
                                    aria-label={`${tag.name} row ${index + 1}`}
                                    checked={(t.tag_ids || []).includes(tag.id)}
                                    onChange={(e) =>
                                      change(
                                        row.id,
                                        "tag_ids",
                                        e.target.checked
                                          ? [...(t.tag_ids || []), tag.id]
                                          : (t.tag_ids || []).filter(
                                              (id) => id !== tag.id,
                                            ),
                                      )
                                    }
                                  />
                                  {tag.name}
                                </label>
                              ))}
                            </fieldset>
                            <label className="field">
                              <span>Notes</span>
                              <textarea
                                rows={2}
                                maxLength={10000}
                                value={t.notes || ""}
                                onChange={(e) =>
                                  change(row.id, "notes", e.target.value)
                                }
                              />
                            </label>
                            {!!subscriptions.length && (
                              <label className="field">
                                <span>Subscription</span>
                                <select
                                  aria-label={`Subscription row ${index + 1}`}
                                  value={t.subscription_id || ""}
                                  onChange={(e) => {
                                    setRows((current) =>
                                      current.map((item) =>
                                        item.id === row.id
                                          ? {
                                              ...item,
                                              errors: [],
                                              transaction: {
                                                ...item.transaction,
                                                subscription_id:
                                                  e.target.value || null,
                                                subscription_date: null,
                                              },
                                            }
                                          : item,
                                      ),
                                    );
                                  }}
                                >
                                  <option value="">No subscription</option>
                                  {subscriptions.map((subscription: Entity) => (
                                    <option
                                      key={subscription.id}
                                      value={subscription.id}
                                    >
                                      {subscription.name}
                                    </option>
                                  ))}
                                </select>
                              </label>
                            )}
                            {t.subscription_id && (
                              <Field label="Subscription occurrence">
                                <OccurrenceDate
                                  label={`Subscription occurrence row ${index + 1}`}
                                  subscriptionId={t.subscription_id}
                                  paymentDate={t.date}
                                  value={t.subscription_date || ""}
                                  onChange={(date) =>
                                    change(row.id, "subscription_date", date)
                                  }
                                />
                              </Field>
                            )}
                          </td>
                          <td>
                            <Button
                              variant="text"
                              onClick={() => removeDraft(row.id)}
                            >
                              Delete draft
                            </Button>
                            {row.sources.map((source, i) => (
                              <p className="small" key={i}>
                                {source.filename}, page {source.page}
                              </p>
                            ))}
                            {row.existing_transaction_id && (
                              <p className="notice small">
                                Approval will update the matched saved
                                transaction into a transfer instead of creating
                                a new entry. Use Undo combine to cancel this
                                match.
                              </p>
                            )}
                            {row.warnings?.map((warning, i) => (
                              <p className="small" key={i}>
                                {warning}
                              </p>
                            ))}
                            {row.errors?.map((message, i) => (
                              <p
                                role="alert"
                                className="small import-error"
                                key={i}
                              >
                                {message}
                              </p>
                            ))}
                            {!!row.duplicate_ids?.length && (
                              <label className="checkbox-line small">
                                <input
                                  type="checkbox"
                                  checked={row.duplicate_ids.every((id) =>
                                    row.acknowledged_duplicates?.includes(id),
                                  )}
                                  onChange={(e) =>
                                    setRows(
                                      rows.map((r) =>
                                        r.id === row.id
                                          ? {
                                              ...r,
                                              acknowledged_duplicates: e.target
                                                .checked
                                                ? r.duplicate_ids
                                                : [],
                                            }
                                          : r,
                                      ),
                                    )
                                  }
                                />{" "}
                                Import despite possible duplicate
                              </label>
                            )}
                            {row.transfer_candidates?.map((id) => {
                              const candidate = rows.find((r) => r.id === id);
                              return (
                                candidate && (
                                  <Button
                                    key={id}
                                    variant="text"
                                    onClick={() => merge(row.id, id)}
                                  >
                                    Combine with row{" "}
                                    {rows.indexOf(candidate) + 1}
                                  </Button>
                                )
                              );
                            })}
                            {row.existing_transfer_candidates?.map(
                              (candidate) => {
                                const saved = candidate.transaction;
                                const ownId = financialIds.has(
                                  saved.source_account_id,
                                )
                                  ? saved.source_account_id
                                  : saved.destination_account_id;
                                const accountName =
                                  accounts.find(
                                    (account: Entity) => account.id === ownId,
                                  )?.name || "Account";
                                return (
                                  <div key={candidate.id}>
                                    <p className="small">
                                      Saved: {saved.description} — {accountName}
                                      , {saved.date}, {saved.amount}{" "}
                                      {saved.currency}
                                    </p>
                                    <Button
                                      variant="text"
                                      disabled={rows.some(
                                        (item) =>
                                          item.existing_transaction_id ===
                                          candidate.id,
                                      )}
                                      onClick={() =>
                                        merge(row.id, candidate.id, true)
                                      }
                                    >
                                      Match saved transaction
                                    </Button>
                                  </div>
                                );
                              },
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </fieldset>
            {!!rows.length && (
              <label className="checkbox-line">
                <input
                  type="checkbox"
                  checked={acknowledged}
                  disabled={busy}
                  onChange={(e) => setAcknowledged(e.target.checked)}
                />{" "}
                I have reviewed the selected transactions.
              </label>
            )}
            <ErrorBox error={error} />
            <div className="import-review-actions">
              <span role="status">
                {erroredRows.length} transaction
                {erroredRows.length === 1 ? "" : "s"} with errors
              </span>
              <Button
                variant="secondary"
                disabled={busy || !erroredRows.length}
                onClick={nextError}
              >
                Next
              </Button>
            </div>
            <div className="modal-footer">
              <Button variant="secondary" disabled={busy} onClick={close}>
                Close
              </Button>
              <Button
                variant="secondary"
                disabled={busy || !dirty}
                onClick={() => saveReview(false)}
              >
                Save Draft
              </Button>
              <Button
                busy={busy}
                disabled={
                  !selected.length || !acknowledged || unacknowledgedDuplicates
                }
                onClick={() => saveReview(true)}
              >
                Approve{selected.length ? ` (${selected.length})` : ""}
              </Button>
            </div>
          </>
        )}
      </div>
    </Modal>
  );
}
