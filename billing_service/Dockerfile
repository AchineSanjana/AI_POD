FROM python:3.11-slim

WORKDIR /app
COPY billing_service/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY billing_service/ ./billing_service/
CMD ["python", "-m", "billing_service.worker"]
