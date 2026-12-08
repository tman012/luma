FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/srv
WORKDIR /srv
COPY requirements.txt /srv/luma_mcp/requirements.txt
RUN pip install --no-cache-dir -r /srv/luma_mcp/requirements.txt
COPY __init__.py __main__.py client.py server.py /srv/luma_mcp/
RUN useradd --system --uid 10001 mcp
USER mcp
CMD ["python", "-m", "luma_mcp", "--http"]
