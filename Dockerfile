FROM mcr.microsoft.com/playwright/python:v1.59.0

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN playwright install --with-deps chromium && chmod -R 777 /ms-playwright

COPY . .

WORKDIR /app/backend

CMD ["python", "run.py"]