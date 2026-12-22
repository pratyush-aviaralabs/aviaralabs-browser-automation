# syntax=docker/dockerfile:1
FROM mcr.microsoft.com/playwright/python:v1.55.0-noble AS base
WORKDIR /opt/dealercenter-agent/current/backend
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r requirements.txt
COPY . .
RUN ln -sfn /opt/dealercenter-agent/shared/.env \
      /opt/dealercenter-agent/current/.env \
    && ln -sfn /opt/dealercenter-agent/shared/.auth_state.json \
      /opt/dealercenter-agent/current/.auth_state.json
ENV HOME=/tmp
ENV PYTHONPATH=/opt/dealercenter-agent/current/backend
ENTRYPOINT ["python", "scripts/run_workflow_worker.py"]
