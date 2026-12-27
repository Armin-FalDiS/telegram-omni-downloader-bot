FROM aiogram/telegram-bot-api:10.5@sha256:09925e0858a0efded7c597502e22d67e6ed31bdc9a12f4277e018f81f6505377 AS bot-api


FROM python:3.12-alpine

RUN apk add --no-cache bash curl deno ffmpeg libstdc++ openssl tini

COPY --from=bot-api /usr/local/bin/telegram-bot-api /usr/local/bin/telegram-bot-api

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.txt
COPY *.py entrypoint.sh ./

ENV PYTHONUNBUFFERED=1 \
    TELEGRAM_API_URL=http://127.0.0.1:8081

VOLUME /data

HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --retries=3 \
    CMD curl -fsS "$TELEGRAM_API_URL/bot$BOT_TOKEN/getMe" > /dev/null || exit 1

ENTRYPOINT ["tini", "-g", "--", "/app/entrypoint.sh"]
