FROM node:22-alpine AS frontend-builder
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS runtime
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8000

COPY pyproject.toml requirements.txt README.md ./
COPY src/ ./src/
COPY config/ ./config/
COPY --from=frontend-builder /app/frontend/dist ./src/artifin_monitor/static

RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir --no-deps . \
    && mkdir -p /app/data && chmod 777 /app/data

EXPOSE 8000
CMD ["python", "-m", "artifin_monitor", "serve"]
