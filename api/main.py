"""Запуск: uvicorn api.main:app --reload"""
from pathlib import Path
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from api.routes import router

app = FastAPI(title="Мультиагентный репетитор по Python")
app.include_router(router)

# Маршруты API имеют приоритет. Сборка интерфейса для запуска тестов не требуется.
site = Path(__file__).resolve().parents[1] / "site" / "dist"
if (site / "index.html").is_file():
    app.mount("/", StaticFiles(directory=site, html=True), name="pitonchik")
