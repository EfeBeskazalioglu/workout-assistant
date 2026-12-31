FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /app

# Copied before the code, so a code change does not reinstall the packages
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN useradd --create-home app
USER app

# This image runs the public demo: seed_demo.py stops the start unless DEMO_MODE=true.
# Render sets PORT and ends HTTPS at its proxy, so uvicorn has to trust the proxy headers.
CMD ["sh", "-c", "alembic upgrade head && python seed_demo.py && { python load_knowledge.py || echo 'knowledge not loaded'; } && exec uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
