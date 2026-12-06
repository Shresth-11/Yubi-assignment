# Pinned base image and pinned, dependency-closed requirements: the build
# resolves nothing on its own.
FROM python:3.12.8-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONHASHSEED=0 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src

WORKDIR /app

COPY requirements.txt requirements-dev.txt ./
RUN pip install --no-cache-dir --no-deps -r requirements-dev.txt

COPY pyproject.toml ./
COPY src ./src
COPY tests ./tests
COPY data ./data

# The image only builds if every unit, edge-case and invariant test passes.
RUN python -m pytest -q -p no:cacheprovider

RUN useradd --create-home --uid 10001 pricer && mkdir -p /app/out && chown pricer /app/out
USER pricer

# Default: serve the UI and API. Hosting platforms inject $PORT; the server
# reads it. `make run` overrides this command to price the sample book instead.
ENV PORT=8000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/api/health', timeout=2)"
CMD ["python", "-m", "bondengine", "serve"]
