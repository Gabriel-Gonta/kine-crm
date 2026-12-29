# Build from repository root:
#   docker build -f kine-parcours-patient-automation/runtime/Dockerfile .
#
FROM python:3.12-slim
WORKDIR /srv/kine-server-whatsapp/kine-parcours-patient-automation/runtime

COPY kine-parcours-patient-automation/runtime/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY kine-parcours-patient-automation/runtime/app ./app
COPY kine-parcours-patient-automation/automation-core/config ../automation-core/config

ENV PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
