FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY runner.py .
EXPOSE 8090
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8090/v1/health',timeout=4)"
CMD ["uvicorn", "runner:app", "--host", "0.0.0.0", "--port", "8090", "--no-access-log"]
