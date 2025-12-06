import math
import json
import logging

logger = logging.getLogger(__name__)

def safe_json_dumps(obj, **kwargs):
    """
    A wrapper around json.dumps that safely handles floating point special values
    (NaN, Infinity, -Infinity) which are not standard JSON.
    It replaces them with None (null in JSON) or 0.
    """
    def _handle_special_floats(o):
        if isinstance(o, float):
            if math.isnan(o):
                logger.warning("Found NaN in data, replacing with None")
                return None
            if math.isinf(o):
                logger.warning(f"Found Infinity in data ({o}), replacing with None")
                return None
        if isinstance(o, dict):
            return {k: _handle_special_floats(v) for k, v in o.items()}
        if isinstance(o, list):
            return [_handle_special_floats(v) for v in o]
        return o

    try:
        # First try standard dump (fast path)
        # We use allow_nan=False to force an error if NaN is present, 
        # so we can catch it and handle it.
        return json.dumps(obj, allow_nan=False, **kwargs)
    except ValueError:
        # If standard dump failed due to NaN/Infinity, use the safe handler
        # We need to process the object recursively to fix the values
        safe_obj = _handle_special_floats(obj)
        return json.dumps(safe_obj, **kwargs)
    except Exception as e:
        logger.error(f"Error in safe_json_dumps: {e}")
        # Fallback: try default lenient dump which produces non-standard JSON (NaN)
        # This is risky for some parsers but better than crashing here
        return json.dumps(obj, **kwargs)

