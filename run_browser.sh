#!/bin/bash
echo "=== InfraProfile AI – Browser Mode ==="
echo ""

# Check Python
if ! command -v python3 &>/dev/null; then
    echo "ERROR: Python 3 not found."
    exit 1
fi

# Install deps if needed
pip3 install -r requirements.txt --break-system-packages -q 2>/dev/null || true

# Find free port
PORT=8700
while lsof -Pi :$PORT -sTCP:LISTEN -t >/dev/null 2>&1; do
    PORT=$((PORT+1))
done

echo "Starting backend on port $PORT..."
cd backend
python3 -m uvicorn main:app --host 127.0.0.1 --port $PORT &
BACKEND_PID=$!
cd ..

echo "Waiting for backend..."
for i in $(seq 1 20); do
    if curl -s http://127.0.0.1:$PORT/health >/dev/null 2>&1; then
        break
    fi
    sleep 0.5
done

# Patch port into HTML
HTML_TMP="/tmp/infraprofile_app_$PORT.html"
sed "s|const API = 'http://localhost:[0-9]*'|const API = 'http://127.0.0.1:$PORT'|g; \
     s|const API = 'http://localhost'|const API = 'http://127.0.0.1:$PORT'|g" \
    frontend/index.html > "$HTML_TMP"

echo ""
echo "Opening InfraProfile AI in browser..."
echo "URL: http://127.0.0.1:$PORT"
echo ""

# Open browser
if command -v xdg-open &>/dev/null; then
    xdg-open "$HTML_TMP"
elif command -v open &>/dev/null; then
    open "$HTML_TMP"
else
    echo "Please open in browser: $HTML_TMP"
fi

echo "Press Ctrl+C to stop the server"
wait $BACKEND_PID
