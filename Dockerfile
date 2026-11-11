FROM node:22-bookworm-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
ENV VITE_API_MODE=live
RUN npm run build

FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/app/data
WORKDIR /app
COPY requirements.txt ./requirements.txt
COPY web/api/requirements.txt ./web/api/requirements.txt
RUN pip install --no-cache-dir -r web/api/requirements.txt
COPY legal_*.py solution.py ./
COPY web/api/ ./web/api/
COPY --from=frontend /build/dist ./frontend/dist
RUN useradd --uid 10001 --create-home app && mkdir /app/data && chown -R app:app /app
USER app
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "web.api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
