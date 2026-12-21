# Same pattern as rmatics-back/Dockerfile. The app is in pysource_ro/ (see README.md).
# Build context is this folder; tests/ and the SQL/nginx drafts are not copied into the image.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    FLASK_ENV=production \
    TZ=Europe/Moscow

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY pysource_ro ./pysource_ro

RUN useradd --system --no-create-home app
USER app

EXPOSE 8082

HEALTHCHECK --interval=30s --timeout=3s --start-period=20s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8082/py-source/healthz', timeout=2).status==200 else 1)"

# 2 workers x 4 threads. The tree cache is per process, so keep the worker count small.
# --no-control-socket: gunicorn 26 otherwise tries to write to $HOME, which is read-only here.
# No --max-requests: recycling reset connections under load (seen in load tests).
CMD ["gunicorn", "--bind", "0.0.0.0:8082", "--workers", "2", "--threads", "4", \
     "--timeout", "30", "--no-control-socket", \
     "--access-logfile", "-", "--access-logformat", "%(t)s \"%(r)s\" %(s)s %(D)sus %(B)sB", \
     "pysource_ro.wsgi:application"]
