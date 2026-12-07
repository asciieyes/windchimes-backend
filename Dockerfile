FROM ghcr.io/astral-sh/uv:alpine

RUN uv python install 3.13

RUN apk update
RUN apk upgrade
RUN apk add --no-cache ffmpeg nodejs npm

WORKDIR /app

ADD . /app

RUN uv sync --locked

ENTRYPOINT "./start.sh"
