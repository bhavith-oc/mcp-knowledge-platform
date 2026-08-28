# ADR-001: Protobuf and ConnectRPC as the application contract

**Status:** Accepted · **Date:** 2026-08-27

## Context

Three consumers need the same knowledge service: a web app, programmatic
clients, and AI agents over MCP. Without a shared schema, each would carry its
own hand-written request and response types, and those copies drift. The drift
is not loud — it shows up as a field a client stopped sending, or a status the
server started returning that nobody handles.

We also want a compiler to catch incompatible API changes before deployment, not
a customer.

## Decision

**Protocol Buffers are the single source of truth for application APIs.** Buf
handles formatting, linting, breaking-change detection and code generation.
**ConnectRPC** is the transport.

Versioned package: `knowledge.v1`. Generated clients for TypeScript and Python
are committed and regenerated in CI to prove they have not drifted.

## Alternatives considered

**REST plus OpenAPI.** OpenAPI describes an API that already exists; it is
generally written after the handlers, so it documents rather than constrains.
Breaking-change detection tooling is weaker, and code generators produce
markedly less idiomatic output.

**gRPC alone.** gRPC requires HTTP/2 end to end and is not directly callable
from a browser. It needs grpc-web plus a proxy such as Envoy — an extra
component in the path for something Connect does natively.

**tRPC.** Excellent when both ends are TypeScript. Our server is Python, so it
does not apply.

**GraphQL.** See [ADR-002](ADR-002-no-graphql-initially.md).

## Why ConnectRPC specifically

- It speaks three protocols on one endpoint: its own Connect protocol, gRPC, and
  gRPC-Web. A browser calls it directly; a gRPC client also works.
- A unary Connect call is an ordinary HTTP POST with a JSON or binary body, so
  `curl` and browser devtools work without special tooling.
- Routes derive from the schema: `/<package>.<Service>/<Method>`. There is no
  route table to keep in sync — the web app's specimen sheet renders these paths
  by reading the descriptor.
- Server streaming is native, which `Ask` needs so a user sees tokens as they
  are generated.

## Consequences

**Accepted:**

- A build step is required. Editing a `.proto` without running
  `make proto-generate` fails CI with the exact diff.
- Contributors must learn Protobuf's evolution rules, particularly that field
  numbers are the wire format.
- Debugging binary payloads needs tooling — mitigated by Connect's JSON mode.

**Gained:**

- One definition, three consumers, no hand-written DTOs.
- `buf breaking` refuses a renumbered or retyped field before it ships.
- The contract is reviewable in a pull request as a small, readable diff.

## Field numbers, and why they are never reused

A Protobuf message on the wire is a sequence of `(field_number, wire_type,
value)` tuples. **Names do not appear.** Consequences:

- Renaming a field is compatible. Only generated code changes.
- Changing a field's number is **not**. An old peer decodes the new number as an
  unknown field and finds the old number missing — silently, with no error.
- Reusing a deleted field's number is worse: old peers decode new data using the
  old field's type. `int32` bytes read as a `string` produce garbage rather than
  a parse failure.

Therefore a deleted field's number goes into a `reserved` declaration, which
makes reuse a compile error. `tests/contract/test_proto_contract.py` pins the
numbers clients already generate against.
