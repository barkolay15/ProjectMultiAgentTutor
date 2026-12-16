"""Запуск: uvicorn api.main:app --reload"""
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
from fastapi.staticfiles import StaticFiles

from api.routes import router

app = FastAPI(title="Мультиагентный репетитор по Python")


@app.middleware("http")
async def require_local_request(request: Request, call_next):
    if request.client is None or request.client.host not in {"127.0.0.1", "::1"}:
        return JSONResponse({"detail": "API доступен только на этом компьютере."}, status_code=403)

    # Браузер может отправить POST с другого сайта даже без разрешения CORS.
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origins = request.headers.getlist("origin")
        if origins and origins != [str(request.base_url).rstrip("/")]:
            return JSONResponse({"detail": "Запрос получен с другой страницы."}, status_code=403)

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response


app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
app.include_router(router)

# Маршруты API имеют приоритет. Сборка интерфейса для запуска тестов не требуется.
site = Path(__file__).resolve().parents[1] / "site" / "dist"
if (site / "index.html").is_file():
    app.mount("/", StaticFiles(directory=site, html=True), name="pitonchik")
