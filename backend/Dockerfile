FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

WORKDIR /app

# Install system dependencies
# osslsigncode: the agent release mirror checks the Authenticode signature of a downloaded MSI (agent_mirror.py)
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    ca-certificates \
    osslsigncode \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies. The base image's pip (25.0.1) has known vulnerabilities fixed in 26.2;
# a floor instead of a pin, so every image build gets the current pip
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade "pip>=26.2" && \
    pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# The server's version as the build names it - a release tag or `git describe` (docker-compose.yml passes
# OCTOFLEET_VERSION as a build argument; docs/UPGRADING.md). Diagnostics and support name it; empty when not given.
ARG OCTOFLEET_VERSION=
ENV OCTOFLEET_VERSION=${OCTOFLEET_VERSION}

# Create non-root user
# /data/repo: the software repository's files (a volume in docker-compose.yml takes this owner)
# /app/agent-releases-mirror: agent releases downloaded from GitHub (a volume as well, see agent_mirror.py)
RUN useradd --create-home --shell /bin/bash appuser && \
    mkdir -p /data/repo /app/agent-releases-mirror && \
    chown -R appuser:appuser /app /data/repo
USER appuser

# Expose port
EXPOSE 8080

# Health check
HEALTHCHECK --interval=30s --timeout=10s --retries=3 \
    CMD curl -f http://localhost:8080/health || exit 1

# Run the application
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8080"]
