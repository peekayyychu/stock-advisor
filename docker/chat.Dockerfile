FROM node:24-slim AS web_build

WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYDANTIC_AI_NO_BANNER=1 \
    PYDANTIC_AI_NO_VERSION_CHECK=1
WORKDIR /app

COPY requirements-chat.txt requirements-forecast.txt requirements-market-data.txt ./
RUN python -m pip install --no-cache-dir -r requirements-chat.txt
COPY stock_advisor/ stock_advisor/
COPY scripts/analysis_demo.py scripts/analysis_demo.py
COPY --from=web_build /web/dist/ /app/web/

USER 10001:10001
EXPOSE 8080
CMD ["python", "-m", "stock_advisor.chat.demo", "--host", "0.0.0.0", "--forecast-url", "http://forecast:8000/forecast", "--web-dir", "/app/web"]
