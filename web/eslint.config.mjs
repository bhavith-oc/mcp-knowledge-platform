import { dirname } from "path";
import { fileURLToPath } from "url";
import { FlatCompat } from "@eslint/eslintrc";

const compat = new FlatCompat({
  baseDirectory: dirname(fileURLToPath(import.meta.url)),
});

const config = [
  ...compat.extends("next/core-web-vitals", "next/typescript"),
  {
    // Generated Protobuf clients and Next's own ambient types are not ours to
    // lint; both are overwritten by their generators.
    ignores: ["src/gen/**", ".next/**", "next-env.d.ts"],
  },
];

export default config;
