# Sankalan backend — FastAPI + the Formatting Agent.
# LaTeX and pandoc live in the latex-compiler service; secrets come from the
# environment at run time (never baked into the image — see .dockerignore).

# Base pinned by digest for reproducible builds (refresh deliberately, then rebuild).
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

COPY requirements.txt .
# torch is the CPU build (torch==…+cpu), which only PyTorch's own index has
RUN pip install --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt

COPY app ./app
# the plagiarism checker (by K Rohit Reddy), used when SIMILARITY__BACKEND=checker
COPY plagiarism ./plagiarism
# database migrations (run by the compose `migrate` service: python -m app.db.migrate)
COPY alembic.ini ./
COPY alembic ./alembic
RUN useradd --create-home --uid 10001 sankalan
USER sankalan

EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=5 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=2)" || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
