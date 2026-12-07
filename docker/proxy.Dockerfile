FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . && useradd --uid 1000 proxy
USER 1000
EXPOSE 8080
ENV PROXY_AUDIT_LOG=/tmp/audit/proxy_audit.jsonl
CMD ["secure-autofix", "proxy", "--host", "0.0.0.0", "--port", "8080"]
