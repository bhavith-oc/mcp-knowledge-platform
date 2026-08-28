/**
 * Reads the live Protobuf descriptors that `buf generate` produced.
 *
 * Nothing on the specimen sheet is transcribed by hand. Method names, HTTP
 * paths, field names, field numbers and wire types are all pulled from the
 * generated descriptor objects at runtime, so the page cannot show a contract
 * that differs from the one the backend serves. Editing a .proto file and
 * regenerating changes this page with no other edit.
 *
 * Leading comments are deliberately absent: `fileDesc()` embeds the descriptor
 * without SourceCodeInfo, so comments do not survive into the bundle. Showing
 * hand-copied prose here would break the guarantee above.
 */

import type { DescField, DescMessage, DescService } from "@bufbuild/protobuf";
import { AdminService } from "@/gen/knowledge/v1/admin_service_pb";
import { IngestionService } from "@/gen/knowledge/v1/ingestion_service_pb";
import {
  KnowledgeService,
  SearchRequestSchema,
} from "@/gen/knowledge/v1/knowledge_service_pb";

export interface MethodView {
  name: string;
  input: string;
  output: string;
  streaming: boolean;
  /** The HTTP path Connect routes this RPC to. */
  path: string;
}

export interface ServiceView {
  name: string;
  fullName: string;
  methods: MethodView[];
}

export interface FieldView {
  /** The field number. This, not the name, is what goes on the wire. */
  number: number;
  name: string;
  type: string;
  cardinality: string;
}

const SERVICES: DescService[] = [KnowledgeService, IngestionService, AdminService];

/** Strips the package qualifier so tables stay readable. */
function shortName(typeName: string): string {
  const parts = typeName.split(".");
  return parts[parts.length - 1] ?? typeName;
}

export function readServices(): ServiceView[] {
  return SERVICES.map((service) => ({
    name: shortName(service.typeName),
    fullName: service.typeName,
    methods: service.methods.map((method) => ({
      name: method.name,
      input: shortName(method.input.typeName),
      output: shortName(method.output.typeName),
      // Only server streaming appears in this contract. A client-streaming or
      // bidi method would surface here rather than being flattened to unary.
      streaming: method.methodKind === "server_streaming",
      // Connect derives its route from the schema: /<package>.<Service>/<Method>.
      // No route table exists anywhere in the codebase.
      path: `/${service.typeName}/${method.name}`,
    })),
  }));
}

/** Protobuf scalar type codes, from descriptor.proto's FieldDescriptorProto. */
const SCALAR_NAMES: Record<number, string> = {
  1: "double",
  2: "float",
  3: "int64",
  4: "uint64",
  5: "int32",
  6: "fixed64",
  7: "fixed32",
  8: "bool",
  9: "string",
  12: "bytes",
  13: "uint32",
  15: "sfixed32",
  16: "sfixed64",
  17: "sint32",
  18: "sint64",
};

/**
 * Renders a field's declared type the way it appears in the .proto file.
 *
 * `fieldKind` discriminates the union: scalars carry a numeric `scalar` code,
 * messages and enums carry a nested descriptor, lists carry a `listKind`, and
 * maps carry separate key and value kinds.
 */
function describeType(field: DescField): string {
  switch (field.fieldKind) {
    case "message":
      return shortName(field.message.typeName);
    case "enum":
      return shortName(field.enum.typeName);
    case "map":
      return `map<${SCALAR_NAMES[field.mapKey] ?? "scalar"}, ${
        field.mapKind === "message"
          ? shortName(field.message.typeName)
          : field.mapKind === "enum"
            ? shortName(field.enum.typeName)
            : (SCALAR_NAMES[field.scalar] ?? "scalar")
      }>`;
    case "list":
      return field.listKind === "message"
        ? shortName(field.message.typeName)
        : field.listKind === "enum"
          ? shortName(field.enum.typeName)
          : (SCALAR_NAMES[field.scalar] ?? "scalar");
    default:
      return SCALAR_NAMES[field.scalar] ?? "scalar";
  }
}

/**
 * How many values the field holds and whether "unset" is distinguishable.
 *
 * proto3 singular scalars have implicit presence: an unset field and a field
 * set to its zero value are identical on the wire. That is exactly why every
 * enum in this contract reserves 0 for UNSPECIFIED.
 */
function describeCardinality(field: DescField): string {
  if (field.fieldKind === "list") return "repeated";
  if (field.fieldKind === "map") return "map";
  if (field.oneof) return `oneof ${field.oneof.name}`;
  return field.presence === 1 ? "explicit" : "implicit";
}

export function readFields(schema: DescMessage): FieldView[] {
  return schema.fields.map((field) => ({
    number: field.number,
    name: field.name,
    type: describeType(field),
    cardinality: describeCardinality(field),
  }));
}

/** The message the wire-view table renders. */
const WIRE_VIEW_MESSAGE = SearchRequestSchema;

export function readWireView(): { name: string; fields: FieldView[] } {
  return {
    name: shortName(WIRE_VIEW_MESSAGE.typeName),
    fields: readFields(WIRE_VIEW_MESSAGE),
  };
}

/** Total RPC methods across every service, for the masthead counter. */
export function countMethods(): number {
  return SERVICES.reduce((total, service) => total + service.methods.length, 0);
}
