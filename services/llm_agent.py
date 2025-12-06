"""
Main LLM agent service with streaming logic and tool calling.
Refactored into a class-based structure for better organization.
"""
import json
import asyncio
import logging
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
        system_prompt = MAIN_AGENT_PROMPT.format(current_date=datetime.now().strftime("%d %B %Y")) + user_context
        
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
            raise ValueError(f"LLM API Error: {str(e)}")


    async def _smart_compress_results(self, items: List[Dict[str, Any]]) -> str:
        """
        Uses a cheap, fast model (gpt-4o-mini) to summarize large text blocks 
        in parallel so the main agent gets dense information without token overflow.
        """
        import asyncio
        
        # 1. Identify which items need compression (e.g. huge notes)
        tasks = []
        indices_to_compress = []
        
        for i, item in enumerate(items):
            content = item.get('content', '')
            # If content is massive (> 2000 chars), we compress it
            if len(content) > 2000:
                indices_to_compress.append(i)
                prompt = (
                    f"Summarize the following document strictly retaining key dates, "
                    f"decisions, statuses, clients, projects, and technical details. Keep it dense. \n\n"
                    f"DOCUMENT TITLE: {item.get('title')}\n"
                    f"CONTENT:\n{content[:15000]}" # Limit input to compressor too, just in case
                )
                tasks.append(client.chat.completions.create(
                    model="openai/gpt-5.1-codex-mini",
                    messages=[{"role": "user", "content": prompt}],
                    max_tokens=400,
                    extra_body={"usage": {"include": True}}
                ))

        if not tasks:
            return "" # Nothing to compress

        # 2. Run compression in parallel (FAST)
        logger.info(f"Compressing {len(tasks)} large documents using gpt-5.1-codex-mini...")
        responses = await asyncio.gather(*tasks)

        # 3. Replace the huge content with the dense summary and track usage
        compression_model = "openai/gpt-5.1-codex-mini"
        for idx, response in zip(indices_to_compress, responses):
            # Track usage for compression calls
            if response.usage:
                self.tracker.add(response.usage, compression_model)
            
            summary = response.choices[0].message.content
            original_title = items[idx].get('title', 'Unknown')
            # Tag it so the Main Agent knows this is a summary
            items[idx]['content'] = f"__AI_SUMMARY_OF_DOCUMENT__:\n{summary}"
            logger.debug(f"Compressed '{original_title}' from huge text to summary.")

        return "Compression complete"
    
    async def _execute_tool(self, tool_name: str, tool_call_id: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute a tool and return results."""
        logger.info(f"[{self.thread_id}] Executing tool: {tool_name}")
        
        # --- TOOL: QUERY DATABASE ---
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
        
        # --- TOOL: SEARCH CONTENT ---
        elif tool_name == "search_content":
            search_query = arguments.get("search_query", "")
            entity_type = arguments.get("entity_type", "all")
            detail_level = arguments.get("detail_level", "brief")
            sort_mode = arguments.get("sort_mode", "relevance")

            result = await asyncio.to_thread(
                run_content_search, self.db, search_query, entity_type, detail_level, sort_mode
            )

            if detail_level == "highlight":
                logger.debug("Searching for latest updates...")
            elif detail_level == "overview":
                logger.debug("Performing overview analysis...")
            else: # deep_dive
                logger.debug("Performing deep dive analysis...")

            total_chars = sum(len(r.get('content', '')) for r in result['results'])
            
            # If we have > 20k chars of text, we compress using the "Intern"
            compression_status = None
            if total_chars > 20000:
                compression_status = {
                    "event": "status",
                    "thread_id": self.thread_id,
                    "message": "Found extensive data. Reading and summarizing for you...",
                    "step": "compressing"
                }
                
                # This modifies result['results'] in place
                await self._smart_compress_results(result['results'])
            
            if result["status"] == "success" and result["results"]:
                # Format results for agent
                content_items = []
                sources_info = []
                
                for item in result["results"]:
                    source_ref = f"[{item.get('source', 'unknown')}:{item['source_id']}]"
                    sources_info.append({
                        "table": item.get("source_table", "unknown"),
                        "id": item["source_id"],
                        "title": item.get("title", "")
                    })
                    
                    if item.get("source") == "project":
                        content_items.append(f"{source_ref} PROJECT '{item.get('title', 'Untitled')}' - Status: {item.get('status', 'N/A')}\n{item.get('content', '')}")
                    elif item.get("source") == "note":
                        date_str = item.get('date', item.get('last_edited', ''))
                        content_items.append(f"{source_ref} NOTE '{item.get('title', 'Untitled')}' ({date_str})\n{item.get('content', '')}")
                    elif item.get("source") == "contact":
                        content_items.append(f"{source_ref} CONTACT '{item.get('title', '')}' - {item.get('content', '')}")
                
                tool_output = f"Found {len(result['results'])} items:\n\n" + "\n\n---\n\n".join(content_items)
                tool_output += f"\n\n⚠️ IMPORTANT: Tu DOIS inclure les citations [table:id] dans ta réponse."

                # --- SAFETY: TRUNCATE HUGE OUTPUTS ---
                # This prevents crashing the LLM context window in the next turn
                if len(tool_output) > 60000:
                    tool_output = tool_output[:30000] + "\n...[CONTENT TRUNCATED FOR SAFETY]...\n" + tool_output[-30000:]
                    logger.warning(f"[{self.thread_id}] Truncated search result from {len(tool_output)} to 60k chars")

                self.final_sources = sources_info
                self.tool_used = "search_content"
                
                await asyncio.to_thread(
                    log_message, self.db, self.thread_id, "tool", f"Search returned {len(result['results'])} items (length: {len(tool_output)})",
                    {"tool_call_id": tool_call_id, "sources": sources_info}
                )
                return {"success": True, "output": tool_output, "should_continue": True, "status_message": compression_status}
            else:
                # No results - return early
                tool_output = f"No results found for '{search_query}'."
                await asyncio.to_thread(
                    log_message, self.db, self.thread_id, "tool", tool_output,
                    {"tool_call_id": tool_call_id}
                )
                return {"success": False, "output": tool_output, "should_continue": False, "early_return": True}
        
        # --- TOOL: GET TASKS ---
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
                tool_output += f"\n\n⚠️ IMPORTANT: Tu DOIS inclure les citations [table:id] dans ta réponse."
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
        
        # --- TOOL: GENERATE REPORT ---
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
        try:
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
                
                # Feedback to frontend
                step_msg = "Thinking..." if self.turn == 0 else "Processing results..."
                yield json.dumps({
                    "event": "status",
                    "thread_id": self.thread_id,
                    "message": step_msg,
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
                        # Yield status update: Executing
                        yield json.dumps({
                            "event": "status",
                            "thread_id": self.thread_id,
                            "message": f"Executing {tc['name']}...",
                            "step": "executing",
                            "tool": tc["name"]
                        }) + "\n"
                        
                        args = json.loads(tc["arguments"])
                        tool_result = await self._execute_tool(tc["name"], tc["id"], args)
                        
                        # Yield compression status if it exists
                        if tool_result.get("status_message"):
                            yield json.dumps(tool_result["status_message"]) + "\n"
                        
                        # Yield status update: Finished
                        yield json.dumps({
                            "event": "status",
                            "thread_id": self.thread_id,
                            "message": "Tool finished. Generating answer...",
                            "step": "generating"
                        }) + "\n"
                        
                        # Check if we should return early (e.g. SQL query success or empty search)
                        if not tool_result.get("should_continue", True):
                            if tool_result.get("early_return"):
                                # Early return response (e.g. no results found)
                                final_reply = self.all_accumulated_text.strip() if self.all_accumulated_text.strip() else (
                                    "Je n'ai pas trouvé d'informations correspondant à votre recherche."
                                )
                                final_meta = {
                                    "usage": self.tracker.to_dict(),
                                    "tool_used": self.tool_used,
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
                                    "tool_used": self.tool_used,
                                    "usage": self.tracker.to_dict()
                                }) + "\n"
                                return
                            else:
                                # Data return response (e.g. SQL Query Success)
                                final_reply = self.all_accumulated_text.strip() if self.all_accumulated_text.strip() else f"{len(self.final_data)} résultats trouvés."
                                final_meta = {
                                    "usage": self.tracker.to_dict(),
                                    "sql_query": self.final_sql,
                                    "render_type": self.final_render,
                                    "tool_used": self.tool_used,
                                    "query_result": self.final_data,
                                    "sources": self.final_sources if self.final_sources else None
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
                                    "tool_used": self.tool_used,
                                    "usage": self.tracker.to_dict()
                                }) + "\n"
                                return
                        
                        # Add tool result to messages for next turn
                        self.messages.append({"role": "tool", "tool_call_id": tc["id"], "content": tool_result["output"]})
                        
                        # Check if we should force final response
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

        except Exception as e:
            logger.error(f"CRITICAL AGENT ERROR: {e}")
            import traceback
            logger.error(traceback.format_exc())
            
            error_msg = (
                "Une erreur technique est survenue lors de l'analyse. "
                "Veuillez réessayer avec une requête plus simple."
            )
            yield safe_json_dumps({
                "event": "error",
                "thread_id": self.thread_id,
                "error": str(e),
                "message": error_msg
            }) + "\n"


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