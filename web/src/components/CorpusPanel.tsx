"use client";

import { useCallback, useEffect, useState } from "react";
import styles from "@/app/specimen.module.css";
import { DocumentStatus } from "@/gen/knowledge/v1/common_pb";
import { DOCUMENT_STATUS_LABEL, fetchCorpus, type CorpusState } from "@/lib/corpus";
import { IngestPanel } from "@/components/IngestPanel";

const STATUS_CLASS: Partial<Record<DocumentStatus, string>> = {
  [DocumentStatus.READY]: styles.statusReady ?? "",
  [DocumentStatus.FAILED]: styles.statusFailed ?? "",
};

export function CorpusPanel() {
  const [state, setState] = useState<CorpusState>({ kind: "loading" });

  // Bumped after an ingestion so the effect re-runs and the list reflects the
  // new document. Simpler than threading a refetch function through, and it
  // reuses the same cancellation path as the initial load.
  const [revision, setRevision] = useState(0);
  const refresh = useCallback(() => setRevision((n) => n + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    void fetchCorpus(controller.signal).then((next) => {
      if (!controller.signal.aborted) setState(next);
    });
    return () => controller.abort();
  }, [revision]);

  if (state.kind === "loading") {
    return <p className={styles.corpusNote}>Loading from KnowledgeService…</p>;
  }

  if (state.kind === "error") {
    return (
      <div className={styles.corpusError}>
        <p className={styles.corpusErrorMessage}>{state.error.message}</p>
        <p className={styles.corpusErrorMeta}>
          <span className={styles.corpusReason}>{state.error.reason}</span>
          {state.error.requestId && <> · request {state.error.requestId}</>}
        </p>
      </div>
    );
  }

  const { knowledgeBases, documents } = state.corpus;

  if (knowledgeBases.length === 0) {
    // An empty screen is an invitation to act, not a shrug.
    return (
      <div className={styles.corpusEmpty}>
        <p>No knowledge bases yet.</p>
        <p className={styles.corpusNote}>
          Run <code>make bootstrap</code> to seed an organization and a knowledge base.
        </p>
      </div>
    );
  }

  return (
    <div className={styles.corpus}>
      {knowledgeBases.map((base) => {
        const owned = documents.filter((d) => d.knowledgeBaseId === base.id);
        return (
          <article key={base.id} className={styles.corpusBase}>
            <h3 className={styles.corpusBaseName}>
              {base.displayName}
              <span className={styles.corpusSlug}>{base.slug}</span>
            </h3>

            {base.description && <p className={styles.corpusDescription}>{base.description}</p>}

            <IngestPanel knowledgeBaseId={base.id} onIngested={refresh} />

            {owned.length === 0 ? (
              <p className={styles.corpusNote}>No documents yet.</p>
            ) : (
              <ul className={styles.corpusDocuments}>
                {owned.map((document) => (
                  <li key={document.id} className={styles.corpusDocument}>
                    <span className={styles.corpusDocumentName}>
                      {/* The title comes from the document's own first heading,
                          parsed during ingestion. The path is the fallback and
                          the disambiguator when two documents share a title. */}
                      {document.title || document.path}
                      {document.title && (
                        <span className={styles.corpusDocumentPath}>{document.path}</span>
                      )}
                    </span>
                    <span
                      className={`${styles.corpusStatus} ${STATUS_CLASS[document.status] ?? ""}`}
                    >
                      {DOCUMENT_STATUS_LABEL[document.status]}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </article>
        );
      })}
    </div>
  );
}
