FROM python:3.10-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    COOKIES_FILE_PATH=youtube_cookies.txt

RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc ffmpeg aria2 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --upgrade pip \
    && python -m pip install -r requirements.txt

COPY . .

EXPOSE 8080
CMD ["python", "-u", "main.py"]
