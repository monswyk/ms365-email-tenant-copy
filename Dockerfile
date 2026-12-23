FROM python:3.13-alpine
WORKDIR /app
COPY mailcopy mailcopy
ENV DATA=/data PORT=8095 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN apk add --no-cache tzdata && mkdir /data && chown 1000:1000 /data
USER 1000:1000
VOLUME /data
EXPOSE 8095
HEALTHCHECK --interval=60s --timeout=5s CMD wget -qO- http://127.0.0.1:$PORT/health || exit 1
CMD ["python", "-m", "mailcopy"]
