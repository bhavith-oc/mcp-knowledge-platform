/**
 * Uploading documents and watching them ingest.
 */

import { IngestionStatus, IngestionStep, type IngestionJob } from "@/gen/knowledge/v1/ingestion_service_pb";
import { ingestionClient } from "@/lib/client";
import { toDisplayError, type DisplayError } from "@/lib/errors";

export type UploadState =
  | { kind: "idle" }
  | { kind: "uploading"; filename: string }
  | { kind: "done"; job: IngestionJob; filename: string }
  | { kind: "error"; error: DisplayError; filename: string };

/**
 * Media types this build can send.
 *
 * The server checks the bytes regardless, so this is a convenience that stops
 * an obviously-wrong file before a round trip — never the security boundary.
 */
const MEDIA_TYPES: Record<string, string> = {
  md: "text/markdown",
  markdown: "text/markdown",
  txt: "text/plain",
  text: "text/plain",
};

export const ACCEPTED_EXTENSIONS = ".md,.markdown,.txt,.text";

export function mediaTypeFor(filename: string): string {
  const extension = filename.split(".").pop()?.toLowerCase() ?? "";
  return MEDIA_TYPES[extension] ?? "text/plain";
}

export async function uploadDocument(
  knowledgeBaseId: string,
  file: File,
): Promise<UploadState> {
  try {
    const bytes = new Uint8Array(await file.arrayBuffer());

    const response = await ingestionClient.startIngestion({
      knowledgeBaseId,
      // A fresh key per upload attempt. Reusing one deliberately — after a
      // timeout, say — is what makes a retry return the original job instead
      // of starting a second one.
      idempotencyKey: crypto.randomUUID(),
      source: {
        case: "upload",
        value: {
          filename: file.name,
          mediaType: mediaTypeFor(file.name),
          content: bytes,
        },
      },
      metadata: {},
    });

    if (!response.job) {
      return {
        kind: "error",
        filename: file.name,
        error: { message: "The server returned no job.", reason: "EMPTY", requestId: "", retryable: false },
      };
    }
    return { kind: "done", job: response.job, filename: file.name };
  } catch (error) {
    return { kind: "error", error: toDisplayError(error), filename: file.name };
  }
}

export const STEP_LABEL: Record<IngestionStep, string> = {
  [IngestionStep.UNSPECIFIED]: "Unknown",
  [IngestionStep.REGISTER_SOURCE]: "Register source",
  [IngestionStep.FETCH]: "Fetch",
  [IngestionStep.HASH]: "Hash",
  [IngestionStep.DEDUPLICATE]: "Deduplicate",
  [IngestionStep.PARSE]: "Parse",
  [IngestionStep.NORMALIZE]: "Normalize",
  [IngestionStep.CHUNK]: "Chunk",
  [IngestionStep.EMBED]: "Embed",
  [IngestionStep.SPARSE_INDEX]: "Sparse index",
  [IngestionStep.PERSIST_METADATA]: "Persist metadata",
  [IngestionStep.STORE_CONTENT]: "Store content",
  [IngestionStep.UPSERT_VECTORS]: "Index vectors",
  [IngestionStep.VALIDATE_INDEX]: "Validate index",
  [IngestionStep.PUBLISH]: "Publish",
};

export const JOB_STATUS_LABEL: Record<IngestionStatus, string> = {
  [IngestionStatus.UNSPECIFIED]: "Unknown",
  [IngestionStatus.QUEUED]: "Queued",
  [IngestionStatus.RUNNING]: "Running",
  [IngestionStatus.SUCCEEDED]: "Ingested",
  [IngestionStatus.FAILED]: "Failed",
  // Not a failure: the same bytes were already indexed here, so no work was
  // done. Naming it plainly avoids a user reading "skipped" as "went wrong".
  [IngestionStatus.SKIPPED_DUPLICATE]: "Already ingested",
  [IngestionStatus.CANCELLED]: "Cancelled",
};

/** A count a person can read, e.g. "3 chunks · 1.2 KB". */
export function summarize(job: IngestionJob): string {
  const parts: string[] = [];
  for (const step of job.steps) {
    const chunks = step.attributes["chunks_written"] ?? step.attributes["chunks"];
    if (chunks) parts.push(`${chunks} chunk${chunks === "1" ? "" : "s"}`);
    const bytes = step.attributes["bytes"];
    if (bytes) parts.push(`${formatBytes(Number(bytes))}`);
  }
  return [...new Set(parts)].join(" · ");
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  return `${(bytes / 1024).toFixed(1)} KB`;
}
