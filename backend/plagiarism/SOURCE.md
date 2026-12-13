# Where this package comes from

The plagiarism checker by K Rohit Reddy: https://github.com/K-Rohit-Reddy/Sankalan
(folder `PlagiarismChecker/backend/plagiarism`, commit `08bfe26`). `UPSTREAM_README.md` is
its README: how a check works, test results and every setting.

Copied as is, apart from three small changes for Sankalan (search for "Sankalan:"):

- `config.py`: settings are read as `PLAGIARISM__<NAME>` from `backend/.env`, e.g.
  `PLAGIARISM__TAVILY_API_KEY`, so they don't mix with the main app's settings.
- `pipeline.py`: `analyze(text=...)` checks plain text as well as a PDF.
- `llm/connect.py`: `claude -p` never inherits Claude credentials or session variables from the
  process that started the server; it uses only the machine's own Claude Code login.
- His web server (`server/`, FastAPI + Celery + Redis), web page and Connect Claude routes are
  not included. The workflow calls `analyze()` directly (`app/similarity/checker.py`).

To take a newer version: copy his `plagiarism/` folder over this one and re-apply the changes above.
