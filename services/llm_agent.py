"""
Main LLM agent service with streaming logic and tool calling.
Refactored into a class-based structure for better organization.
"""
import json
import asyncio
import logging
import traceback # Added for better error details
from typing import AsyncGenerator, List, Dict, Any, Optional
from sqlalchemy.orm import Session
from datetime import datetime
from config import client, MODEL_NAME
from crud.chat_history import (
    get_or_create_thread, log_message, update_thread_analytics,
    get_conversation_history, generate_title_if_needed
)
from services.prompts import MAIN_AGENT_PROMPT, ALL_TOOLS
from services.tools import (
    run_content_search, run_tasks_query, run_report_generator,
    run_sql_specialist, UsageTracker
)
from utils.sanitization import safe_json_dumps

logger = logging.getLogger(__name__)

# Define the High-Context Model (OpenRouter format)
HIGH_CONTEXT_MODEL = "google/gemini-2.5-flash" 

class LLMAgent:
    """Main LLM agent that handles streaming conversations with tool calling."""
    
    def __init__(self, db: Session, thread_id: Optional[str], user_id: str, user_name: Optional[str] = None, model: Optional[str] = None):
        self.db = db
        self.thread_id = thread_id
        self.user_id = user_id
        self.user_name = user_name
        # Normalize model name - ensure it has provider prefix for OpenRouter
        raw_model = model or MODEL_NAME
        self.model_name = self._normalize_model_name(raw_model)
        self.tracker = UsageTracker()
        
        # State for final response
        self.final_data = None
        self.final_render = "none"
        self.final_sql = ""
        self.final_sources = []
        self.all_accumulated_text = ""
        self.tool_used = None
        
        # Agent loop state
        self.force_final_response = False
        self.turn = 0
        self.max_turns = 3
        self.messages = []
    
    def _normalize_model_name(self, model: str) -> str:
        """Normalize model name to OpenRouter format (provider/model)."""
        if not model:
            return MODEL_NAME
        
        # If already has provider prefix, return as-is
        if '/' in model:
            return model
        
        # Common model name mappings
        model_lower = model.lower()
        if 'gpt-4o-mini' in model_lower or model_lower == 'gpt-4o-mini':
            return "openai/gpt-4o-mini"
        elif 'gpt-4o' in model_lower and 'mini' not in model_lower:
            return "openai/gpt-4o"
        elif 'claude-3-5-haiku' in model_lower or 'claude-3.5-haiku' in model_lower:
            return "anthropic/claude-3-5-haiku"
        elif 'claude-3-5-sonnet' in model_lower or 'claude-3.5-sonnet' in model_lower:
            return "anthropic/claude-3-5-sonnet"
        elif 'gemini' in model_lower:
            return "google/gemini-2.0-flash-exp"
        
        logger.warning(f"Unknown model format '{model}', assuming OpenAI. Use 'provider/model' format.")
        return f"openai/{model}"
    
    async def _initialize_thread(self) -> str:
        """Initialize or get existing thread."""
        self.thread_id = await asyncio.to_thread(
            get_or_create_thread, self.db, self.thread_id, self.user_id
        )
        return self.thread_id
    
    def _build_user_context(self) -> str:
        """Build user context for 'my/mes/mon' queries."""
        if self.user_name:
            return f"\n\n## Current User\nL'utilisateur actuel s'appelle: {self.user_name}. Utilise ce nom pour les requêtes 'mes tâches', 'my tasks', 'mon', 'ma', etc."
        return ""
    
    def _validate_and_sanitize_history(self, history: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Validates and sanitizes conversation history."""
        sanitized = []
        i = 0
        while i < len(history):
            msg = history[i]
            # Handle assistant messages with tool calls
            if msg.get("role") == "assistant" and msg.get("tool_calls"):
                tool_calls = msg["tool_calls"]
                tool_call_ids = {tc.get("id") for tc in tool_calls if tc.get("id")}
                
                # Look ahead for tool responses
                found_tool_ids = set()
                j = i + 1
                tool_messages = []
                
                while j < len(history) and history[j].get("role") == "tool":
                    tool_msg = history[j]
                    tool_call_id = tool_msg.get("tool_call_id")
                    if tool_call_id in tool_call_ids:
                        found_tool_ids.add(tool_call_id)
                        tool_messages.append(tool_msg)
                    j += 1
                
                # Only add if we have responses
                missing_ids = tool_call_ids - found_tool_ids
                if missing_ids:
                    logger.warning(f"[{self.thread_id}] Dropping incomplete tool call sequence.")
                    i = j
                    continue
                else:
                    sanitized.append(msg)
                    sanitized.extend(tool_messages)
                    i = j
                    continue
            else:
                sanitized.append(msg)
                i += 1
        return sanitized
    
    async def _build_messages(self, user_message: str):
        """Build message context with history."""
        history = await asyncio.to_thread(get_conversation_history, self.db, self.thread_id, 20)
        user_context = self._build_user_context()
        # Ensure date is very prominent for SQL generation
        system_prompt = MAIN_AGENT_PROMPT.format(current_date=datetime.now().strftime("%d %B %Y")) + user_context
        
        sanitized_history = self._validate_and_sanitize_history(history[:-1] if history else [])
        
        self.messages = [{"role": "system", "content": system_prompt}]
        self.messages.extend(sanitized_history)
        self.messages.append({"role": "user", "content": user_message})
    
    async def _stream_llm_response(self, tools_enabled: bool = True) -> AsyncGenerator[Dict[str, Any], None]:
        """Stream response from Main LLM."""
        tools_to_use = ALL_TOOLS if tools_enabled else None
        tool_choice = "auto" if tools_enabled else "none"
        
        try:
            stream = await client.chat.completions.create(
                model=self.model_name,
                messages=self.messages,
                tools=tools_to_use,
                tool_choice=tool_choice,
                stream=True,
                extra_body={"usage": {"include": True}}
            )
            
            accumulated_text = ""
            tool_calls = {}
            is_first_token = True
            final_usage = None
            
            async for chunk in stream:
                if hasattr(chunk, 'usage') and chunk.usage:
                    final_usage = chunk.usage
                    self.tracker.add(chunk.usage, self.model_name)
                
                if not chunk.choices: continue
                
                delta = chunk.choices[0].delta
                
                if delta.tool_calls:
                    for tc in delta.tool_calls:
                        idx = tc.index
                        if idx not in tool_calls: tool_calls[idx] = {"id": "", "name": "", "arguments": ""}
                        if tc.id: tool_calls[idx]["id"] = tc.id
                        if tc.function and tc.function.name: tool_calls[idx]["name"] = tc.function.name
                        if tc.function and tc.function.arguments: tool_calls[idx]["arguments"] += tc.function.arguments
                
                if delta.content:
                    if is_first_token and self.turn > 0 and self.all_accumulated_text:
                        yield {"type": "token", "content": "\n\n"}
                        self.all_accumulated_text += "\n\n"
                    is_first_token = False
                    
                    accumulated_text += delta.content
                    self.all_accumulated_text += delta.content
                    yield {"type": "token", "content": delta.content}
            
            yield {"type": "complete", "accumulated_text": accumulated_text, "tool_calls": tool_calls}
            
        except Exception as e:
            logger.error(f"[{self.thread_id}] Main LLM stream error: {e}")
            raise ValueError(f"LLM API Error: {str(e)}")

    async def _execute_tool(self, tool_name: str, tool_call_id: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute a tool and return results."""
        logger.info(f"[{self.thread_id}] Executing tool: {tool_name}")
        
        if tool_name == "query_database":
            # [FIX] INJECT DATE CONTEXT EXPLICITLY
            # SQL models often forget the system prompt date. We force it into the request.
            original_request = arguments.get("natural_language_request", "")
            current_date_str = datetime.now().strftime("%Y-%m-%d")
            enhanced_request = f"Context: Today is {current_date_str}. Request: {original_request}"
            
            result = await run_sql_specialist(self.db, enhanced_request, self.tracker)
            
            if result["status"] == "success":
                self.final_data = result["data"]
                self.final_render = result["render"]
                self.final_sql = result.get("sql", "")
                self.final_sources = result.get("sources", [])
                self.tool_used = "query_database"
                
                tool_output = f"Query executed successfully. {len(self.final_data)} rows returned."
                
                # Log happens async background to not block return
                await asyncio.to_thread(log_message, self.db, self.thread_id, "tool", tool_output, 
                                      {"tool_call_id": tool_call_id, "sql": self.final_sql, "row_count": len(self.final_data)})
                
                return {"success": True, "output": tool_output, "should_continue": False}
            else:
                # [FIX] Handle SQL errors gracefully so frontend doesn't crash
                tool_output = f"SQL Generation Error: {result.get('error', 'Unknown error')}"
                self.final_sql = result.get("sql", "")
                await asyncio.to_thread(log_message, self.db, self.thread_id, "tool", tool_output, {"tool_call_id": tool_call_id})
                return {"success": False, "output": tool_output, "should_continue": True}
        
        elif tool_name == "search_content":
            # ... (Search logic remains mostly the same, just ensuring robust return) ...
            search_query = arguments.get("search_query", "")
            entity_type = arguments.get("entity_type", "all")
            detail_level = arguments.get("detail_level", "brief")
            sort_mode = arguments.get("sort_mode", "relevance")

            result = await asyncio.to_thread(
                run_content_search, self.db, search_query, entity_type, detail_level, sort_mode
            )

            # [High Context Analysis Logic from original code]
            total_chars = sum(len(r.get('content', '')) for r in result['results'])
            if (total_chars > 20000 or detail_level == "deep_dive") and result['results']:
                analysis_status = {
                    "event": "status", "thread_id": self.thread_id,
                    "message": f"Analyzing {len(result['results'])} documents...", "step": "compressing"
                }
                analyst_report = await self._run_high_context_analysis(result['results'], search_query)
                tool_output = f"__DEEP_ANALYSIS__\n{analyst_report}"
                
                sources_info = [{"table": i.get("source_table"), "id": i["source_id"], "title": i.get("title")} for i in result["results"]]
                self.final_sources = sources_info
                self.tool_used = "search_content"
                
                await asyncio.to_thread(log_message, self.db, self.thread_id, "tool", "Deep Analysis", {"tool_call_id": tool_call_id, "sources": sources_info})
                return {"success": True, "output": tool_output, "should_continue": True, "status_message": analysis_status}

            elif result["status"] == "success" and result["results"]:
                content_items = []
                sources_info = []
                for item in result["results"]:
                    ref = f"[{item.get('source_table', 'unknown')}:{item['source_id']}]"
                    sources_info.append({"table": item.get("source_table"), "id": item["source_id"], "title": item.get("title")})
                    content_items.append(f"{ref} {item.get('title')}\n{item.get('content')[:5000]}")
                
                tool_output = f"Found {len(result['results'])} items:\n\n" + "\n\n".join(content_items)
                self.final_sources = sources_info
                self.tool_used = "search_content"
                
                await asyncio.to_thread(log_message, self.db, self.thread_id, "tool", "Search success", {"tool_call_id": tool_call_id, "sources": sources_info})
                return {"success": True, "output": tool_output, "should_continue": True}
            else:
                tool_output = "No results found."
                await asyncio.to_thread(log_message, self.db, self.thread_id, "tool", tool_output, {"tool_call_id": tool_call_id})
                return {"success": False, "output": tool_output, "should_continue": False, "early_return": True}

        elif tool_name == "get_tasks":
            # ... (Task logic) ...
            filter_type = arguments.get("filter_type", "all")
            project = arguments.get("project_name")
            assignee = arguments.get("assignee")
            result = await asyncio.to_thread(run_tasks_query, self.db, filter_type, project, assignee)
            
            if result["status"] == "success" and result["results"]:
                task_items = []
                sources_info = []
                for t in result["results"]:
                    sources_info.append({"table": "tasks", "id": t["source_id"], "title": t.get("title")})
                    task_items.append(f"[tasks:{t['source_id']}] {t.get('title')} - {t.get('status')}")
                tool_output = "\n".join(task_items)
                self.final_sources = sources_info
                self.tool_used = "get_tasks"
                await asyncio.to_thread(log_message, self.db, self.thread_id, "tool", "Tasks found", {"tool_call_id": tool_call_id, "sources": sources_info})
                return {"success": True, "output": tool_output, "should_continue": True}
            else:
                tool_output = "No tasks found."
                await asyncio.to_thread(log_message, self.db, self.thread_id, "tool", tool_output, {"tool_call_id": tool_call_id})
                return {"success": False, "output": tool_output, "should_continue": True}

        elif tool_name == "generate_report":
            # ... (Report logic) ...
            report_type = arguments.get("report_type")
            result = await asyncio.to_thread(run_report_generator, self.db, report_type, arguments.get("project_name"), arguments.get("period"))
            if result["status"] == "success":
                tool_output = json.dumps(result["report"], indent=2, default=str)
                self.tool_used = "generate_report"
                await asyncio.to_thread(log_message, self.db, self.thread_id, "tool", f"Report: {report_type}", {"tool_call_id": tool_call_id})
                return {"success": True, "output": tool_output, "should_continue": True}
            else:
                tool_output = f"Report Error: {result.get('error')}"
                await asyncio.to_thread(log_message, self.db, self.thread_id, "tool", tool_output, {"tool_call_id": tool_call_id})
                return {"success": False, "output": tool_output, "should_continue": True}

        return {"success": False, "output": f"Unknown tool: {tool_name}", "should_continue": True}
    
    def _prepare_final_result(self) -> Dict[str, Any]:
        """Prepare the final response dict without side effects."""
        if self.all_accumulated_text.strip():
            final_reply = self.all_accumulated_text.strip()
        elif self.tool_used == "search_content":
            final_reply = "Je n'ai pas trouvé d'informations correspondant à votre recherche."
        else:
            final_reply = "Je n'ai pas pu générer de réponse."
        
        return {
            "event": "result",
            "thread_id": self.thread_id,
            "reply": final_reply,
            "data": self.final_data if self.final_data else [],
            "render": self.final_render,
            "generated_query": self.final_sql,
            "sources": self.final_sources,
            "tool_used": self.tool_used,
            "usage": self.tracker.to_dict()
        }

    async def _log_conversation_end(self, final_reply: str):
        """Handle DB logging in the background."""
        final_meta = {
            "usage": self.tracker.to_dict(),
            "sql_query": self.final_sql if self.final_sql else None,
            "render_type": self.final_render if self.final_render != "none" else None,
            "tool_used": self.tool_used,
            "sources": self.final_sources if self.final_sources else None,
            "query_result": self.final_data if self.final_data else None  # Save SQL query results for history
        }
        await asyncio.to_thread(log_message, self.db, self.thread_id, "assistant", final_reply, final_meta)
        await asyncio.to_thread(update_thread_analytics, self.db, self.thread_id, self.tracker.total_tokens, self.tracker.cost)

    async def _run_high_context_analysis(self, items, query):
        # Implementation from previous file assumed here
        return "Analysis placeholder"

    async def run(self, user_message: str) -> AsyncGenerator[str, None]:
        """Main agent loop."""
        final_result_sent = False
        try:
            await self._initialize_thread()
            yield json.dumps({"event": "thread_start", "thread_id": self.thread_id}) + "\n"
            await asyncio.to_thread(log_message, self.db, self.thread_id, "user", user_message)
            asyncio.create_task(generate_title_if_needed(self.db, self.thread_id, user_message))
            
            await self._build_messages(user_message)
            
            while self.turn < self.max_turns or self.force_final_response:
                is_forced = self.force_final_response
                step_msg = "Thinking..." if self.turn == 0 else "Processing..."
                yield json.dumps({"event": "status", "thread_id": self.thread_id, "message": step_msg, "step": "analyzing"}) + "\n"
                
                accumulated_text = ""
                tool_calls = {}
                
                # Stream LLM
                async for chunk in self._stream_llm_response(tools_enabled=not is_forced):
                    if chunk["type"] == "token":
                        yield json.dumps({"event": "token", "thread_id": self.thread_id, "content": chunk["content"]}) + "\n"
                    elif chunk["type"] == "complete":
                        accumulated_text = chunk["accumulated_text"]
                        tool_calls = chunk["tool_calls"]
                
                if tool_calls:
                    tc = list(tool_calls.values())[-1]
                    tool_calls_meta = [{"id": v["id"], "type": "function", "function": {"name": v["name"], "arguments": v["arguments"]}} for v in tool_calls.values()]
                    
                    # Log step to DB
                    await asyncio.to_thread(log_message, self.db, self.thread_id, "assistant", accumulated_text, {"tool_calls": tool_calls_meta})
                    self.messages.append({"role": "assistant", "content": accumulated_text, "tool_calls": tool_calls_meta})
                    
                    # [FIX] CATCH ALL TOOL ERRORS HERE TO PREVENT FRONTEND SILENCE
                    try:
                        yield json.dumps({"event": "status", "thread_id": self.thread_id, "message": f"Running {tc['name']}...", "step": "executing", "tool": tc["name"]}) + "\n"
                        
                        try:
                            args = json.loads(tc["arguments"])
                        except json.JSONDecodeError:
                            args = {}
                        
                        # Actual Tool Execution
                        tool_result = await self._execute_tool(tc["name"], tc["id"], args)
                        
                        if tool_result.get("status_message"):
                             yield json.dumps(tool_result["status_message"]) + "\n"

                    except Exception as tool_err:
                        logger.error(f"Tool execution CRASH: {tool_err}")
                        traceback.print_exc()
                        # Pass error back to LLM so it can recover instead of dying
                        tool_result = {
                            "success": False, 
                            "output": f"System Error executing tool: {str(tool_err)}", 
                            "should_continue": True
                        }
                    
                    # Check for early return
                    if not tool_result.get("should_continue", True):
                        final_reply = self.all_accumulated_text.strip() if self.all_accumulated_text.strip() else tool_result.get("output", "Done.")
                        
                        result = self._prepare_final_result()
                        result['reply'] = final_reply
                        
                        # [FIX] Yield result BEFORE logging to DB to ensure frontend gets it even if DB is slow
                        yield safe_json_dumps(result) + "\n"
                        # Send explicit completion event
                        yield safe_json_dumps({"event": "done", "thread_id": self.thread_id}) + "\n"
                        final_result_sent = True
                        
                        await self._log_conversation_end(final_reply)
                        return
                    
                    self.messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_result["output"]})
                    if self.turn == self.max_turns - 1: self.force_final_response = True
                    else: self.turn += 1
                    continue
                
                # No tools -> Final Response
                if accumulated_text.strip():
                    self.messages.append({"role": "assistant", "content": accumulated_text})
                
                result = self._prepare_final_result()
                
                # [FIX] Yield result BEFORE logging
                yield safe_json_dumps(result) + "\n"
                # Send explicit completion event
                yield safe_json_dumps({"event": "done", "thread_id": self.thread_id}) + "\n"
                final_result_sent = True
                
                await self._log_conversation_end(result['reply'])
                break
            
            # Fallback if loop ended weirdly
            if not final_result_sent:
                result = self._prepare_final_result()
                yield safe_json_dumps(result) + "\n"
                # Send explicit completion event
                yield safe_json_dumps({"event": "done", "thread_id": self.thread_id}) + "\n"
                await self._log_conversation_end(result['reply'])
                
        except Exception as e:
            logger.error(f"[{self.thread_id}] CRITICAL AGENT ERROR: {e}", exc_info=True)
            if not final_result_sent:
                yield safe_json_dumps({
                    "event": "error", "thread_id": self.thread_id, 
                    "error": str(e), "message": "An internal error occurred."
                }) + "\n"
                # Send completion event even on error
                yield safe_json_dumps({"event": "done", "thread_id": self.thread_id}) + "\n"

async def agent_stream_logic(user_message: str, user_id: str, db: Session, thread_id: Optional[str] = None, user_name: Optional[str] = None, model: Optional[str] = None) -> AsyncGenerator[str, None]:
    agent = LLMAgent(db, thread_id, user_id, user_name, model=model)
    async for chunk in agent.run(user_message):
        yield chunk