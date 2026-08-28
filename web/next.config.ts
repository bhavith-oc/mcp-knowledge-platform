import type { NextConfig } from "next";

const config: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  // Emits a self-contained server bundle so the runtime image does not need
  // node_modules. Required by deploy/docker/web.Dockerfile.
  output: "standalone",
  typescript: {
    // A type error must fail the build. Generated Protobuf types are the
    // contract, so a mismatch here means the client drifted from the schema.
    ignoreBuildErrors: false,
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "X-Frame-Options", value: "DENY" },
        ],
      },
    ];
  },
};

export default config;
