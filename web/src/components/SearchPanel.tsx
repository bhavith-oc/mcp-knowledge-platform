"use client";

import { useId, useRef, useState } from "react";
import styles from "@/app/specimen.module.css";
import type {
  ScoredChunk,
  StageTrace,
} from "@/gen/knowledge/v1/knowledge_service_pb";
import {
  STAGE_LABEL,
  runSearch,
  scoreFraction,
  segmentWidths,
  type SearchState,
} from "@/lib/search";

const EXAMPLES = [
  "when do deploys happen",
  "who gets paged and how fast",
  "do I need approval to buy software",
];

export function SearchPanel() {
  const [state, setState] = useState<SearchState>({ kind: "idle" });
  const [draft, setDraft] = useState("");
  const inFlight = useRef<AbortController | null>(null);
  const inputId = useId();

  async function ask(query: string) {
    const trimmed = query.trim();
    if (!trimmed) return;

    // One search at a time. Typing a new query while one is running should
    // show the new answer, not whichever response happens to land last.
    inFlight.current?.abort();
    const controller = new AbortController();
    inFlight.current = controller;

    setDraft(trimmed);
    setState({ kind: "searching", query: trimmed });
    const next = await runSearch(trimmed, controller.signal);
    if (!controller.signal.aborted) setState(next);
  }

  return (
    <div className={styles.retrieval}>
      <form
        className={styles.askForm}
        onSubmit={(event) => {
          event.preventDefault();
          void ask(draft);
        }}
      >
        <label htmlFor={inputId} className={styles.askLabel}>
          Query
        </label>
        <input
          id={inputId}
          className={styles.askField}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          placeholder="Ask the corpus a question"
          autoComplete="off"
          spellCheck={false}
        />
        <button
          type="submit"
          className={styles.askButton}
          disabled={state.kind === "searching"}
        >
          {state.kind === "searching" ? "Retrieving" : "Retrieve"}
        </button>
      </form>

      <div className={styles.askExamples}>
        <span className={styles.askExamplesLabel}>Try</span>
        {EXAMPLES.map((example) => (
          <button
            key={example}
            type="button"
            className={styles.askExample}
            onClick={() => void ask(example)}
          >
            {example}
          </button>
        ))}
      </div>

      {state.kind === "searching" && (
        <p className={styles.corpusNote} role="status">
          Embedding the query, then searching {`—`} usually under 50ms.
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

      {state.kind === "ready" && <Outcome state={state} />}
    </div>
  );
}

function Outcome({
  state,
}: {
  state: Extract<SearchState, { kind: "ready" }>;
}) {
  const { outcome } = state;

  if (outcome.results.length === 0) {
    return (
      <div className={styles.retrievalEmpty}>
        <p>Nothing in the corpus matched that closely.</p>
        <p className={styles.corpusNote}>
          Dense retrieval matches meaning, not words, so a question about a
          topic the corpus does not cover returns nothing rather than a weak
          keyword hit. Add a document above and ask again.
        </p>
      </div>
    );
  }

  return (
    <>
      <DimensionLine
        stages={outcome.stages}
        totalMs={outcome.totalMs}
        model={outcome.model}
      />
      <ol className={styles.hits}>
        {outcome.results.map((hit) => (
          <Hit key={hit.chunk?.id ?? hit.rank} hit={hit} />
        ))}
      </ol>
    </>
  );
}

/**
 * The pipeline drawn as a draftsman's dimension line.
 *
 * A dimension line annotates a measured span, subdivided, each subdivision
 * labelled — which is exactly what a retrieval trace is. Segment widths are
 * proportional to real durations, so the geometry carries the data rather than
 * illustrating it.
 */
function DimensionLine({
  stages,
  totalMs,
  model,
}: {
  stages: StageTrace[];
  totalMs: number;
  model: string;
}) {
  if (stages.length === 0) return null;
  const widths = segmentWidths(stages);

  return (
    <figure className={styles.dimension}>
      <figcaption className={styles.dimensionCaption}>
        <span>Pipeline</span>
        <span className={styles.dimensionTotal}>{totalMs}ms</span>
      </figcaption>

      <div className={styles.dimensionLine}>
        {stages.map((stage, index) => (
          <div
            key={stage.stage}
            className={styles.dimensionSegment}
            style={{ width: `${widths[index]}%` }}
          >
            <span className={styles.dimensionMeasure}>
              {Number(stage.durationMs)}ms
            </span>
            <span className={styles.dimensionSpan} aria-hidden />
            <span className={styles.dimensionLabel}>
              {STAGE_LABEL[stage.stage]}
            </span>
            <span className={styles.dimensionCount}>
              {stage.outputCount}
              <span className="sr-only"> candidates out</span>
            </span>
          </div>
        ))}
      </div>

      <p className={styles.dimensionModel}>{model}</p>
    </figure>
  );
}

function Hit({ hit }: { hit: ScoredChunk }) {
  const chunk = hit.chunk;
  if (!chunk) return null;

  const location = chunk.location;
  const fraction = scoreFraction(hit.score);

  return (
    <li className={styles.hit}>
      <div className={styles.hitGauge}>
        <span className={styles.hitScore}>{hit.score.toFixed(3)}</span>
        <span className={styles.hitTrack} aria-hidden>
          <span
            className={styles.hitTick}
            style={{ insetInlineStart: `${fraction * 100}%` }}
          />
        </span>
        <span className="sr-only">cosine similarity</span>
      </div>

      <div className={styles.hitBody}>
        <p className={styles.hitSource}>
          <span className={styles.hitPath}>{location?.path}</span>
          {location?.heading && (
            <span className={styles.hitHeading}>{location.heading}</span>
          )}
          {location && location.startLine > 0 && (
            <span className={styles.hitLines}>
              L{location.startLine}–{location.endLine}
            </span>
          )}
        </p>
        <p className={styles.hitText}>{chunk.text}</p>
      </div>
    </li>
  );
}
