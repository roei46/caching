FROM python:3.12-slim

WORKDIR /app

# install FastAPI, uvicorn and our package
COPY pyproject.toml ./
COPY caching ./caching
RUN pip install --no-cache-dir .

EXPOSE 8000

# one worker: the cache lives in this process's memory
CMD ["uvicorn", "caching.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
