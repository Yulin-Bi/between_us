FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN pip install --no-cache-dir \
    httpx \
    websockets \
    python-dotenv

COPY zhijian_tools.py mcp_server.py ./

CMD ["python", "mcp_server.py"]
