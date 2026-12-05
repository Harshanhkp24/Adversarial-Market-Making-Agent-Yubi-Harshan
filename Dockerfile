FROM python:3.12.7-slim

WORKDIR /opt/yubi-challenge-market-maker

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/opt/yubi-challenge-market-maker/src

COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock

COPY pyproject.toml run.py run_ui.py Makefile README.md SUBMISSION.md ./
COPY src ./src
COPY tests ./tests

EXPOSE 8765
CMD ["python", "run_ui.py", "--host", "0.0.0.0", "--no-browser"]
