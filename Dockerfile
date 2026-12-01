FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STRIDEWISE_DATA_DIR=/data

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY stridewise ./stridewise

# Not root. UID 1000 is the first user on most Linux hosts, so the host user owns ./data.
RUN useradd --uid 1000 --create-home stridewise && mkdir -p /data && chown stridewise /data
USER stridewise

VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"

CMD ["python", "-m", "stridewise", "serve", "--host", "0.0.0.0", "--port", "8000"]
