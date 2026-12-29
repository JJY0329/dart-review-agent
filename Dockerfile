FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt .
RUN pip install --no-cache-dir --root-user-action=ignore -r requirements.txt
# 필요한 것만 하나씩 넣는다. .env와 원문 데이터는 넣지 않는다 (.dockerignore도 막는다)
COPY companies.csv checked.csv ./
COPY docs/*.html docs/
COPY tieout tieout
RUN useradd --create-home app && mkdir data reports && chown app: data reports
USER app
EXPOSE 8000
CMD ["python", "-m", "tieout.demo", "--host", "0.0.0.0"]
