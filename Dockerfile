# SEKT API + worker image (same image, role chosen by SEKT_ROLE). Built by Cloud Build, run on Cloud Run.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    HF_HOME=/models SEKT_BACKEND=gcp FFMPEG=/opt/ffmpeg/ffmpeg FFPROBE=/opt/ffmpeg/ffprobe

RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl xz-utils fontconfig \
      fonts-open-sans fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*

# Static ffmpeg 7.0.2 (GPL build: libx264, libass, vid.stab), pinned by SHA-256. The publisher's own .md5 file
# came from the same server, so it couldn't catch a tampered download. When a new release breaks this check,
# verify the new file and update FFMPEG_SHA256 on purpose.
ARG FFMPEG_SHA256=abda8d77ce8309141f83ab8edf0596834087c52467f6badf376a6a2a4c87cf67
RUN mkdir -p /opt/ffmpeg && cd /tmp \
 && curl -fsSLo ff.tar.xz https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz \
 && echo "$FFMPEG_SHA256  ff.tar.xz" | sha256sum -c - \
 && tar -xf ff.tar.xz && cp ffmpeg-*-static/ffmpeg ffmpeg-*-static/ffprobe /opt/ffmpeg/ \
 && rm -rf /tmp/ff* && /opt/ffmpeg/ffmpeg -hide_banner -version | head -1

WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install -r backend/requirements.txt

# Bake the speech model into the image so cold starts never download it
RUN python -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8')"
ENV HF_HUB_OFFLINE=1

COPY assets/music assets/music
COPY assets/fonts assets/fonts
COPY backend backend
RUN useradd --create-home --uid 10001 sekt && mkdir -p /app/data && chown -R sekt /app/data
USER sekt
WORKDIR /app/backend
ENV SEKT_DATA=/app/data PORT=8080
CMD exec python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --no-access-log --proxy-headers --forwarded-allow-ips='*'
