# Relay server for shared lock-in sessions. Standard library only, so the image is tiny.
#   docker build -t anchored-server .
#   docker run -p 8765:8765 -e ANCHORED_SERVER_TOKEN=change-me anchored-server
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT=8765
WORKDIR /app

# Only the server module is needed; it imports nothing outside the standard library.
COPY src/anchored/__init__.py src/anchored/server.py /app/anchored/

RUN useradd --system --uid 10001 relay
USER relay

EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/healthz', timeout=2)"
CMD ["python", "-m", "anchored.server"]
