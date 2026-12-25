FROM ghcr.io/home-assistant/base:3.23

RUN apk add --no-cache ffmpeg python3 py3-aiohttp py3-numpy py3-onnxruntime font-dejavu tzdata

COPY rootfs /
COPY recorder /app/recorder
RUN chmod a+x /etc/services.d/recorder/run

ARG BUILD_VERSION=dev
LABEL \
  io.hass.version="${BUILD_VERSION}" \
  io.hass.type="app" \
  io.hass.arch="aarch64|amd64"
