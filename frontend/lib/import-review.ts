import type { StatementRow, StatementTransaction } from "./generated";
import { compareAmounts } from "./table-sort.ts";

type ReviewAccount = { id: string; account_class: string; system?: string };

export function validRefundAccount(
  account: ReviewAccount,
  field: keyof StatementTransaction,
) {
  return field === "source_account_id"
    ? account.account_class === "expense"
    : ["asset", "liability"].includes(account.account_class);
}

export function orientExpense(
  tx: StatementTransaction,
  accounts: ReviewAccount[],
) {
  const sides = [tx.source_account_id, tx.destination_account_id].map((id) =>
    accounts.find((account) => account.id === id),
  );
  const expense =
    sides.find((a) => a?.account_class === "expense") ??
    accounts.find((a) => a.system === "expense");
  const financial = sides.find(
    (a) => a && ["asset", "liability"].includes(a.account_class),
  );
  const source = tx.is_refund ? expense : financial;
  const destination = tx.is_refund ? financial : expense;
  if (
    source?.id === tx.source_account_id &&
    destination?.id === tx.destination_account_id
  )
    return tx;
  // Conversion fields belong to the old destination. Let the ledger recalculate them.
  const { destination_amount, destination_currency, ...rest } = tx;
  return {
    ...rest,
    source_account_id: source?.id || "",
    destination_account_id: destination?.id || "",
  };
}

export function editReviewTransaction(
  transaction: StatementTransaction,
  field: keyof StatementTransaction,
  value: unknown,
  accounts: ReviewAccount[],
): StatementTransaction {
  if (field === "is_refund" && transaction.type !== "Expense")
    return transaction;
  const next = {
    ...transaction,
    [field]: value,
    ...(field === "type" && value !== "Expense"
      ? { is_refund: false, investment_fee: false }
      : {}),
    ...(field === "subscription_id" ? { subscription_date: null } : {}),
  };
  if (field === "is_refund") {
    if (next.is_refund) next.investment_fee = false;
    return orientExpense(next, accounts);
  }
  if (
    next.is_refund &&
    (field === "source_account_id" || field === "destination_account_id")
  ) {
    const account = accounts.find((a) => a.id === value);
    if (account && !validRefundAccount(account, field)) return transaction;
    delete next.destination_amount;
    delete next.destination_currency;
  }
  return next;
}

export function bulkEditReviewRows(
  rows: StatementRow[],
  selectedIds: Set<string>,
  field: keyof StatementTransaction,
  value: unknown,
  accounts: ReviewAccount[],
) {
  return rows.map((row) => {
    if (!selectedIds.has(row.id)) return row;
    const transaction = editReviewTransaction(
      row.transaction,
      field,
      value,
      accounts,
    );
    return transaction === row.transaction
      ? row
      : { ...row, transaction, errors: [] };
  });
}

export type ReviewOrder = "date" | "account" | "upload-file" | "amount";

export function clearResolvedReviewErrors(
  current: StatementRow[],
  next: StatementRow[],
) {
  const beforeById = new Map(current.map((row) => [row.id, row]));
  return next.map((row) => {
    const before = beforeById.get(row.id);
    const edited =
      before &&
      (JSON.stringify(before.transaction) !== JSON.stringify(row.transaction) ||
        JSON.stringify(before.acknowledged_duplicates) !==
          JSON.stringify(row.acknowledged_duplicates));
    return edited || (before?.selected && !row.selected)
      ? { ...row, errors: [] }
      : row;
  });
}

export function orderReviewRows(
  rows: StatementRow[],
  order: ReviewOrder,
  direction: "asc" | "desc",
  accounts: { id: string; name: string; account_class: string }[],
) {
  const names = new Map(accounts.map((account) => [account.id, account.name]));
  const financialIds = new Set(
    accounts
      .filter((account) =>
        ["asset", "liability"].includes(account.account_class),
      )
      .map((account) => account.id),
  );
  const key = (row: StatementRow) => {
    if (order === "date") return row.transaction.date;
    if (order === "upload-file")
      return row.sources
        .map((source) => source.filename)
        .sort()
        .join(" / ");
    const tx = row.transaction;
    const ids = [tx.source_account_id, tx.destination_account_id].filter((id) =>
      financialIds.has(id),
    );
    return ids
      .map((id) => names.get(id) || id)
      .sort()
      .join(" / ");
  };
  // Incomplete drafts remain sortable while amounts are being edited.
  const amount = (row: StatementRow) => {
    const value = (row.transaction.amount || "").trim();
    return /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$/.test(value) ? value : "0";
  };
  return [...rows].sort((left, right) => {
    const comparison =
      order === "amount"
        ? compareAmounts(amount(left), amount(right))
        : key(left).localeCompare(key(right), undefined, {
            numeric: true,
            sensitivity: "base",
          });
    return (
      (direction === "asc" ? comparison : -comparison) ||
      left.id.localeCompare(right.id)
    );
  });
}

export function approvalRowFailures(
  details:
    | {
        rows?: {
          row_id: string;
          errors?: string[];
          duplicate_ids?: string[];
        }[];
        row_id?: string;
        errors?: string[];
      }
    | undefined,
  message: string,
  submittedIds: string[],
) {
  const failures =
    details?.rows ||
    (details?.row_id
      ? [{ row_id: details.row_id, errors: details.errors }]
      : []);
  return failures.length
    ? failures.map((failure) => ({
        ...failure,
        errors: failure.errors?.length
          ? failure.errors
          : [
              failure.duplicate_ids?.length
                ? "Possible duplicate: confirm whether to import this transaction."
                : message,
            ],
      }))
    : submittedIds.map((row_id) => ({
        row_id,
        errors: [message],
        duplicate_ids: undefined,
      }));
}
