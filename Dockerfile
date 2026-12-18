FROM python:3.11-slim

WORKDIR /app

COPY python_backend/requirements.txt python_backend/requirements.txt
RUN pip install --no-cache-dir -r python_backend/requirements.txt

COPY . .

ENV PYTHON_HOST=0.0.0.0
ENV PYTHON_PORT=7860
EXPOSE 7860

CMD ["python", "python_backend/app.py"]
