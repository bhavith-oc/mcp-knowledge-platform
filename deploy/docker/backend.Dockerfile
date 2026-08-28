# Multi-stage build.
#
# The build stage carries compilers and dev headers; the runtime stage carries
# only the interpreter and the resolved virtualenv. Keeping them separate cuts
# image size and, more importantly, removes build tooling an attacker could use
# after a compromise.

FROM python:3.12-slim-bookworm AS build

# uv resolves and installs from the lockfile far faster than pip, and refuses
# to install anything the lockfile does not pin.
COPY --from=ghcr.io/astral-sh/uv:0.5.14 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app

# Dependencies are copied and installed before application source so that a
# code-only change reuses this cached layer instead of reinstalling everything.
COPY backend/pyproject.toml backend/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-install-project --no-dev

COPY backend/src ./src
COPY backend/gen ./gen
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev


FROM python:3.12-slim-bookworm AS runtime

# Running as root inside a container means a container escape starts as root on
# the host. A dedicated unprivileged user costs nothing.
RUN groupadd --system --gid 1001 app \
    && useradd --system --uid 1001 --gid app --no-create-home app

WORKDIR /app

COPY --from=build --chown=app:app /app/.venv /app/.venv
COPY --from=build --chown=app:app /app/src /app/src
COPY --from=build --chown=app:app /app/gen /app/gen

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONPATH="/app/src:/app/gen" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

USER app
EXPOSE 8000

# Compose and orchestrators use this to decide when the container is ready.
# It probes liveness, not readiness: a dependency outage must not restart us.
HEALTHCHECK --interval=10s --timeout=3s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2).status == 200 else 1)"

# Exec form, so uvicorn is PID 1 and receives SIGTERM directly. With the shell
# form the signal would go to /bin/sh and connections would be cut rather than
# drained.
CMD ["uvicorn", "knowledge_platform.api.app:app", \
     "--host", "0.0.0.0", "--port", "8000", \
     "--timeout-graceful-shutdown", "20"]
