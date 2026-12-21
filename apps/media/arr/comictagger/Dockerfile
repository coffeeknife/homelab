# ComicTagger CLI for tagging Kapowarr's comic imports with ComicInfo.xml from
# ComicVine (see ../manifests/comictagger.yaml + comictagger-run.py).
# Built and pushed by hand like homelab-digest / ebay-mcp:
#   docker build -t git.wrenspace.dev/wrenspace-lab/comictagger:1.5.5 .
#   docker push git.wrenspace.dev/wrenspace-lab/comictagger:1.5.5
# comictagger 1.5.5 = latest stable on PyPI (2026-12-21; 1.6 is beta).
# PyICU (a dependency) compiles against ICU, so wheels are built in a builder
# stage and only the ICU runtime is kept.
FROM python:3.12.16-slim-bookworm AS build
RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential pkg-config libicu-dev \
 && rm -rf /var/lib/apt/lists/*
RUN pip wheel --no-cache-dir --wheel-dir /wheels "comictagger==1.5.5"

FROM python:3.12.16-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends libicu72 \
 && rm -rf /var/lib/apt/lists/*
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir --no-index --find-links=/wheels "comictagger==1.5.5" \
 && rm -rf /wheels
# Non-root, matching the media share's 1000:1000; settings dir must be writable.
RUN useradd -u 1000 -m ct
USER 1000
ENV HOME=/home/ct
ENTRYPOINT []
CMD ["comictagger", "--version"]
