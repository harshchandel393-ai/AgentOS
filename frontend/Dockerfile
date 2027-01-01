# syntax=docker/dockerfile:1

# ---------------------------------------------------------------------------
# AgentOS frontend — production image (Next.js 15 standalone server).
#
# Three stages: install locked dependencies (`npm ci`), build the standalone
# output, then ship only the standalone server + static assets under a
# non-root user. Development dependencies never reach the runtime image.
#
# `BACKEND_API_URL` is a SERVER-ONLY variable (read at runtime, never inlined
# into the browser bundle), so the image contains no secret and no public
# environment variables.
# ---------------------------------------------------------------------------

ARG NODE_VERSION=20


# ---------------------------------------------------------------------------
# Stage 1 — deps: install exactly what the lockfile pins.
# ---------------------------------------------------------------------------
FROM node:${NODE_VERSION}-alpine AS deps

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci


# ---------------------------------------------------------------------------
# Stage 2 — builder: produce the standalone server.
# ---------------------------------------------------------------------------
FROM node:${NODE_VERSION}-alpine AS builder

WORKDIR /app

ENV NEXT_TELEMETRY_DISABLED=1

COPY --from=deps /app/node_modules ./node_modules
COPY . .

RUN npm run build


# ---------------------------------------------------------------------------
# Stage 3 — runner: non-root, production dependencies only.
# ---------------------------------------------------------------------------
FROM node:${NODE_VERSION}-alpine AS runner

WORKDIR /app

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0

RUN addgroup --system --gid 1001 nodejs \
    && adduser --system --uid 1001 --ingroup nodejs nextjs

# Standalone server (own minimal node_modules) plus static assets.
# There is no `public/` directory in this repository; add a COPY here if one
# is introduced.
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static

USER nextjs

EXPOSE 3000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["node", "-e", "fetch('http://127.0.0.1:3000/').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"]

CMD ["node", "server.js"]
