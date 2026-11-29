FROM node:22-alpine AS frontend-build

WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim

WORKDIR /app

# System deps for Docker-in-Docker sandbox control
RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Python deps
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

# Copy source
COPY backend/ /app/backend/
COPY demo-service/ /app/demo-service/
COPY models.yaml /app/models.yaml
COPY --from=frontend-build /frontend/dist/ /app/frontend/dist/

# Create runtime dirs
RUN mkdir -p /app/traces /app/cassettes /app/demo-service/logs

# Expose port
EXPOSE 8000

# Run with uvicorn
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]
