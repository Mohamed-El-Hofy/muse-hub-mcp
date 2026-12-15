FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml requirements.txt README.md ./
COPY src ./src

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir .

ENV MUSE_RELAY_HOST=0.0.0.0 \
    MUSE_RELAY_PORT=8000 \
    MUSE_RELAY_TRANSPORT=http \
    MUSE_RELAY_DATA_DIR=/app/data

EXPOSE 8000

CMD ["muse-relay"]
