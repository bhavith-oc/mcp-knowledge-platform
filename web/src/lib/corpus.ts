/**
 * Knowledge bases and their documents, over the generated KnowledgeService client.
 */

import type { Document, KnowledgeBase } from "@/gen/knowledge/v1/common_pb";
import { DocumentStatus } from "@/gen/knowledge/v1/common_pb";
import { knowledgeClient } from "@/lib/client";
import { toDisplayError, type DisplayError } from "@/lib/errors";

export interface Corpus {
  knowledgeBases: KnowledgeBase[];
  documents: Document[];
}

export type CorpusState =
  | { kind: "loading" }
  | { kind: "ready"; corpus: Corpus }
  | { kind: "error"; error: DisplayError };

export async function fetchCorpus(signal?: AbortSignal): Promise<CorpusState> {
  try {
    // Two independent reads, issued together. Sequencing them would double the
    // latency for no benefit: neither depends on the other.
    const [bases, documents] = await Promise.all([
      knowledgeClient.listKnowledgeBases({ page: { pageSize: 25 } }, { signal }),
      knowledgeClient.listDocuments({ page: { pageSize: 25 } }, { signal }),
    ]);

    return {
      kind: "ready",
      corpus: {
        knowledgeBases: bases.knowledgeBases,
        documents: documents.documents,
      },
    };
  } catch (error) {
    return { kind: "error", error: toDisplayError(error) };
  }
}

export const DOCUMENT_STATUS_LABEL: Record<DocumentStatus, string> = {
  [DocumentStatus.UNSPECIFIED]: "Unknown",
  [DocumentStatus.PENDING]: "Pending",
  [DocumentStatus.PARSING]: "Parsing",
  [DocumentStatus.EMBEDDING]: "Embedding",
  [DocumentStatus.INDEXING]: "Indexing",
  [DocumentStatus.READY]: "Ready",
  [DocumentStatus.FAILED]: "Failed",
  [DocumentStatus.DELETED]: "Deleted",
};

/** Only READY documents are retrievable; every earlier state is invisible to search. */
export function isRetrievable(document: Document): boolean {
  return document.status === DocumentStatus.READY;
}
