/**
 * Backend health, over the generated AdminService client.
 *
 * Phase 0 fetched `/readyz` with a handwritten `fetch` and a handwritten
 * response interface. Both are gone: the shape now comes from
 * `knowledge.v1.GetSystemHealthResponse`, so a change to that message is a
 * compile error here rather than a field that silently reads `undefined`.
 *
 * `GetSystemHealth` requires the administrator role, unlike the unauthenticated
 * `/readyz` probe. A load balancer asks a yes-or-no question; this names every
 * dependency and its latency, which is operational detail a tenant member has
 * no reason to see.
 */

import { ServingStatus, type GetSystemHealthResponse } from "@/gen/knowledge/v1/admin_service_pb";
import { adminClient } from "@/lib/client";
import { toDisplayError, type DisplayError } from "@/lib/errors";

export type HealthState =
  | { kind: "loading" }
  | { kind: "ready"; health: GetSystemHealthResponse }
  | { kind: "error"; error: DisplayError };

export async function fetchSystemHealth(signal?: AbortSignal): Promise<HealthState> {
  try {
    const health = await adminClient.getSystemHealth({}, { signal });
    return { kind: "ready", health };
  } catch (error) {
    // An unreachable backend is a normal state during development, not an
    // exception. It renders as a panel so the rest of the page stays usable.
    return { kind: "error", error: toDisplayError(error) };
  }
}

export const SERVING_STATUS_LABEL: Record<ServingStatus, string> = {
  [ServingStatus.UNSPECIFIED]: "Unknown",
  [ServingStatus.HEALTHY]: "Ready",
  [ServingStatus.DEGRADED]: "Degraded",
  [ServingStatus.UNHEALTHY]: "Not ready",
};
