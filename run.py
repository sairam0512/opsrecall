"""One-command launcher for OpsRecall (`python run.py`)."""

import uvicorn
from app.config import settings


if __name__ == "__main__":
    print(f"\n  OpsRecall — Incident Response AI Agent (Hindsight Memory)")
    print(f"  Dashboard:  http://{settings.host}:{settings.port}")
    print(f"  Hindsight:  {settings.hindsight_mode} (bank={settings.hindsight_bank_id})")
    print(f"  LLM Engine: {settings.llm_mode} (model={settings.groq_model})\n")
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=True)
