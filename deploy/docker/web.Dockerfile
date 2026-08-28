# Three stages: dependency install, build, and a minimal runtime that carries
# the standalone server output only.

FROM node:22-bookworm-slim AS deps

WORKDIR /app
COPY web/package.json web/package-lock.json ./
# `npm ci` installs exactly the lockfile, and fails if package.json disagrees.
RUN npm ci


FROM node:22-bookworm-slim AS build

WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY web ./

# Baked into the client bundle at build time, so it must be supplied here
# rather than at container start.
ARG NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
ENV NEXT_PUBLIC_API_BASE_URL=${NEXT_PUBLIC_API_BASE_URL} \
    NEXT_TELEMETRY_DISABLED=1

RUN npm run build


FROM node:22-bookworm-slim AS runtime

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000

WORKDIR /app

# node:*-slim already provides an unprivileged `node` user.
USER node

# The standalone output bundles only the modules actually reached at runtime,
# so node_modules is not copied wholesale.
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
COPY --from=build --chown=node:node /app/public ./public

EXPOSE 3000

HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=3 \
    CMD node -e "require('http').get('http://127.0.0.1:3000',r=>process.exit(r.statusCode===200?0:1)).on('error',()=>process.exit(1))"

CMD ["node", "server.js"]
