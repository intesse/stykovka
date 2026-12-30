FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOST=0.0.0.0
COPY . /app
RUN mkdir -p /app/data
EXPOSE 10000
CMD ["python3", "server.py"]
