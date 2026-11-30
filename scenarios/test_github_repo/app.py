"""Simple test app for GitHub Connected App flow."""
from fastapi import FastAPI, HTTPException

app = FastAPI()

@app.get("/")
def home():
    return {"message": "Hello from test app"}

@app.get("/health")
def health():
    return {"status": "ok"}

# Intentional bug for testing
@app.post("/divide")
def divide(a: float, b: float):
    # BUG: No check for division by zero
    return {"result": a / b}
