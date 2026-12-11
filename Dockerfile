# SEKT API + worker image (same image, role chosen by SEKT_ROLE). Built by Cloud Build, run on Cloud Run.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    HF_HOME=/models SEKT_BACKEND=gcp FFMPEG=/opt/ffmpeg/ffmpeg FFPROBE=/opt/ffmpeg/ffprobe

# libgl1 + libegl1: skia-python links them even for pure CPU drawing
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl xz-utils fontconfig \
      fonts-open-sans fonts-dejavu-core libgl1 libegl1 \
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

# Face detection (YuNet) and recognition (SFace) for "who is who" (backend/app/media/people.py), checksummed
RUN mkdir -p /opt/models && cd /opt/models \
 && curl -fsSL -o face_detection_yunet_2023mar.onnx https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx \
 && curl -fsSL -o face_recognition_sface_2021dec.onnx https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx \
 && echo "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4  face_detection_yunet_2023mar.onnx" | sha256sum -c - \
 && echo "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79  face_recognition_sface_2021dec.onnx" | sha256sum -c -

# Visual search (backend/app/media/embed.py): CLIP ViT-B/32, int8 ONNX, pinned to one revision and checksummed
ARG CLIP_REV=6b7c523703ae26e39be4b03774966f8571c7f523
RUN cd /opt/models && B=https://huggingface.co/Xenova/clip-vit-base-patch32/resolve/$CLIP_REV \
 && curl -fsSL -o clip-vision.onnx $B/onnx/vision_model_quantized.onnx \
 && curl -fsSL -o clip-text.onnx $B/onnx/text_model_quantized.onnx \
 && curl -fsSL -o clip-tokenizer.json $B/tokenizer.json \
 && echo "583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299  clip-vision.onnx" | sha256sum -c - \
 && echo "73baab855d406190da9faa498cfedf65f15cf309f4cc7385b7b032e6d08e5c3a  clip-text.onnx" | sha256sum -c - \
 && echo "f7f3b7af117d467b58374797691a6438d3e6b9e9cef800dfd5dced7f697a90cd  clip-tokenizer.json" | sha256sum -c -

COPY assets/music assets/music
COPY assets/sfx assets/sfx
COPY assets/fonts assets/fonts
COPY backend backend
RUN useradd --create-home --uid 10001 sekt && mkdir -p /app/data && chown -R sekt /app/data
USER sekt
WORKDIR /app/backend
ENV SEKT_DATA=/app/data PORT=8080
CMD exec python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --no-access-log --proxy-headers --forwarded-allow-ips='*'
