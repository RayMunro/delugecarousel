FROM python:3.13-alpine

LABEL org.opencontainers.image.title="Deluge Carousel" \
      org.opencontainers.image.description="Moves slow Deluge downloads to the back of the queue so waiting torrents get a turn" \
      org.opencontainers.image.source="https://github.com/RayMunro/delugecarousel" \
      org.opencontainers.image.licenses="GPL-3.0-or-later" \
      net.unraid.docker.icon="https://raw.githubusercontent.com/RayMunro/delugecarousel/main/icon.png" \
      net.unraid.docker.webui="http://[IP]:[PORT:8113]/"

ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY carousel.py web.html icon.png LICENSE ./

# Starts as root only to take ownership of /config, then drops to PUID:PGID.
RUN mkdir /config
VOLUME /config
EXPOSE 8113

HEALTHCHECK --interval=60s --timeout=5s --start-period=15s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8113/api/status', timeout=3)"

CMD ["python", "carousel.py"]
