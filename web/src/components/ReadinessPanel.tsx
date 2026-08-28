"use client";

import { useEffect, useState } from "react";
import styles from "@/app/specimen.module.css";
import { ServingStatus } from "@/gen/knowledge/v1/admin_service_pb";
import { fetchSystemHealth, SERVING_STATUS_LABEL, type HealthState } from "@/lib/health";

const POLL_INTERVAL_MS = 5000;

const STAMP_CLASS: Record<ServingStatus, string> = {
  [ServingStatus.HEALTHY]: styles.stampReady ?? "",
  [ServingStatus.DEGRADED]: styles.stampDegraded ?? "",
  [ServingStatus.UNHEALTHY]: "",
  [ServingStatus.UNSPECIFIED]: "",
};

const DOT_CLASS: Record<ServingStatus, string> = {
  [ServingStatus.HEALTHY]: "",
  [ServingStatus.DEGRADED]: styles.dotDegraded ?? "",
  [ServingStatus.UNHEALTHY]: styles.dotDown ?? "",
  [ServingStatus.UNSPECIFIED]: styles.dotDown ?? "",
};

function Stamp({ label, className }: { label: string; className: string }) {
  return (
    <span className={`${styles.stamp} ${className}`}>
      {label}
      <span className={styles.stampSub}>knowledge.v1</span>
    </span>
  );
}

export function ReadinessPanel() {
  const [state, setState] = useState<HealthState>({ kind: "loading" });

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;

    // Chained after completion rather than on an interval, so a slow backend
    // cannot accumulate overlapping in-flight requests.
    const poll = async () => {
      const next = await fetchSystemHealth(controller.signal);
      if (controller.signal.aborted) return;
      setState(next);
      timer = setTimeout(poll, POLL_INTERVAL_MS);
    };

    void poll();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, []);

  const label =
    state.kind === "ready"
      ? SERVING_STATUS_LABEL[state.health.status]
      : state.kind === "error"
        ? "No backend"
        : "Checking";

  const stampClass = state.kind === "ready" ? (STAMP_CLASS[state.health.status] ?? "") : "";

  return (
    <div className={styles.readiness}>
      <div className={styles.readinessHead}>
        <span className={styles.eyebrow}>Readiness</span>
        <Stamp label={label} className={stampClass} />
      </div>

      {/* Announced to screen readers without moving focus or shifting layout. */}
      <p className="sr-only" role="status">
        Backend status: {label}
      </p>

      {state.kind === "ready" && state.health.dependencies.length > 0 ? (
        <ul className={styles.readinessList}>
          {state.health.dependencies.map((dependency) => (
            <li key={dependency.name} className={styles.dependency}>
              <span
                className={`${styles.dot} ${DOT_CLASS[dependency.status] ?? ""}`}
                aria-hidden
              />
              <span className={styles.dependencyName}>{dependency.name}</span>
              <span className={styles.dependencyDetail}>{dependency.detail}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p className={styles.readinessEmpty}>
          {state.kind === "error" ? state.error.message : "Contacting AdminService…"}
        </p>
      )}

      {state.kind === "error" && state.error.requestId && (
        <p className={styles.requestId}>request {state.error.requestId}</p>
      )}
    </div>
  );
}
