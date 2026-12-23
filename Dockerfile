FROM python:3.13-alpine
WORKDIR /app
COPY umzug umzug
ENV DATEN=/daten PORT=8095 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TZ=Europe/Zurich
RUN apk add --no-cache tzdata && mkdir /daten && chown 99:100 /daten
USER 99:100
VOLUME /daten
EXPOSE 8095
HEALTHCHECK --interval=60s --timeout=5s CMD wget -qO- http://127.0.0.1:$PORT/gesund || exit 1
CMD ["python", "-m", "umzug", "web"]
