# syntax=docker/dockerfile:1
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN addgroup --system app && adduser --system --ingroup app app

COPY backend/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY backend /app/backend
COPY frontend /app/frontend
COPY start.sh /app/start.sh
RUN chmod +x /app/start.sh

ENV FRONTEND_DIR=/app/frontend \
    PHOTO_STORAGE_DIR=/app/backend/storage/photos \
    DATABASE_URL=sqlite:///./kedergisiz.db

RUN mkdir -p /app/backend/storage/photos /app/backend/data/osm && chown -R app:app /app
USER app

ENV PORT=8000
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:'+__import__('os').environ.get('PORT','8000')+'/api/health', timeout=4).status==200 else 1)"

CMD ["/app/start.sh"]
