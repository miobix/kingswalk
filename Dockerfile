FROM gcc:14.2.0@sha256:b99b86a28812b1e6453a231a947dc43d76fe192788a12f344a9b568bf9f5d24c AS tep
COPY sim/*.f /src/
RUN gfortran -std=legacy -O2 -static-libgfortran -static-libquadmath -static-libgcc \
    -o /tep /src/temain_mod.f /src/teprob.f

FROM node:24.18.0-slim@sha256:6f7b03f7c2c8e2e784dcf9295400527b9b1270fd37b7e9a7285cf83b6951452d AS web
WORKDIR /build/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --ignore-scripts
COPY docs/img/plant-reference.svg docs/img/plant-thumbnail.svg /build/docs/img/
COPY web/ ./
RUN npm test && npm run build

FROM python:3.14.10-slim-trixie@sha256:9aaa474097d094040649f2162a627c0049b408f52138d980916788d80f04802f

LABEL org.opencontainers.image.source=https://github.com/miobix/kingswalk

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --require-hashes -r requirements.txt

RUN useradd --system --uid 10001 --no-create-home app

COPY --from=tep /tep /usr/local/bin/tep
COPY sim/LICENSE /usr/share/doc/tep/LICENSE
COPY data/detector.npz data/specialist.npz data/plant_graph.json data/
COPY procedures/records.jsonl procedures/
COPY kingswalk/ kingswalk/
COPY --from=web /build/web/dist web/dist/

USER app
EXPOSE 8020

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8020/health', timeout=4)"]

CMD ["uvicorn", "kingswalk.app:app", "--host", "0.0.0.0", "--port", "8020"]
