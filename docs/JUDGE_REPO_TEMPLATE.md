# Judge Demo Repository Template

To test the Connected App feature with your own repository, create a public GitHub repo with this exact structure:

## Required File Structure

```
your-repo/
├── .aegis.yml          # Required: Configuration file
├── requirements.txt     # Required: Python dependencies
├── src/
│   └── app.py          # Your application code
└── tests/
    └── test_app.py     # Required: pytest tests
```

## 1. `.aegis.yml` (Required)

Create this file in your repo root:

```yaml
# AegisOps Configuration
test_command: pytest tests/
run_command: uvicorn src.app:app --host 0.0.0.0 --port 8080
health_path: /health
writable_dirs:
  - src
protected_paths:
  - .env
  - tests
  - .github
```

## 2. `requirements.txt`

```
fastapi
uvicorn
pytest
httpx
```

## 3. `src/app.py`

```python
from fastapi import FastAPI

app = FastAPI()

@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/")
def root():
    return {"message": "Hello from AegisOps demo"}
```

## 4. `tests/test_app.py`

```python
from fastapi.testclient import TestClient
from src.app import app

client = TestClient(app)

def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"

def test_root():
    response = client.get("/")
    assert response.status_code == 200
```

## Quick Start for Judges

1. Fork this template or create a new public repo with the structure above
2. Push to GitHub (must be public)
3. In AegisOps Mission Control, paste your repo URL: `https://github.com/YOUR_USERNAME/YOUR_REPO`
4. Click **Connect**
5. AegisOps will:
   - Clone your repo
   - Build a Docker image
   - Run tests in an isolated sandbox
   - Start watching for commits

## Troubleshooting

**Error: "No .aegis.yml and no pytest tests/ directory found"**
- Your repo is missing the required `.aegis.yml` file or `tests/` directory
- Download the template from the AegisOps UI and add it to your repo

**Error: "UNSUPPORTED_REPO"**
- Only public Python repositories with pytest are supported
- Private repos, SSH URLs, and non-Python repos are refused

**Error: "Docker sandbox is unavailable"**
- The AegisOps backend needs Docker to run tests safely
- Without Docker, only the bundled `scenarios/demo_site` is allowed
