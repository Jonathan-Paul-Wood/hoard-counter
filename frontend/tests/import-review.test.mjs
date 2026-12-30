import { test } from "node:test";
import assert from "node:assert/strict";
import {
  orderReviewRows,
  approvalRowFailures,
  clearResolvedReviewErrors,
  bulkEditReviewRows,
  editReviewTransaction,
  orientExpense,
} from "../lib/import-review.ts";

const accounts = [
  { id: "a", name: "Alpha", account_class: "asset" },
  { id: "b", name: "Beta", account_class: "asset" },
  { id: "payee", name: "A payee", account_class: "expense" },
  { id: "income", name: "Income", account_class: "income" },
];
const rows = [
  {
    id: "1",
    selected: true,
    transaction: {
      date: "2026-02-01",
      source_account_id: "b",
      destination_account_id: "payee",
    },
    sources: [{ filename: "statement10.pdf" }],
    errors: ["Invalid amount"],
  },
  {
    id: "2",
    selected: true,
    transaction: {
      date: "2026-01-01",
      source_account_id: "income",
      destination_account_id: "a",
    },
    sources: [{ filename: "statement2.pdf" }],
    errors: ["Invalid account"],
  },
];

test("refund toggles retain the chosen financial account and reset conversion fields", () => {
  const purchase = {
    ...rows[0].transaction,
    type: "Expense",
    amount: "12.50",
    destination_amount: "9",
    destination_currency: "EUR",
    investment_fee: true,
  };
  const refund = editReviewTransaction(purchase, "is_refund", true, accounts);
  assert.equal(refund.source_account_id, "payee");
  assert.equal(refund.destination_account_id, "b");
  assert.equal(refund.investment_fee, false);
  assert.equal(refund.destination_amount, undefined);
  assert.equal(refund.destination_currency, undefined);
  assert.equal(refund.amount, "12.50");
  assert.equal(orientExpense(refund, accounts), refund);
  assert.deepEqual(
    orientExpense(
      { ...purchase, investment_fee: false, is_refund: true },
      accounts,
    ),
    refund,
  );
  const changed = editReviewTransaction(
    refund,
    "destination_account_id",
    "a",
    accounts,
  );
  const restored = editReviewTransaction(changed, "is_refund", false, accounts);
  assert.equal(restored.source_account_id, "a");
  assert.equal(restored.destination_account_id, "payee");
  assert.equal(restored.is_refund, false);
});

test("bulk refund changes preserve incoming accounts and skip non-expenses", () => {
  const draft = rows.map((row, i) => ({
    ...row,
    transaction: { ...row.transaction, type: i ? "Income" : "Expense" },
  }));
  const apply = (items) =>
    bulkEditReviewRows(items, new Set(["1", "2"]), "is_refund", true, accounts);
  const updated = apply(draft);
  assert.equal(updated[0].transaction.destination_account_id, "b");
  assert.equal(updated[0].transaction.source_account_id, "payee");
  assert.equal(updated[1].transaction, draft[1].transaction);
  assert.deepEqual(apply(updated), updated);
});

test("bulk edits only target the selected IDs, preserve other drafts, and clear edited errors", () => {
  const original = structuredClone(rows);
  const result = bulkEditReviewRows(
    rows,
    new Set(["1"]),
    "category_id",
    "food",
    accounts,
  );
  assert.equal(result[0].transaction.category_id, "food");
  assert.deepEqual(result[0].errors, []);
  assert.equal(result[0].selected, true);
  assert.equal(result[1], rows[1]);
  assert.deepEqual(rows, original);
  assert.equal(
    bulkEditReviewRows(result, new Set(["1"]), "category_id", null, accounts)[0]
      .transaction.category_id,
    null,
  );
  assert.deepEqual(
    bulkEditReviewRows(rows, new Set(), "notes", "No edits", accounts),
    rows,
  );
});

test("bulk edits reset expense flags when changing type and clear occurrence when replacing subscriptions", () => {
  const draft = [
    {
      ...rows[0],
      transaction: {
        ...rows[0].transaction,
        type: "Expense",
        is_refund: true,
        investment_fee: true,
        subscription_id: "old",
        subscription_date: "2026-02-01",
      },
    },
  ];
  const changed = bulkEditReviewRows(
    draft,
    new Set(["1"]),
    "type",
    "Income",
    accounts,
  )[0].transaction;
  assert.equal(changed.is_refund, false);
  assert.equal(changed.investment_fee, false);
  const subscription = bulkEditReviewRows(
    draft,
    new Set(["1"]),
    "subscription_id",
    "new",
    accounts,
  )[0].transaction;
  assert.equal(subscription.subscription_id, "new");
  assert.equal(subscription.subscription_date, null);
  assert.deepEqual(
    bulkEditReviewRows(draft, new Set(["1"]), "tag_ids", ["tag"], accounts)[0]
      .transaction.tag_ids,
    ["tag"],
  );
});

test("review ordering uses dates, financial account names for income and expenses, and natural file order", () => {
  const original = structuredClone(rows);
  for (const order of ["date", "account", "upload-file"]) {
    assert.deepEqual(
      orderReviewRows(rows, order, "asc", accounts).map((row) => row.id),
      ["2", "1"],
    );
    assert.deepEqual(
      orderReviewRows(rows, order, "desc", accounts).map((row) => row.id),
      ["1", "2"],
    );
  }
  assert.deepEqual(rows, original);
});

test("review amount ordering preserves decimal precision and handles incomplete drafts", () => {
  const drafts = [
    "9007199254740993.02",
    "1.2",
    "1.11",
    "9007199254740993.01",
    "",
    "invalid",
  ].map((amount, index) => ({
    ...rows[0],
    id: String(index),
    transaction: { ...rows[0].transaction, amount },
  }));
  assert.deepEqual(
    orderReviewRows(drafts, "amount", "asc", accounts).map((row) => row.id),
    ["4", "5", "2", "1", "3", "0"],
  );
  assert.deepEqual(
    orderReviewRows(drafts, "amount", "desc", accounts).map((row) => row.id),
    ["0", "3", "1", "2", "4", "5"],
  );
});

test("approval errors identify all failed rows, duplicate conflicts, single-row errors, and request failures", () => {
  assert.deepEqual(
    approvalRowFailures(
      {
        rows: [
          { row_id: "1", errors: ["Invalid amount"] },
          { row_id: "2", errors: ["Invalid date"] },
        ],
      },
      "Failed",
      ["1", "2"],
    ).map((row) => row.errors),
    [["Invalid amount"], ["Invalid date"]],
  );
  assert.deepEqual(
    approvalRowFailures({ row_id: "2", errors: ["Changed"] }, "Failed", [
      "1",
      "2",
    ])[0],
    { row_id: "2", errors: ["Changed"] },
  );
  const duplicate = approvalRowFailures(
    { rows: [{ row_id: "1", duplicate_ids: ["saved"] }] },
    "Failed",
    ["1"],
  )[0];
  assert.deepEqual(duplicate.duplicate_ids, ["saved"]);
  assert.match(duplicate.errors[0], /duplicate/);
  assert.deepEqual(
    approvalRowFailures(undefined, "Network interrupted", ["1", "2"]).map(
      (row) => row.errors,
    ),
    [["Network interrupted"], ["Network interrupted"]],
  );
});

test("editing or deselecting a row clears only that row's errors", () => {
  for (const change of [
    { selected: false },
    { transaction: { ...rows[0].transaction, description: "Corrected" } },
    { transaction: { ...rows[0].transaction, tag_ids: ["tag"] } },
    { acknowledged_duplicates: ["saved"] },
  ]) {
    const updated = clearResolvedReviewErrors(rows, [
      { ...rows[0], ...change },
      rows[1],
    ]);
    assert.deepEqual(updated[0].errors, []);
    assert.deepEqual(updated[1].errors, ["Invalid account"]);
    assert.deepEqual(rows[0].errors, ["Invalid amount"]);
  }
  assert.deepEqual(
    clearResolvedReviewErrors(rows, [...rows].reverse()).map(
      (row) => row.errors,
    ),
    [["Invalid account"], ["Invalid amount"]],
  );
});
