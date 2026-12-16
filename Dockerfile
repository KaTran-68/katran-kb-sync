FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY kbsync/ kbsync/
COPY main.py ask.py ./

# Run as an unprivileged user.
RUN useradd --create-home app && chown -R app /app
USER app

# ENTRYPOINT is the interpreter, so both `docker run IMAGE` and
# `docker run -e API_KEY=... IMAGE main.py` work. One run, then exit.
ENTRYPOINT ["python"]
CMD ["main.py"]
