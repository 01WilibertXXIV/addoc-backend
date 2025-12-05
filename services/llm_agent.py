"""
Main LLM agent service with streaming logic and tool calling.
Refactored into a class-based structure for better organization.
"""
import json
import asyncio
import logging
from typing import AsyncGenerator, List, Dict, Any, Optional
from sqlalchemy.orm import Session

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


class LLMAgent:
    """Main LLM agent that handles streaming conversations with tool calling."""
    
    def __init__(self, db: Session, thread_id: Optional[str], user_id: str, user_name: Optional[str] = None):
        self.db = db
        self.thread_id = thread_id
        self.user_id = user_id
        self.user_name = user_name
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
    
    async def _build_messages(self, user_message: str):
        """Build message context with history."""
        history = await asyncio.to_thread(get_conversation_history, self.db, self.thread_id, 20)
        user_context = self._build_user_context()
        system_prompt = MAIN_AGENT_PROMPT + user_context
        
        self.messages = [{"role": "system", "content": system_prompt}]
        self.messages.extend(history[:-1] if history else [])  # Exclude the just-logged user message
        self.messages.append({"role": "user", "content": user_message})
    
    async def _stream_llm_response(self, tools_enabled: bool = True) -> AsyncGenerator[Dict[str, Any], None]:
        """Stream response from LLM."""
        tools_to_use = ALL_TOOLS if tools_enabled else None
        tool_choice = "auto" if tools_enabled else "none"
        
        logger.info(f"[{self.thread_id}] Calling LLM with {len(self.messages)} messages, tools_enabled={tools_enabled}")
        
        try:
            stream = await client.chat.completions.create(
                model=MODEL_NAME,
                messages=self.messages,
                tools=tools_to_use,
                tool_choice=tool_choice,
                stream=True,
                extra_body={"usage": {"include": True}}
            )
            
            accumulated_text = ""
            tool_calls = {}
            is_first_token = True
            
            async for chunk in stream:
                # Track usage
                if hasattr(chunk, 'usage') and chunk.usage:
                    self.tracker.add(chunk.usage, MODEL_NAME)
                
                if not chunk.choices:
                    continue
                
                delta = chunk.choices[0].delta
                
                # Accumulate tool calls
                if delta.tool_calls:
                    for tc in delta.tool_calls:
                        idx = tc.index
                        if idx not in tool_calls:
                            tool_calls[idx] = {"id": "", "name": "", "arguments": ""}
                        if tc.id:
                            tool_calls[idx]["id"] = tc.id
                        if tc.function and tc.function.name:
                            tool_calls[idx]["name"] = tc.function.name
                        if tc.function and tc.function.arguments:
                            tool_calls[idx]["arguments"] += tc.function.arguments
                
                # Stream text tokens
                if delta.content:
                    # Add newline separator before first token of subsequent turns
                    if is_first_token and self.turn > 0 and self.all_accumulated_text:
                        yield {"type": "token", "content": "\n\n"}
                        self.all_accumulated_text += "\n\n"
                    is_first_token = False
                    
                    accumulated_text += delta.content
                    self.all_accumulated_text += delta.content
                    yield {"type": "token", "content": delta.content}
            
            # Return accumulated data
            yield {
                "type": "complete",
                "accumulated_text": accumulated_text,
                "tool_calls": tool_calls
            }
            
        except Exception as e:
            logger.error(f"[{self.thread_id}] LLM call failed: {e}")
            import traceback
            logger.error(traceback.format_exc())
            raise
    
    async def _execute_tool(self, tool_name: str, tool_call_id: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute a tool and return results."""
        logger.info(f"[{self.thread_id}] Executing tool: {tool_name}")
        
        if tool_name == "query_database":
            request = arguments.get("natural_language_request", "")
            result = await run_sql_specialist(self.db, request, self.tracker)
            
            if result["status"] == "success":
                self.final_data = result["data"]
                self.final_render = result["render"]
                self.final_sql = result.get("sql", "")
                self.final_sources = result.get("sources", [])
                self.tool_used = "query_database"
                
                tool_output = f"Query executed successfully. {len(self.final_data)} rows returned."
                await asyncio.to_thread(
                    log_message, self.db, self.thread_id, "tool", tool_output,
                    {"tool_call_id": tool_call_id, "sql": self.final_sql, "row_count": len(self.final_data)}
                )
                return {"success": True, "output": tool_output, "should_continue": False}
            else:
                tool_output = f"Error: {result.get('error', 'Unknown error')}"
                self.final_sql = result.get("sql", "")
                await asyncio.to_thread(
                    log_message, self.db, self.thread_id, "tool", tool_output,
                    {"tool_call_id": tool_call_id}
                )
                return {"success": False, "output": tool_output, "should_continue": True}
        
        elif tool_name == "search_content":
            search_query = arguments.get("search_query", "")
            entity_type = arguments.get("entity_type", "all")
            
            result = await asyncio.to_thread(run_content_search, self.db, search_query, entity_type)
            
            if result["status"] == "success" and result["results"]:
                # Format results for agent
                content_items = []
                sources_info = []
                
                for item in result["results"]:
                    source_ref = f"[{item['source_table']}:{item['source_id']}]"
                    sources_info.append({
                        "table": item["source_table"],
                        "id": item["source_id"],
                        "title": item.get("title", "")
                    })
                    
                    if item["source_table"] == "projects":
                        content_items.append(f"{source_ref} PROJECT '{item.get('title', 'Untitled')}' - Status: {item.get('status', 'N/A')}\n{item.get('content', '')}")
                    elif item["source_table"] == "notes":
                        date_str = item.get('date', item.get('last_edited', ''))
                        content_items.append(f"{source_ref} NOTE '{item.get('title', 'Untitled')}' ({date_str})\n{item.get('content', '')}")
                    elif item["source_table"] == "contacts":
                        content_items.append(f"{source_ref} CONTACT '{item.get('title', '')}' - {item.get('job_title', '')} ({item.get('type', '')})")
                
                tool_output = f"Found {len(result['results'])} items:\n\n" + "\n\n---\n\n".join(content_items)
                self.final_sources = sources_info
                self.tool_used = "search_content"
                
                await asyncio.to_thread(
                    log_message, self.db, self.thread_id, "tool", f"Search returned {len(result['results'])} items",
                    {"tool_call_id": tool_call_id, "sources": sources_info}
                )
                return {"success": True, "output": tool_output, "should_continue": True}
            else:
                # No results - return early
                tool_output = f"No results found for '{search_query}'."
                await asyncio.to_thread(
                    log_message, self.db, self.thread_id, "tool", tool_output,
                    {"tool_call_id": tool_call_id}
                )
                return {"success": False, "output": tool_output, "should_continue": False, "early_return": True}
        
        elif tool_name == "get_tasks":
            filter_type = arguments.get("filter_type", "all")
            project_name = arguments.get("project_name")
            assignee = arguments.get("assignee") or self.user_name
            
            result = await asyncio.to_thread(run_tasks_query, self.db, filter_type, project_name, assignee)
            
            if result["status"] == "success" and result["results"]:
                task_items = []
                sources_info = []
                
                for task in result["results"]:
                    source_ref = f"[tasks:{task['source_id']}]"
                    sources_info.append({
                        "table": "tasks",
                        "id": task["source_id"],
                        "title": task.get("title", "")
                    })
                    
                    due_str = f"Due: {task.get('due_date', 'No date')}" if task.get('due_date') else "No due date"
                    task_items.append(f"{source_ref} TASK '{task.get('title', 'Untitled')}' - {task.get('status', 'N/A')} ({due_str})")
                
                tool_output = f"Found {len(result['results'])} tasks:\n\n" + "\n".join(task_items)
                self.final_sources = sources_info
                self.tool_used = "get_tasks"
                
                await asyncio.to_thread(
                    log_message, self.db, self.thread_id, "tool", f"Tasks returned {len(result['results'])} items",
                    {"tool_call_id": tool_call_id, "sources": sources_info}
                )
                return {"success": True, "output": tool_output, "should_continue": True}
            else:
                tool_output = "No tasks found matching your criteria."
                await asyncio.to_thread(
                    log_message, self.db, self.thread_id, "tool", tool_output,
                    {"tool_call_id": tool_call_id}
                )
                return {"success": False, "output": tool_output, "should_continue": True}
        
        elif tool_name == "generate_report":
            report_type = arguments.get("report_type", "monthly_summary")
            project_name = arguments.get("project_name")
            period = arguments.get("period", "this_month")
            
            result = await asyncio.to_thread(run_report_generator, self.db, report_type, project_name, period)
            
            if result["status"] == "success":
                report = result["report"]
                tool_output = f"REPORT DATA ({report_type}):\n\n{json.dumps(report, indent=2, default=str, ensure_ascii=False)}"
                self.tool_used = "generate_report"
                
                await asyncio.to_thread(
                    log_message, self.db, self.thread_id, "tool", f"Report generated: {report_type}",
                    {"tool_call_id": tool_call_id, "report_type": report_type}
                )
                return {"success": True, "output": tool_output, "should_continue": True}
            else:
                tool_output = f"Failed to generate report: {result.get('error', 'Unknown error')}"
                await asyncio.to_thread(
                    log_message, self.db, self.thread_id, "tool", tool_output,
                    {"tool_call_id": tool_call_id}
                )
                return {"success": False, "output": tool_output, "should_continue": True}
        
        return {"success": False, "output": f"Unknown tool: {tool_name}", "should_continue": True}
    
    async def _finalize_response(self) -> Dict[str, Any]:
        """Finalize and save the response."""
        if self.all_accumulated_text.strip():
            final_reply = self.all_accumulated_text.strip()
        elif self.tool_used == "search_content":
            final_reply = (
                "Je n'ai pas trouvé d'informations correspondant à votre recherche. "
                "Essayez de reformuler votre question ou d'utiliser des mots-clés différents."
            )
        else:
            final_reply = (
                "Je n'ai pas pu générer de réponse. "
                "Essayez de reformuler votre question ou contactez le support si le problème persiste."
            )
        
        final_meta = {
            "usage": self.tracker.to_dict(),
            "sql_query": self.final_sql if self.final_sql else None,
            "render_type": self.final_render if self.final_render != "none" else None,
            "tool_used": self.tool_used,
            "sources": self.final_sources if self.final_sources else None
        }
        
        await asyncio.to_thread(log_message, self.db, self.thread_id, "assistant", final_reply, final_meta)
        await asyncio.to_thread(update_thread_analytics, self.db, self.thread_id, self.tracker.total_tokens, self.tracker.cost)
        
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
    
    async def run(self, user_message: str) -> AsyncGenerator[str, None]:
        """Main agent loop - orchestrates the conversation flow."""
        # Initialize
        await self._initialize_thread()
        yield json.dumps({"event": "thread_start", "thread_id": self.thread_id}) + "\n"
        
        # Log user message
        await asyncio.to_thread(log_message, self.db, self.thread_id, "user", user_message)
        
        # Generate title in background
        asyncio.create_task(generate_title_if_needed(self.db, self.thread_id, user_message))
        
        # Build messages
        await self._build_messages(user_message)
        
        # Main agent loop
        while self.turn < self.max_turns or self.force_final_response:
            is_forced = self.force_final_response
            
            yield json.dumps({
                "event": "status",
                "thread_id": self.thread_id,
                "message": "Thinking..." if self.turn == 0 else "Processing results...",
                "step": "analyzing"
            }) + "\n"
            
            # Stream LLM response
            accumulated_text = ""
            tool_calls = {}
            
            async for chunk in self._stream_llm_response(tools_enabled=not is_forced):
                if chunk["type"] == "token":
                    yield json.dumps({
                        "event": "token",
                        "thread_id": self.thread_id,
                        "content": chunk["content"]
                    }) + "\n"
                elif chunk["type"] == "complete":
                    accumulated_text = chunk["accumulated_text"]
                    tool_calls = chunk["tool_calls"]
            
            # Handle tool calls
            if tool_calls:
                # Get the last tool call
                tc = list(tool_calls.values())[-1]
                
                # Log assistant's tool call intent
                tool_calls_meta = [
                    {"id": v["id"], "type": "function", "function": {"name": v["name"], "arguments": v["arguments"]}}
                    for v in tool_calls.values()
                ]
                await asyncio.to_thread(
                    log_message, self.db, self.thread_id, "assistant", accumulated_text,
                    {"tool_calls": tool_calls_meta}
                )
                self.messages.append({"role": "assistant", "content": accumulated_text, "tool_calls": tool_calls_meta})
                
                # Execute tool
                try:
                    args = json.loads(tc["arguments"])
                    tool_result = await self._execute_tool(tc["name"], tc["id"], args)
                    
                    # Send status update
                    yield json.dumps({
                        "event": "status",
                        "thread_id": self.thread_id,
                        "message": f"Executing {tc['name']}...",
                        "step": "executing",
                        "tool": tc["name"]
                    }) + "\n"
                    
                    # Check if we should return early (query_database success or search_content no results)
                    if not tool_result.get("should_continue", True):
                        if tool_result.get("early_return"):
                            # Build early return response
                            final_reply = self.all_accumulated_text.strip() if self.all_accumulated_text.strip() else (
                                f"Je n'ai pas trouvé d'informations correspondant à votre recherche. "
                                "Essayez de reformuler votre question ou d'utiliser des mots-clés différents."
                            )
                            final_meta = {
                                "usage": self.tracker.to_dict(),
                                "tool_used": "search_content",
                                "sources": []
                            }
                            await asyncio.to_thread(log_message, self.db, self.thread_id, "assistant", final_reply, final_meta)
                            await asyncio.to_thread(update_thread_analytics, self.db, self.thread_id, self.tracker.total_tokens, self.tracker.cost)
                            
                            yield safe_json_dumps({
                                "event": "result",
                                "thread_id": self.thread_id,
                                "reply": final_reply,
                                "data": [],
                                "render": "none",
                                "sources": [],
                                "tool_used": "search_content",
                                "usage": self.tracker.to_dict()
                            }) + "\n"
                            return
                        else:
                            # Query database success - return with data
                            final_reply = self.all_accumulated_text.strip() if self.all_accumulated_text.strip() else f"{len(self.final_data)} résultats trouvés."
                            final_meta = {
                                "usage": self.tracker.to_dict(),
                                "sql_query": self.final_sql,
                                "render_type": self.final_render,
                                "tool_used": "query_database",
                                "query_result": self.final_data
                            }
                            await asyncio.to_thread(log_message, self.db, self.thread_id, "assistant", final_reply, final_meta)
                            await asyncio.to_thread(update_thread_analytics, self.db, self.thread_id, self.tracker.total_tokens, self.tracker.cost)
                            
                            yield safe_json_dumps({
                                "event": "result",
                                "thread_id": self.thread_id,
                                "reply": final_reply,
                                "data": self.final_data,
                                "render": self.final_render,
                                "generated_query": self.final_sql,
                                "sources": self.final_sources,
                                "tool_used": "query_database",
                                "usage": self.tracker.to_dict()
                            }) + "\n"
                            return
                    
                    # Add tool result to messages
                    self.messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_result["output"]})
                    
                    # Check if we're on the last turn
                    if self.turn == self.max_turns - 1:
                        self.force_final_response = True
                    else:
                        self.turn += 1
                    continue
                    
                except json.JSONDecodeError as e:
                    tool_output = f"Failed to parse tool arguments: {e}"
                    await asyncio.to_thread(
                        log_message, self.db, self.thread_id, "tool", tool_output,
                        {"tool_call_id": tc["id"]}
                    )
                    self.messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_output})
                    self.turn += 1
                    continue
            
            # No tool calls - final response
            result = await self._finalize_response()
            yield safe_json_dumps(result) + "\n"
            break
        
        logger.info(f"[{self.thread_id}] Completed. Tokens: {self.tracker.total_tokens}, Cost: ${self.tracker.cost:.6f}")


# Backward compatibility function
async def agent_stream_logic(
    user_message: str,
    user_id: str,
    db: Session,
    thread_id: Optional[str] = None,
    user_name: Optional[str] = None
) -> AsyncGenerator[str, None]:
    """Backward compatibility wrapper for the old function signature."""
    agent = LLMAgent(db, thread_id, user_id, user_name)
    async for chunk in agent.run(user_message):
        yield chunk
