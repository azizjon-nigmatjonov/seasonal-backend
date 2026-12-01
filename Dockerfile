# One image for the five services; SERVICE picks which one runs.
FROM python:3.14-slim
RUN pip install --no-cache-dir uv && useradd -m app
WORKDIR /app
COPY . .
RUN uv sync --all-packages --frozen --no-dev && mkdir -p data && chown app data
USER app
ENV PATH=/app/.venv/bin:$PATH PORT=8000
CMD ["sh", "-c", "exec uvicorn seasonal_$SERVICE.main:app --host 0.0.0.0 --port $PORT --no-proxy-headers"]
