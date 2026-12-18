"""Standalone static dashboard, authenticated API, and singleton workers."""
from contextlib import asynccontextmanager
from pathlib import Path
import os
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from api import create_app as api_factory
from settings import DATA_DIR, PUBLIC_URL

def create_app():
    origins=[s.strip() for s in os.environ.get('NEXAS_ALLOWED_ORIGINS',PUBLIC_URL).split(',') if s.strip()]
    api=api_factory(allowed_origins=origins,private_dir=DATA_DIR)
    from telegram_bot import Bot
    bot=Bot(api.state.store)
    @asynccontextmanager
    async def lifespan(app):
        direct=api.state.direct_worker
        try:
            if direct is not None: await direct.start()
            await api.state.content_worker.start()
            await bot.start()
            yield
        finally:
            await bot.stop()
            await api.state.content_worker.stop()
            if direct is not None: await direct.stop()
    app=FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
    app.mount('/api',api)
    app.mount('/',StaticFiles(directory=Path(__file__).resolve().parents[1]/'dashboard'/'out',html=True))
    return app
