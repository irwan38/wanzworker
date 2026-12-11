FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir -r requirements.txt \
 && playwright install --with-deps chromium
COPY wanzworker.py config.example.json ./
# Mount your config.json and profiles/ as volumes (see docker-compose.yml).
# Headless must be true in Docker; log in once on a desktop first and copy
# the profiles/ folder, or use a VNC-enabled setup for the first login.
CMD ["python", "wanzworker.py"]
