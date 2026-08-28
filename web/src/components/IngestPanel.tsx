"use client";

import { useId, useRef, useState } from "react";
import styles from "@/app/specimen.module.css";
import { IngestionStatus } from "@/gen/knowledge/v1/ingestion_service_pb";
import {
  ACCEPTED_EXTENSIONS,
  JOB_STATUS_LABEL,
  STEP_LABEL,
  summarize,
  uploadDocument,
  type UploadState,
} from "@/lib/ingestion";

const OUTCOME_CLASS: Partial<Record<IngestionStatus, string>> = {
  [IngestionStatus.SUCCEEDED]: styles.statusReady ?? "",
  [IngestionStatus.SKIPPED_DUPLICATE]: styles.statusDuplicate ?? "",
  [IngestionStatus.FAILED]: styles.statusFailed ?? "",
};

export function IngestPanel({
  knowledgeBaseId,
  onIngested,
}: {
  knowledgeBaseId: string;
  onIngested: () => void;
}) {
  const [state, setState] = useState<UploadState>({ kind: "idle" });
  const inputId = useId();
  const input = useRef<HTMLInputElement>(null);

  async function handleFile(file: File) {
    setState({ kind: "uploading", filename: file.name });
    const next = await uploadDocument(knowledgeBaseId, file);
    setState(next);

    // Refresh the corpus whether the upload succeeded or was a duplicate: both
    // mean the document is present.
    if (next.kind === "done") onIngested();

    // Clear the input so selecting the same file twice fires a change event.
    if (input.current) input.current.value = "";
  }

  return (
    <div className={styles.ingest}>
      <div className={styles.ingestControl}>
        <label htmlFor={inputId} className={styles.ingestButton}>
          {state.kind === "uploading" ? "Ingesting…" : "Add a document"}
        </label>
        <input
          ref={input}
          id={inputId}
          type="file"
          className="sr-only"
          accept={ACCEPTED_EXTENSIONS}
          disabled={state.kind === "uploading"}
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) void handleFile(file);
          }}
        />
        <span className={styles.ingestHint}>Markdown or plain text, up to 32 MB</span>
      </div>

      {state.kind === "uploading" && (
        <p className={styles.corpusNote} role="status">
          Ingesting {state.filename}…
        </p>
      )}

      {state.kind === "error" && (
        <div className={styles.corpusError} role="alert">
          <p className={styles.corpusErrorMessage}>{state.error.message}</p>
          <p className={styles.corpusErrorMeta}>
            <span className={styles.corpusReason}>{state.error.reason}</span>
            {state.error.requestId && <> · request {state.error.requestId}</>}
          </p>
        </div>
      )}

      {state.kind === "done" && <JobProgress state={state} />}
    </div>
  );
}

function JobProgress({ state }: { state: Extract<UploadState, { kind: "done" }> }) {
  const { job, filename } = state;
  const summary = summarize(job);

  return (
    <div className={styles.job}>
      <div className={styles.jobHead}>
        <span className={styles.jobName}>{filename}</span>
        <span className={`${styles.jobStatus} ${OUTCOME_CLASS[job.status] ?? ""}`}>
          {JOB_STATUS_LABEL[job.status]}
        </span>
      </div>

      {summary && <p className={styles.jobSummary}>{summary}</p>}

      {job.failureReason && <p className={styles.jobFailure}>{job.failureReason}</p>}

      {/* The workflow steps the contract names, with the counters each recorded.
          This is what makes a failure legible: it names the step that stopped. */}
      <ol className={styles.jobSteps}>
        {job.steps.map((step) => (
          <li key={step.step} className={styles.jobStep}>
            <span
              className={`${styles.jobStepDot} ${
                step.status === IngestionStatus.FAILED ? styles.dotDown : ""
              }`}
              aria-hidden
            />
            <span className={styles.jobStepName}>{STEP_LABEL[step.step]}</span>
            <span className={styles.jobStepMeta}>
              {step.attributes["duration_ms"] && `${step.attributes["duration_ms"]}ms`}
            </span>
          </li>
        ))}
      </ol>
    </div>
  );
}
