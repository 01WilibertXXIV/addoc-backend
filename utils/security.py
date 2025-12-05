"""
SQL security validation utilities.
"""
import re
import logging

logger = logging.getLogger(__name__)


def validate_sql_safety(query: str) -> bool:
    """Validates SQL query for safety - blocks destructive operations."""
    if not query:
        return True
    
    q_upper = query.upper().strip()
    
    # Block destructive keywords
    forbidden = ["DROP", "DELETE", "INSERT", "UPDATE", "ALTER", "TRUNCATE", "GRANT", "REVOKE", "PRAGMA", "VACUUM"]
    for word in forbidden:
        if re.search(r'\b' + word + r'\b', q_upper):
            logger.warning(f"Blocked unsafe keyword: {word}")
            return False
    
    # Must start with SELECT or WITH
    if not (q_upper.startswith("SELECT") or q_upper.startswith("WITH")):
        logger.warning("Query must start with SELECT or WITH")
        return False
    
    # CTE completeness check - WITH must have a final SELECT
    if q_upper.startswith("WITH"):
        # Remove comments
        clean = re.sub(r'--.*?$', '', query, flags=re.MULTILINE)
        clean = re.sub(r'/\*.*?\*/', '', clean, flags=re.DOTALL)
        clean_upper = clean.upper().strip()
        
        select_count = len(re.findall(r'\bSELECT\b', clean_upper))
        if select_count < 2:
            logger.warning(f"Incomplete CTE: need 2+ SELECTs, found {select_count}")
            return False
        
        # Check final SELECT has FROM
        last_select = clean_upper.rfind('SELECT')
        if last_select != -1:
            after = clean[last_select + 6:]
            if not re.search(r'\bFROM\b', after, re.IGNORECASE):
                logger.warning("CTE final SELECT missing FROM clause")
                return False
    
    return True

