from fastapi import FastAPI

from exangent.config import get_settings

app = FastAPI(title="Exangent", version="0.1.0")


@app.get("/api/health")
def health() -> dict:
    settings = get_settings()
    return {
        "status": "ok",
        "azure": {
            "enabled": settings.azure_enabled,
            "missing": settings.missing_azure_settings(),
        },
    }
