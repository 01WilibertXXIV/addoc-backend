#!/bin/bash
cd /home/wilibertxxiv/my-web-app/backend
./venv/bin/uvicorn main:app --host 0.0.0.0 --port 8000
