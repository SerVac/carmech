$ErrorActionPreference = "Stop"
# Моки уже запущены отдельно: 127.0.0.1:8001 (ML) и 127.0.0.1:8002 (ТОиР).
$env:RUNTIME = "direct"
py -m uvicorn app.main:app --port 8080
