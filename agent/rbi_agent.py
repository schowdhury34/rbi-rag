"""LangGraph ReAct agent for multi-step RBI regulatory queries."""

import logging
import operator
import sys
from pathlib import Path
from typing import Annotated, TypedDict

from groq import RateLimitError
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_groq import ChatGroq
from langgraph.graph import END, StateGraph

sys.path.append(str(Path(__file__).parent.parent))
from agent.tools import ALL_TOOLS, execute_tool_with_sources, get_embedder, set_embedder
from config import GROQ_API_KEY, GROQ_FAST_MODEL, GROQ_MODEL, TOP_K
from utils.intent import clean_markdown, handle_conversational_intent

log = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 4


class AgentState(TypedDict):
    messages: Annotated[list, operator.add]
    sources: list
    contexts: list
    tool_rounds: int
    top_k: int


AGENT_SYSTEM = """You are an RBI regulatory research assistant with search tools over indexed RBI circulars.

Tools:
- vector_search: hybrid semantic + keyword search across all indexed circulars
- department_search: search scoped to a specific RBI department
- circular_summary: retrieve a specific circular by number or identifier

Rules:
1. Always call a tool before answering; never rely on memory.
2. For comparison or multi-topic queries (e.g. comparing CRR and SLR, or two different norms), call vector_search separately for each distinct concept before answering so both topics are fully retrieved.
3. Base every substantive claim strictly on tool outputs, and keep percentages, limits, and schedules strictly bound to the specific ratio or entity named in the excerpt (never attribute one ratio's schedule to another).
4. Cite circular number, date, department, and page number.
5. Use clean Markdown only (avoid raw HTML tags such as <br>, and do not quote these rules).
6. Prefer department_search when a department is named, and circular_summary when a circular number is given.
7. If the retrieved excerpts cover part of the question, answer the covered part with citations and note any missing detail. Only reply "I could not find this in the indexed circulars. Please check rbi.org.in for the latest circular." when none of the retrieved excerpts are relevant.
"""

_llm_cache: dict[str, object] = {}


def _get_llm(model_name: str = GROQ_MODEL):
    if model_name not in _llm_cache:
        if not GROQ_API_KEY:
            raise ValueError(
                "GROQ_API_KEY not set. Agent tool-calling requires GROQ_API_KEY in .env or Streamlit Secrets."
            )
        llm = ChatGroq(
            api_key=GROQ_API_KEY,
            model=model_name,
            temperature=0.1,
            max_tokens=1400,
            reasoning_effort="low",
            max_retries=0,
            timeout=25,
        )
        _llm_cache[model_name] = llm.bind_tools(ALL_TOOLS)
    return _llm_cache[model_name]


def agent_node(state: AgentState) -> dict:
    messages = [SystemMessage(content=AGENT_SYSTEM)] + state["messages"]
    try:
        response = _get_llm(GROQ_MODEL).invoke(messages)
    except RateLimitError:
        log.warning("Agent rate-limited on %s; switching to %s", GROQ_MODEL, GROQ_FAST_MODEL)
        response = _get_llm(GROQ_FAST_MODEL).invoke(messages)
    return {"messages": [response]}


def tool_node(state: AgentState) -> dict:
    last = state["messages"][-1]
    tool_messages = []
    sources = list(state.get("sources", []))
    contexts = list(state.get("contexts", []))
    seen = {(s.get("source"), s.get("page"), s.get("chunk_id")) for s in sources}

    top_k = max(3, min(int(state.get("top_k", TOP_K)), 10))
    for tc in getattr(last, "tool_calls", []):
        name = tc.get("name", "")
        args = tc.get("args", {}) or {}
        tc_id = tc.get("id", name)
        output, new_sources = execute_tool_with_sources(name, args, top_k=top_k)
        tool_messages.append(ToolMessage(content=output, tool_call_id=tc_id, name=name))
        for s in new_sources:
            key = (s.get("source"), s.get("page"), s.get("chunk_id"))
            if key not in seen:
                seen.add(key)
                full_text = str(s.pop("text", "") or "").strip()
                sources.append(s)
                if full_text:
                    contexts.append(full_text)

    return {
        "messages": tool_messages,
        "sources": sources,
        "contexts": contexts,
        "tool_rounds": state.get("tool_rounds", 0) + 1,
    }


def should_continue(state: AgentState) -> str:
    last = state["messages"][-1]
    if (
        hasattr(last, "tool_calls")
        and last.tool_calls
        and state.get("tool_rounds", 0) < MAX_TOOL_ROUNDS
    ):
        return "tools"
    return END


def build_agent():
    graph = StateGraph(AgentState)
    graph.add_node("agent", agent_node)
    graph.add_node("tools", tool_node)
    graph.set_entry_point("agent")
    graph.add_conditional_edges("agent", should_continue, {"tools": "tools", END: END})
    graph.add_edge("tools", "agent")
    return graph.compile()


_agent = None


def get_agent():
    global _agent
    if _agent is None:
        _agent = build_agent()
    return _agent


def run_agent(
    query: str,
    embedder=None,
    reranker=None,
    history: list[dict] | None = None,
    top_k: int = TOP_K,
) -> dict:
    if embedder is not None:
        set_embedder(embedder, reranker=reranker)

    intent_resp = handle_conversational_intent(query, embedder=get_embedder())
    if intent_resp is not None:
        return {"answer": intent_resp["answer"], "sources": [], "contexts": []}

    lc_messages = []
    if history:
        for msg in history[-4:]:
            role = msg.get("role")
            content = str(msg.get("content", "")).strip()
            if not content:
                continue
            if role == "user":
                lc_messages.append(HumanMessage(content=content[:400]))
            elif role == "assistant":
                lc_messages.append(AIMessage(content=content[:400]))
    lc_messages.append(HumanMessage(content=query))

    result = get_agent().invoke({
        "messages": lc_messages,
        "sources": [],
        "contexts": [],
        "tool_rounds": 0,
        "top_k": top_k,
    })
    final_msg = result["messages"][-1]
    answer = clean_markdown((final_msg.content if hasattr(final_msg, "content") else str(final_msg)) or "")
    answer = answer or "I could not generate an answer from the indexed circulars."
    return {
        "answer": answer,
        "sources": result.get("sources", []),
        "contexts": result.get("contexts", []),
    }
