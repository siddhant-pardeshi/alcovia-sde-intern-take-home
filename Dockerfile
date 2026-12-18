FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8000 \
    ACTIONS_LOG_PATH=/var/lib/alcovia/actions_log.jsonl

WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ app/
COPY data/ data/

# Run unprivileged; the only writable path is the audit log's directory.
RUN useradd --create-home runner && mkdir -p /var/lib/alcovia && chown runner /var/lib/alcovia
USER runner

EXPOSE 8000
CMD ["python", "-m", "app"]
