FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY pyproject.toml README.md ./
COPY meridian ./meridian
RUN pip install . \
    && useradd --create-home --uid 10001 meridian
USER meridian
WORKDIR /home/meridian

EXPOSE 8765
ENTRYPOINT ["meridian"]
# 0.0.0.0 is required inside a container so `-p` can reach the server. Publish it on loopback only:
# docker run -p 127.0.0.1:8765:8765 ...
CMD ["serve", "--demo", "--host", "0.0.0.0"]
