FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements-forecast.txt .
RUN python -m pip install --no-cache-dir -r requirements-forecast.txt
COPY stock_advisor/__init__.py stock_advisor/__init__.py
COPY stock_advisor/forecast/ stock_advisor/forecast/

USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "stock_advisor.forecast.api:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
