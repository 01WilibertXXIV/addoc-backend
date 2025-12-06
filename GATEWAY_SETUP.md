# OpenRouter LLM Gateway & Analytics Engine - Setup Guide

This guide will help you set up and use the OpenRouter Gateway system.

## Overview

The Gateway acts as a smart proxy between your application and OpenRouter, providing:
- **Model Management**: Hot-swap models via database flags
- **Access Control**: RBAC to restrict premium models to specific user groups
- **Analytics**: Track every token and dollar spent with user sentiment
- **Cost Control**: Markup multipliers and spending limits

## Initial Setup

### 1. Initialize Database Schema

Run the initialization script to create all necessary tables:

```bash
python scripts/init_gateway_schema.py
```

This will:
- Create the `models`, `user_groups`, `group_model_access`, and `analytics_logs` tables
- Create default user groups: `free`, `pro`, `internal_dev`

### 2. Sync Models from OpenRouter

Fetch and sync available models from OpenRouter:

```bash
python scripts/sync_models.py
```

This will:
- Fetch all models from OpenRouter API
- Filter for models that support tools/function calling
- Insert new models (set to inactive by default for safety)
- Update existing models' pricing and metadata

**Note**: New models are set to `is_active = False` by default. You must activate them manually.

### 3. Activate Models and Grant Access

Use the admin API endpoints to:
- Activate models you want to use
- Grant group access to specific models

Example using curl:

```bash
# Activate a model
curl -X PATCH http://localhost:8000/api/v1/admin/models/openai/gpt-4o-mini \
  -H "Content-Type: application/json" \
  -d '{"is_active": true}'

# Grant access to a group
curl -X POST http://localhost:8000/api/v1/admin/access/grant \
  -H "Content-Type: application/json" \
  -d '{"group_id": "free", "model_id": "openai/gpt-4o-mini"}'
```

## API Endpoints

### Public Endpoints

#### GET `/api/v1/models`
Get list of available models for the user's group.

**Headers:**
- `X-User-Group-Id` (optional): User's group ID (defaults to all active models)

**Response:**
```json
{
  "models": [
    {
      "id": "openai/gpt-4o-mini",
      "name": "GPT-4o Mini",
      "description": "...",
      "price_prompt_per_1m": 0.15,
      "price_completion_per_1m": 0.6,
      "is_active": true,
      "supports_tools": true,
      ...
    }
  ]
}
```

#### POST `/api/v1/chat/completions`
Proxy endpoint for OpenRouter chat completions with permission checks and analytics.

**Headers:**
- `X-User-Id` (optional): User ID for analytics
- `X-User-Group-Id` (optional): User's group ID for permission checks

**Request Body:**
```json
{
  "model": "openai/gpt-4o-mini",
  "messages": [
    {"role": "user", "content": "Hello!"}
  ],
  "temperature": 0.7,
  "stream": false
}
```

**Response:**
Same as OpenRouter API, with an additional `request_id` field for feedback tracking.

#### POST `/api/v1/analytics/feedback`
Submit user feedback for a completed request.

**Request Body:**
```json
{
  "request_id": "uuid-from-completion-response",
  "sentiment": 1,
  "comment": "Great answer!"
}
```

**Sentiment values:**
- `1`: Like
- `0`: Neutral
- `-1`: Dislike

### Admin Endpoints

#### GET `/api/v1/admin/models`
Get all models (including inactive) for admin dashboard.

#### PATCH `/api/v1/admin/models/{model_id}`
Update model settings.

**Request Body:**
```json
{
  "is_active": true,
  "display_priority": 10,
  "hidden_alias": "Fast Chat",
  "markup_multiplier": 1.2
}
```

#### POST `/api/v1/admin/access/grant`
Grant a group access to a model.

**Request Body:**
```json
{
  "group_id": "pro",
  "model_id": "anthropic/claude-3-opus"
}
```

#### POST `/api/v1/admin/access/revoke`
Revoke a group's access to a model.

### Analytics Endpoints

#### GET `/api/v1/analytics/financial?days=30`
Get daily financial health metrics.

**Response:**
```json
[
  {
    "report_date": "2024-01-15",
    "cost": 10.50,
    "revenue": 12.60,
    "gross_profit": 2.10
  }
]
```

#### GET `/api/v1/analytics/quality?min_requests=10`
Get model quality metrics (likes vs dislikes).

**Response:**
```json
[
  {
    "model_id": "openai/gpt-4o-mini",
    "total_requests": 150,
    "thumbs_up": 120,
    "thumbs_down": 5,
    "satisfaction_rate": 80.0
  }
]
```

#### GET `/api/v1/analytics/user/{user_id}?days=30`
Get user spending analytics.

## Usage Examples

### Frontend Integration

```javascript
// Get available models
const response = await fetch('http://localhost:8000/api/v1/models', {
  headers: {
    'X-User-Group-Id': 'pro'
  }
});
const { models } = await response.json();

// Make a chat completion request
const completion = await fetch('http://localhost:8000/api/v1/chat/completions', {
  method: 'POST',
  headers: {
    'Content-Type': 'application/json',
    'X-User-Id': 'user123',
    'X-User-Group-Id': 'pro'
  },
  body: JSON.stringify({
    model: 'openai/gpt-4o-mini',
    messages: [{ role: 'user', content: 'Hello!' }],
    stream: false
  })
});

const result = await completion.json();
const requestId = result.request_id;

// Submit feedback
await fetch('http://localhost:8000/api/v1/analytics/feedback', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({
    request_id: requestId,
    sentiment: 1,
    comment: 'Great response!'
  })
});
```

## Database Schema

### Models Table
Stores all available models with pricing, capabilities, and operational flags.

### User Groups Table
User tiers (e.g., "Free", "Pro", "Internal Dev") with optional spending limits.

### Group Model Access Table
Junction table linking groups to models (RBAC).

### Analytics Logs Table
Immutable ledger of every request with token counts, costs, latency, and user feedback.

## Maintenance

### Regular Model Sync

Set up a cron job or scheduled task to sync models periodically:

```bash
# Run daily at 2 AM
0 2 * * * cd /path/to/addoc-backend && python scripts/sync_models.py
```

### Monitoring

Check analytics endpoints regularly to:
- Monitor spending vs revenue
- Identify models with poor user satisfaction
- Track user spending patterns

## Troubleshooting

### Models not appearing
1. Check if models are synced: `python scripts/sync_models.py`
2. Check if models are active: `GET /api/v1/admin/models`
3. Check group access: Verify `group_model_access` table

### Permission denied errors
1. Verify model is active
2. Verify group has access to the model
3. Check user's group_id header

### Analytics not logging
- Check database connection
- Verify `analytics_logs` table exists
- Check application logs for errors

## Security Considerations

- **Admin endpoints**: Should be protected with authentication/authorization middleware
- **User groups**: Implement proper user authentication to determine user's group
- **API keys**: Keep `OPENROUTER_API_KEY` secure in environment variables

## Next Steps

1. Implement authentication middleware for admin endpoints
2. Add rate limiting per user group
3. Set up automated alerts for high spending
4. Build admin dashboard UI
5. Implement failover logic for model failures

