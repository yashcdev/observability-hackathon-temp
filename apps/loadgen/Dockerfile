FROM python:3.14.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY loadgen.py ./

USER 65534:65534

CMD ["python", "loadgen.py"]
