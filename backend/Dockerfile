FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 ERP_ENV=prod
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpango-1.0-0 libpangocairo-1.0-0 libgdk-pixbuf-2.0-0 libffi-dev libharfbuzz-subset0 \
    shared-mime-info fonts-dejavu-core fonts-hosny-amiri \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd --uid 10001 --no-create-home erp && mkdir -p /app/media /app/.cache/fontconfig \
    && chown -R erp /app/media /app/.cache \
    && (ERP_ENV=dev python manage.py collectstatic --noinput >/dev/null 2>&1 || true)
# erp has no home dir, so fontconfig (used by weasyprint for PDF rendering) has nowhere to cache --
# without this it logs "Fontconfig error: No writable cache directories" on every single PDF render.
ENV XDG_CACHE_HOME=/app/.cache
USER erp
EXPOSE 8000
CMD ["gunicorn", "erp.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "4", "--timeout", "60", "--access-logfile", "-"]
