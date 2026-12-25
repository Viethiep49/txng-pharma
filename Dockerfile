FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/root/.foundry/bin:${PATH}"

RUN apt-get update && apt-get install -y --no-install-recommends \
        curl ca-certificates && \
    rm -rf /var/lib/apt/lists/* && \
    curl -fsSL https://foundry.paradigm.xyz | bash && \
    /root/.foundry/bin/foundryup

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN chmod +x scripts/run_stack.py scripts/demo_gia_mao.py 2>/dev/null || true

EXPOSE 8765
CMD ["python", "scripts/docker_api.py"]
