# Stage 1: Build React frontend
FROM node:24-alpine AS frontend-build
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts
COPY frontend/ ./
RUN npm run build

# Stage 2: Python runtime
FROM python:3.11-slim

# Set environment variables
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_HOME=/app

# Install system dependencies. unrar (RARLAB's, in Debian's non-free section) unpacks compressed RAR releases for
# import (app/unpack.py); stored ones rarfile reads itself.
RUN sed -i 's/^Components: main$/Components: main non-free/' /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y \
    curl \
    sqlite3 \
    adb \
    unrar \
    && rm -rf /var/lib/apt/lists/*

# Create app directory
WORKDIR $APP_HOME

# Copy requirements first for better caching
COPY requirements.txt .
# Compiled here because the container can't write (PYTHONDONTWRITEBYTECODE): without it every start, and every
# health check, compiles all of it again.
RUN pip install --no-cache-dir -r requirements.txt && python -m compileall -q /usr/local/lib/python3.11
# The build fails without a RAR tool rarfile can use, so compressed releases can't quietly stop importing.
RUN python -c "import rarfile; rarfile.tool_setup(unar=False, bsdtar=False, sevenzip=False, sevenzip2=False)"

# Copy application code
COPY app/ ./app/
COPY static/ ./static/
COPY entrypoint.sh ./entrypoint.sh
COPY gunicorn.conf.py ./gunicorn.conf.py
COPY scripts/healthcheck.py ./scripts/healthcheck.py
RUN python -m compileall -q app

# Built frontend lives at /app/spa, outside /app/static, so a bind-mounted
# ./static (dev/live-reload setups) cannot hide it. Served via SPA_DIR.
COPY --from=frontend-build /frontend/dist/ ./spa/

# Git commit of this build, reported by /api/version
# (docker compose build --build-arg GIT_SHA=$(git rev-parse HEAD)).
ARG GIT_SHA=unknown
RUN echo "$GIT_SHA" > /app/GIT_SHA

# Create data directory and home for ADB
RUN mkdir -p /app/data /app/cache /app/home/.android

# Make scripts executable
RUN chmod +x /app/entrypoint.sh

# Expose port
EXPOSE 5001

# Health check (port, URL base and HTTPS follow the saved settings)
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python3 /app/scripts/healthcheck.py

# Run the application via entrypoint (connects ADB first)
CMD ["/app/entrypoint.sh"]
