/**
 * ConnectRPC clients, built from the generated service descriptors.
 *
 * There is no handwritten request or response type anywhere in this file. The
 * shapes come from `src/gen`, which comes from `proto/knowledge/v1`, so a
 * schema change that this code does not account for is a compile error rather
 * than a runtime surprise.
 */

import { createClient, type Client } from "@connectrpc/connect";
import { createConnectTransport } from "@connectrpc/connect-web";
import { AdminService } from "@/gen/knowledge/v1/admin_service_pb";
import { IngestionService } from "@/gen/knowledge/v1/ingestion_service_pb";
import { KnowledgeService } from "@/gen/knowledge/v1/knowledge_service_pb";

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

/**
 * Development credential.
 *
 * Phase 12 replaces this with an OIDC access token from a real sign-in. The
 * shape stays: a bearer credential on every request, never a tenant identifier
 * the client chooses.
 */
const DEV_SUBJECT = process.env.NEXT_PUBLIC_DEV_SUBJECT ?? "dev@localhost";

const transport = createConnectTransport({
  baseUrl: API_BASE_URL,

  // JSON rather than binary. Both work — the Python client uses binary — but
  // JSON makes every call readable in browser devtools, which is worth more
  // than the bytes at this scale.
  useBinaryFormat: false,

  interceptors: [
    (next) => async (req) => {
      req.header.set("authorization", `Bearer dev:${DEV_SUBJECT}`);
      return next(req);
    },
  ],
});

export const knowledgeClient: Client<typeof KnowledgeService> = createClient(
  KnowledgeService,
  transport,
);

export const adminClient: Client<typeof AdminService> = createClient(AdminService, transport);

export const ingestionClient: Client<typeof IngestionService> = createClient(
  IngestionService,
  transport,
);
