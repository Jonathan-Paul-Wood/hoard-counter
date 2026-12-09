import { test } from "node:test";
import assert from "node:assert/strict";
import {
  hasActiveImportJobs,
  hasNewImportResults,
} from "../lib/import-polling.ts";

const job = (state, fileState = "running") => ({
  id: "job",
  state,
  files: [{ run_id: "file", state: fileState }],
});
const summary = (pending_count, ...jobs) => ({ pending_count, jobs });

test("poll summary only while processing, delayed, or acknowledging jobs", () => {
  for (const state of ["processing", "delayed", "ack_pending"])
    assert.equal(hasActiveImportJobs([job(state)]), true);
  for (const state of ["completed", "failed", "cancelled"])
    assert.equal(hasActiveImportJobs([job(state)]), false);
  assert.equal(hasActiveImportJobs([]), false);
});

test("progress alone does not fetch drafts; available results do", () => {
  const before = summary(2, job("processing"));
  assert.equal(
    hasNewImportResults(before, summary(2, job("processing"))),
    false,
  );
  assert.equal(
    hasNewImportResults(before, summary(3, job("processing"))),
    true,
  );
  assert.equal(
    hasNewImportResults(before, summary(2, job("processing", "succeeded"))),
    true,
  );
  assert.equal(
    hasNewImportResults(before, summary(2, job("ack_pending", "succeeded"))),
    true,
  );
  assert.equal(
    hasNewImportResults(before, summary(0, job("completed", "succeeded"))),
    false,
  );
  const done = summary(2, job("completed", "succeeded"));
  assert.equal(hasNewImportResults(done, done), false);
  assert.equal(
    hasNewImportResults(summary(2, job("ack_pending", "succeeded")), done),
    false,
  );
});
