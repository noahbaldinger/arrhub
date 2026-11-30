# arrhub: one image for both containers (the web app and its Docker API allowlist proxy).
#   web app:      default command
#   docker proxy: command ["python", "-u", "/app/dockerproxy.py"]
FROM python:3.15-alpine@sha256:0f9552bb28711333da16915ec146f5e6bb44a7fdac9ced15dc17c2e0206346dd

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY server.py dockerproxy.py discover.py passwd.py ./
COPY hub ./hub
COPY static ./static
# the Android app is optional: mount a build at /app/android/dist to let arrhub offer it
RUN mkdir -p /app/android/dist /config /state && chown 1000:10 /state

USER 1000:10
EXPOSE 8484
VOLUME ["/state"]
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8484/api/session', timeout=4)" || exit 1
CMD ["python", "-u", "/app/server.py"]
