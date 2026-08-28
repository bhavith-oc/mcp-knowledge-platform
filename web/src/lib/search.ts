/**
 * Dense retrieval over the generated KnowledgeService client.
 */

import type {
  ScoredChunk,
  StageTrace,
} from "@/gen/knowledge/v1/knowledge_service_pb";
import {
  RetrievalMode,
  RetrievalStage,
} from "@/gen/knowledge/v1/knowledge_service_pb";
import { knowledgeClient } from "@/lib/client";
import { toDisplayError, type DisplayError } from "@/lib/errors";

export interface SearchOutcome {
  retrievalId: string;
  results: ScoredChunk[];
  stages: StageTrace[];
  totalMs: number;
  model: string;
}

export type SearchState =
  | { kind: "idle" }
  | { kind: "searching"; query: string }
  | { kind: "ready"; query: string; outcome: SearchOutcome }
  | { kind: "error"; query: string; error: DisplayError };

export async function runSearch(
  query: string,
  signal?: AbortSignal,
): Promise<SearchState> {
  try {
    const response = await knowledgeClient.search(
      {
        query,
        limit: 5,
        mode: RetrievalMode.DENSE,
        // The trace is what makes the result explainable rather than magic.
        // It is gated server-side by the reader role, so asking for it is not
        // the same as being allowed it.
        includeTrace: true,
      },
      { signal },
    );

    return {
      kind: "ready",
      query,
      outcome: {
        retrievalId: response.retrievalId,
        results: response.results,
        stages: response.trace?.stages ?? [],
        totalMs: Number(response.trace?.totalDurationMs ?? 0n),
        model: response.trace?.embeddingModel ?? "",
      },
    };
  } catch (error) {
    return { kind: "error", query, error: toDisplayError(error) };
  }
}

export const STAGE_LABEL: Record<RetrievalStage, string> = {
  [RetrievalStage.UNSPECIFIED]: "Unknown",
  [RetrievalStage.NORMALIZE]: "Normalize",
  [RetrievalStage.EMBED]: "Embed",
  [RetrievalStage.DENSE_SEARCH]: "Search",
  [RetrievalStage.SPARSE_SEARCH]: "Lexical",
  [RetrievalStage.FUSION]: "Fuse",
  [RetrievalStage.RERANK]: "Rerank",
  [RetrievalStage.POLICY_FILTER]: "Filter",
  [RetrievalStage.CONTEXT_BUILD]: "Context",
  [RetrievalStage.GENERATE]: "Generate",
};

/**
 * Segment widths for the dimension line, proportional to real durations.
 *
 * A floor of 8% keeps a sub-millisecond stage visible: a stage that ran is
 * part of the pipeline whether or not it was slow, and a zero-width segment
 * would read as a stage that never happened.
 */
export function segmentWidths(stages: StageTrace[]): number[] {
  const durations = stages.map((s) => Math.max(Number(s.durationMs), 0));
  const total = durations.reduce((sum, d) => sum + d, 0);
  if (total === 0)
    return durations.map(() => 100 / Math.max(durations.length, 1));

  const floor = 8;
  const raw = durations.map((d) => (d / total) * 100);
  const lifted = raw.map((share) => Math.max(share, floor));
  const scale = 100 / lifted.reduce((sum, share) => sum + share, 0);
  return lifted.map((share) => share * scale);
}

/** Cosine similarity is bounded in [0, 1] for these vectors, so it renders directly. */
export function scoreFraction(score: number): number {
  return Math.max(0, Math.min(1, score));
}
