from fastapi import FastAPI

app = FastAPI(title="AI Freelance Radar", version="0.1.0")


@app.get("/health")
async def health_check():
    return {"status": "ok"}
