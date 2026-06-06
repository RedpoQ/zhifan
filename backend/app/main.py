from fastapi import FastAPI

APP_SERVICE_NAME = "zhifan-backend"
APP_VERSION = "0.1-alpha"

app = FastAPI(
    title="zhifan-backend",
    version=APP_VERSION,
    description="Minimal FastAPI backend skeleton for Zhifan / Local Knowledge Studio.",
)


@app.get("/health")
def health() -> dict[str, str]:
    return {
        "status": "ok",
        "service": APP_SERVICE_NAME,
        "version": APP_VERSION,
    }
