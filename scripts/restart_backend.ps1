# PowerShell script to restart backend with clean cache

Write-Host "🔄 Restarting backend with clean cache..." -ForegroundColor Cyan

# Stop backend
pm2 stop addoc-backend 2>$null

# Clear Python cache
Get-ChildItem -Path . -Recurse -Filter "__pycache__" -Directory | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Get-ChildItem -Path . -Recurse -Filter "*.pyc" -File | Remove-Item -Force -ErrorAction SilentlyContinue

# Start backend
pm2 restart addoc-backend

Write-Host "✅ Backend restarted!" -ForegroundColor Green

