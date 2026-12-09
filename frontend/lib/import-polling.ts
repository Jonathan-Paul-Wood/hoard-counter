import type { ImportJob } from "./generated";

export function hasActiveImportJobs(jobs: ImportJob[]) {
  return jobs.some((job) =>
    ["processing", "delayed", "ack_pending"].includes(job.state),
  );
}

export type ReviewSummary = { pending_count: number; jobs: ImportJob[] };

export function hasNewImportResults(
  previous: ReviewSummary,
  next: ReviewSummary,
) {
  if (next.pending_count > previous.pending_count) return true;
  // A file can finish while other files in the same job are still processing.
  const before = new Map(previous.jobs.map((job) => [job.id, job]));
  return (
    next.pending_count > 0 &&
    next.jobs.some((job) => {
      const old = before.get(job.id);
      return (
        (["ack_pending", "completed"].includes(job.state) &&
          !["ack_pending", "completed"].includes(old?.state || "")) ||
        job.files.some(
          (file) =>
            file.state === "succeeded" &&
            !old?.files.some(
              (prior) =>
                prior.run_id === file.run_id && prior.state === "succeeded",
            ),
        )
      );
    })
  );
}
