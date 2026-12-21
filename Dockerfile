FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot ./bot
COPY app ./app
ENV DASHBOARD_HOST=0.0.0.0 DATA_DIR=/app/data PYTHONUNBUFFERED=1
VOLUME /app/data
EXPOSE 8000
# DASHBOARD_TOKEN é obrigatório quando o host é 0.0.0.0
CMD ["python", "-m", "bot"]
