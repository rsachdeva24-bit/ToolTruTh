FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SERVE_FRONTEND=true
RUN apt-get update && apt-get install -y --no-install-recommends \
    libreoffice-impress libreoffice-writer fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt
COPY backend /app/backend
COPY frontend /app/frontend
RUN python /app/backend/scripts/prepare_frontend.py
WORKDIR /app/backend
CMD ["sh", "scripts/render_start.sh"]
