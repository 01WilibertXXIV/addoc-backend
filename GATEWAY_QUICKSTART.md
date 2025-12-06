# Gateway Quick Start

## 1. Initialize Database (One-time setup)

```bash
python scripts/init_gateway_schema.py
```

## 2. Sync Models from OpenRouter

```bash
python scripts/sync_models.py
```

## 3. Activate Models and Grant Access

```bash
# Activate a model
curl -X PATCH http://localhost:8000/api/v1/admin/models/openai/gpt-4o-mini \
  -H "Content-Type: application/json" \
  -d '{"is_active": true}'

# Grant free tier access
curl -X POST http://localhost:8000/api/v1/admin/access/grant \
  -H "Content-Type: application/json" \
  -d '{"group_id": "free", "model_id": "openai/gpt-4o-mini"}'
```

## 4. Test the Gateway

```bash
# Get available models
curl http://localhost:8000/api/v1/models \
  -H "X-User-Group-Id: free"

# Make a chat completion
curl -X POST http://localhost:8000/api/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "X-User-Id: test-user" \
  -H "X-User-Group-Id: free" \
  -d '{
    "model": "openai/gpt-4o-mini",
    "messages": [{"role": "user", "content": "Hello!"}]
  }'
```

## Key Endpoints

- `GET /api/v1/models` - Get available models for user's group
- `POST /api/v1/chat/completions` - Proxy to OpenRouter with analytics
- `POST /api/v1/analytics/feedback` - Submit user feedback
- `GET /api/v1/admin/models` - Admin: Get all models
- `PATCH /api/v1/admin/models/{model_id}` - Admin: Update model
- `POST /api/v1/admin/access/grant` - Admin: Grant access
- `GET /api/v1/analytics/financial` - Financial metrics
- `GET /api/v1/analytics/quality` - Model quality metrics

See `GATEWAY_SETUP.md` for detailed documentation.

