FROM node:22-alpine AS frontend-build

WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim

WORKDIR /app

# System deps for Docker-out-of-Docker sandbox control
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Docker CLI only (the daemon is the host's socket). Static binary avoids a
# second daemon and keeps the image small.
ARG DOCKER_CLI_VERSION=27.3.1
RUN ARCH="$(dpkg --print-architecture)"; \
    case "$ARCH" in \
      amd64) DARCH=x86_64 ;; \
      arm64) DARCH=aarch64 ;; \
      *) echo "Unsupported architecture: $ARCH" && exit 1 ;; \
    esac; \
    curl -fsSL "https://download.docker.com/linux/static/stable/${DARCH}/docker-${DOCKER_CLI_VERSION}.tgz" \
      | tar -xz --strip-components=1 -C /usr/local/bin docker/docker

# Python deps
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

# Copy source
COPY backend/ /app/backend/
COPY demo-service/ /app/demo-service/
COPY scenarios/ /app/scenarios/
COPY tests/ /app/tests/
COPY cassettes/ /app/cassettes/
COPY models.yaml /app/models.yaml
COPY --from=frontend-build /frontend/dist/ /app/frontend/dist/

# Create runtime dirs
RUN mkdir -p /app/traces /app/cassettes /app/demo-service/logs

# Expose port
EXPOSE 8000

# Run with uvicorn
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
