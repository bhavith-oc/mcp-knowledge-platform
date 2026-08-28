/**
 * Turning a Connect error into something a person can act on.
 *
 * The server sends a `knowledge.v1.ErrorInfo` in the error's details: a stable
 * `reason`, a display-safe `message`, and the `request_id` that correlates it
 * with the server's logs. Surfacing the request id is the difference between
 * "it broke" and a support request someone can actually trace.
 */

import { ConnectError, Code } from "@connectrpc/connect";
import { ErrorInfoSchema, type ErrorInfo } from "@/gen/knowledge/v1/error_pb";

export interface DisplayError {
  message: string;
  /** Stable, machine-readable. Safe to branch on; it is part of the contract. */
  reason: string;
  requestId: string;
  /** True when retrying unchanged could plausibly succeed. */
  retryable: boolean;
}

/** Codes where the same request may succeed later without any change. */
const RETRYABLE = new Set<Code>([Code.Unavailable, Code.DeadlineExceeded, Code.ResourceExhausted]);

/**
 * Messages for failures that never reach a handler, so carry no ErrorInfo.
 *
 * connect-web wraps a network failure in a ConnectError whose message is
 * whatever the browser said — "Failed to fetch", "NetworkError when attempting
 * to fetch resource" — which differs per browser, is not written for a person,
 * and tells them nothing they can act on.
 */
const TRANSPORT_MESSAGE: Partial<Record<Code, string>> = {
  [Code.Unknown]: "Could not reach the service. Is the backend running?",
  [Code.Unavailable]: "The service is temporarily unavailable.",
  [Code.DeadlineExceeded]: "The request took too long and was cancelled.",
  [Code.Unauthenticated]: "You are not signed in.",
};

export function toDisplayError(error: unknown): DisplayError {
  if (!(error instanceof ConnectError)) {
    // A bug in this file, or something thrown that is not an error at all.
    return {
      message: "Something went wrong.",
      reason: "UNKNOWN",
      requestId: "",
      retryable: false,
    };
  }

  const info = findErrorInfo(error);

  // Prefer the server's message: it was written to be read, and is guaranteed
  // free of internals. Fall back to a written message for the code, and only
  // then to the raw text.
  const message = info?.message || TRANSPORT_MESSAGE[error.code] || "The request failed.";

  return {
    message,
    reason: info?.reason || Code[error.code].toUpperCase(),
    requestId: info?.requestId ?? "",
    retryable: RETRYABLE.has(error.code) || (info?.retryAfterMs ?? 0) > 0,
  };
}

function findErrorInfo(error: ConnectError): ErrorInfo | undefined {
  // `findDetails` decodes only the details matching this schema and ignores
  // any others, so a detail type added server-side later cannot break this.
  const [info] = error.findDetails(ErrorInfoSchema);
  return info;
}

export function isNotFound(error: unknown): boolean {
  return error instanceof ConnectError && error.code === Code.NotFound;
}

export function isUnimplemented(error: unknown): boolean {
  return error instanceof ConnectError && error.code === Code.Unimplemented;
}
