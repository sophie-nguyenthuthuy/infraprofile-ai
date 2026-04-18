#!/bin/bash
set -e
echo "=== InfraProfile AI – Desktop Setup ==="
echo ""

# Check Python
if ! command -v python3 &>/dev/null; then
    echo "ERROR: Python 3 not found. Install from https://python.org"
    exit 1
fi
echo "Python: $(python3 --version)"

# Install Python deps
echo ""
echo "Installing Python dependencies..."
pip3 install -r requirements.txt --break-system-packages -q || \
pip3 install -r requirements.txt -q || \
python3 -m pip install -r requirements.txt -q
echo "Python deps OK"

# Check Node.js
if ! command -v node &>/dev/null; then
    echo ""
    echo "Node.js not found. Options:"
    echo "  1. Install Node.js from https://nodejs.org (recommended)"
    echo "  2. Run in browser mode: ./run_browser.sh"
    exit 1
fi
echo "Node.js: $(node --version)"

# Install Electron
echo ""
echo "Installing Electron..."
npm install --prefer-offline 2>/dev/null || npm install
echo "Electron OK"

# Launch
echo ""
echo "Starting InfraProfile AI..."
npm start
