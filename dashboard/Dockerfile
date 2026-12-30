FROM python:3.13-slim-bookworm

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# The code imports itself as the "dashboard" package
COPY . /app/dashboard

ENV DASHBOARD_PORT=3000
EXPOSE 3000

CMD ["python", "-m", "dashboard"]

HEALTHCHECK --start-period=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:3000/health')" || exit 1
