FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv
COPY recorder.py .
RUN useradd --system --uid 10001 recorder && mkdir /data && chown 10001 /data
USER 10001
VOLUME /data
EXPOSE 8080
CMD ["python", "recorder.py"]
