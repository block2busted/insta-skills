# Коннектор Blog Skills. Сборка из корня репозитория: docker build -f mcp-server/Dockerfile .
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_ROOT_USER_ACTION=ignore
WORKDIR /app
COPY mcp-server/pyproject.toml mcp-server/pyproject.toml
COPY mcp-server/src mcp-server/src
RUN pip install --no-cache-dir ./mcp-server && rm -rf mcp-server
COPY skills /app/skills

ENV PYTHONPATH=/app/skills/ig-scout/src \
    BLOG_SKILLS_DIR=/app/skills \
    IG_SCOUT_CACHE_DIR=/data/cache \
    BLOG_MCP_HOST=0.0.0.0 \
    BLOG_MCP_PORT=8091
USER 1501:1501
EXPOSE 8091
CMD ["blog-mcp"]
