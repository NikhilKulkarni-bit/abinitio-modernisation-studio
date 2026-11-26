FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends openjdk-17-jre-headless procps && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV STUDIO_WORK=/work PYTHONUNBUFFERED=1
VOLUME ["/work"]
EXPOSE 8501
CMD ["python", "launch.py", "--server.port=8501", "--server.address=0.0.0.0"]
