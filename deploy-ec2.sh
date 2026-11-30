#!/bin/bash
# AegisOps EC2 Deployment Script
# Run this on your Ubuntu EC2 instance

set -e

echo "=== AegisOps EC2 Deployment ==="

# Update system
sudo apt-get update
sudo apt-get install -y docker.io docker-compose git

# Start Docker
sudo systemctl start docker
sudo systemctl enable docker
sudo usermod -aG docker $USER

# Clone repository
if [ ! -d "agentware" ]; then
    git clone https://github.com/ANAND060218/agentware.git
fi

cd agentware

# Create .env file from example
cat > .env << 'EOF'
# === AegisOps Environment Configuration ===
# For EC2 Demo - Judge Access

# --- LLM Provider (Planner) ---
LLM_PROVIDER=bedrock-mantle
LLM_BASE_URL=https://bedrock-mantle.us-east-1.api.aws/v1
LLM_API_KEY=YOUR_BEDROCK_KEY_HERE
LLM_MODEL=zai.glm-5

# --- LLM Provider (Quarantine) ---
QUARANTINE_LLM_PROVIDER=bedrock-mantle
QUARANTINE_LLM_BASE_URL=https://bedrock-mantle.us-east-1.api.aws/v1
QUARANTINE_LLM_API_KEY=YOUR_BEDROCK_KEY_HERE
QUARANTINE_LLM_MODEL=zai.glm-5

# --- Budget Limits ---
AEGIS_MAX_STEPS=50
AEGIS_MAX_TOKENS=200000
AEGIS_MAX_USD=5.00
AEGIS_MAX_WALL_SECONDS=600
AEGIS_MAX_REPAIR_ATTEMPTS=3

# --- Optional Agent Tool Restrictions ---
AEGIS_DISABLED_TOOLS=

# --- Watcher ---
WATCHER_ERROR_THRESHOLD=3
WATCHER_WINDOW_SECONDS=30

# --- Sandbox ---
SANDBOX_MODE=docker
SANDBOX_TIMEOUT_SECONDS=120
SANDBOX_CPU_LIMIT=1.0
SANDBOX_MEMORY_LIMIT=512m
AEGIS_SANDBOX_VOLUME=aegis-sandbox
AEGIS_SANDBOX_WORKSPACE_DIR=/sandbox

# --- Connected App / GitHub ---
AEGIS_REPO_POLL_SECONDS=15

# --- Demo Service ---
DEMO_SERVICE_PORT=8001
DEMO_SERVICE_LOG_PATH=demo-service/logs/payments.log

# --- Server ---
HOST=0.0.0.0
PORT=8000
AEGIS_ADMIN_TOKEN=judge-demo-2024
EOF

echo ""
echo "=== IMPORTANT ==="
echo "Edit .env file and set your LLM_API_KEY and QUARANTINE_LLM_API_KEY"
echo "Then run: sudo docker-compose up --build -d"
echo ""
echo "Admin Token for settings: judge-demo-2024"
echo "Access the app at: http://YOUR_EC2_IP:8000"
