# ADR-013: Structured error details as Protobuf messages

**Status:** Accepted · **Date:** 2026-08-28

## Context

`knowledge.v1.ErrorInfo` was defined in Phase 0: a stable `reason`, a
display-safe `message`, a `request_id`, per-field violations, and a retry hint.
Nothing sent it.

The Phase 0 mapping did this:

```python
error = ConnectError(_CODE_MAP[exc.code], exc.message)
error.metadata = _error_metadata(exc, request_id)
return error
```

`ConnectError` has no `metadata` attribute. Python accepted the assignment
because the class has no `__slots__`, and the value was never serialized. Every
structured detail was silently dropped, and no test noticed because no test had
yet made a real RPC call.

## Decision

**Carry structured error detail as a `knowledge.v1.ErrorInfo` message in the
Connect error's `details`.**

```python
return ConnectError(
    _CODE_MAP[exc.code],
    exc.message,
    details=[_error_info(exc, request_id)],
)
```

Connect packs each detail into a `google.protobuf.Any` and serializes it
alongside the code and message. Clients decode by schema:

```ts
const [info] = error.findDetails(ErrorInfoSchema);
```

## Why this rather than headers or a JSON body

**Response headers** are what the original code was reaching for. They work, but
they are untyped strings, they are invisible to a gRPC client reading trailers,
and encoding a repeated `FieldViolation` into them means inventing a
serialization nobody else implements.

**A JSON error body** would not survive the binary protocol, and would mean the
error shape is defined in two places.

**Protobuf details** are part of the Connect and gRPC specifications, so both
protocols carry them. The shape comes from the same schema as everything else,
so a change to `ErrorInfo` regenerates both clients.

`findDetails` also ignores detail types it does not recognize, which means the
server can add a second detail type later without breaking a deployed client.

## What clients get

```json
{
  "code": "not_found",
  "message": "That document does not exist.",
  "details": [{
    "type": "knowledge.v1.ErrorInfo",
    "value": "...",
    "debug": {
      "code": "ERROR_CODE_NOT_FOUND",
      "reason": "NOT_FOUND",
      "message": "That document does not exist.",
      "requestId": "contract-test-1"
    }
  }]
}
```

Three fields doing three jobs:

- **`code`** — the class of failure, for control flow
- **`reason`** — a stable, greppable string clients may branch on. Part of the
  contract; changing one is a breaking change
- **`request_id`** — ties the error to the response header, the server logs and,
  from Phase 13, the trace

The request id is what makes an opaque `INTERNAL` actionable: a user quotes it,
an operator greps for it.

## What clients do not get

Unexpected exceptions produce a generic message and an `ErrorInfo` carrying only
`INTERNAL` and the request id. No traceback, no dependency message, no field
name from an internal structure.

`test_no_response_body_leaks_a_traceback` asserts this across several failing
calls, checking for `Traceback`, `File "/`, `psycopg` and `postgresql://`.

## Consequences

**Accepted:**

- Reading an error takes a decode step rather than a header lookup. The
  generated clients provide it.
- `ErrorInfo` is now on the wire, so it is subject to the schema-evolution rules
  in [ADR-001](ADR-001-protobuf-connectrpc.md) like any other message.

**Gained:**

- Field violations reach clients, so a form can highlight the offending input
  rather than showing one message for the whole request.
- Retry policy is transmitted rather than inferred.
- Both protocols and both generated clients carry the same detail.

**The lesson worth keeping:** the original bug was invisible because assigning
an unknown attribute to a Python object is legal. A test that made one real RPC
call would have caught it immediately, and Phase 2 added exactly that.
