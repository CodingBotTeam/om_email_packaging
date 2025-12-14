# Multi-stage build for smaller image size
FROM python:3.11-slim

# Set working directory
WORKDIR /app

# Install system dependencies including poppler for PDF processing
RUN apt-get update && apt-get install -y \
    gcc \
    poppler-utils \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first for better caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application code
COPY . .

# Create secrets directory for runtime
RUN mkdir -p secrets

# Expose port for webhook server
EXPOSE 8000

# Default command runs both services
CMD ["python", "run.py", "both"]

