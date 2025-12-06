"""
Configuration and settings for the Addoc Backend.
Handles environment variables, logging, and OpenAI client setup.
"""
import os
import sys
import logging
from dotenv import load_dotenv
from openai import AsyncOpenAI

load_dotenv()

# ==========================================
# LOGGING CONFIGURATION
# ==========================================

logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger(__name__)

# Reduce noise from other libraries
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("openai").setLevel(logging.WARNING)

# ==========================================
# OPENAI/OPENROUTER CLIENT
# ==========================================

client = AsyncOpenAI(
    base_url="https://openrouter.ai/api/v1",
    api_key=os.getenv("OPENROUTER_API_KEY"),
)

MODEL_NAME = "openai/gpt-4o-mini"  # Cost-effective conversation agent model
SQL_MODEL = "openai/gpt-4o-mini"  # Dedicated model for SQL generation (must be good at JSON formatting)

