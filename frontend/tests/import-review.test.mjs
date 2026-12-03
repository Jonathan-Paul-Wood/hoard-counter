import { test } from "node:test";
import assert from "node:assert/strict";
import {
  orderReviewRows,
  approvalRowFailures,
  clearResolvedReviewErrors,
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
