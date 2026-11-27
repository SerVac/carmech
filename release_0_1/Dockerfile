FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY web ./web
COPY data ./data
COPY scripts ./scripts

# pages.json собирается из PDF отдельно и монтируется томом: в образ PDF не входят
ENV CARMEH_PAGES=/app/pages.json
ENV CARMECH_DB=/app/state/carmech.db

EXPOSE 8080

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
