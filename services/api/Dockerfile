FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

RUN pip install --no-cache-dir \
    fastapi==0.110.* \
    "uvicorn[standard]==0.27.*"

COPY services/api/src /app/src

ENV PYTHONPATH=/app/src
ENV PORT=8080

EXPOSE 8080

CMD ["python", "-m", "uvicorn", "hospo_dash_api.app:app", "--host", "0.0.0.0", "--port", "8080"]
