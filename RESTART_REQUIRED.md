# ⚠️ RESTART REQUIRED

After updating the schema and code, you **MUST** restart the backend server for changes to take effect.

## Steps to Fix the "no such column: user_message" Error

1. **Stop the backend server** (if running via pm2: `pm2 stop addoc-backend`)
2. **Clear Python cache** (optional but recommended):
   ```bash
   find addoc-backend -type d -name __pycache__ -exec rm -r {} +
   find addoc-backend -name "*.pyc" -delete
   ```
3. **Restart the backend server**:
   ```bash
   pm2 restart addoc-backend
   # OR if running manually:
   cd addoc-backend
   python main.py
   ```

## Why This Happens

Python caches compiled bytecode (`.pyc` files) and the FastAPI server keeps the old code in memory. When you update the code, the server needs to be restarted to load the new version.

## Verification

After restarting, check the logs to ensure:
- No errors about `user_message` column
- New schema functions are being used
- Threads and messages tables are being created correctly

