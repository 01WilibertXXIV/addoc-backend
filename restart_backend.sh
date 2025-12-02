#!/bin/bash
# Script to restart backend with clean cache

echo "🔄 Restarting backend with clean cache..."

# Stop backend
pm2 stop addoc-backend 2>/dev/null || true

# Clear Python cache
find . -type d -name __pycache__ -exec rm -r {} + 2>/dev/null || true
find . -name "*.pyc" -delete 2>/dev/null || true

# Start backend
pm2 restart addoc-backend

echo "✅ Backend restarted!"

