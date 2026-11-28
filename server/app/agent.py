from __future__ import annotations

import ast
import json
import operator
import re
from typing import Any, AsyncGenerator

from duckduckgo_search import DDGS
import httpx

from .config import settings
from .rag import get_user_collection, hybrid_search

_SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def safe_calculate(expr: str) -> str | None:
    """Safely evaluate a basic arithmetic expression via AST."""
    try:
        node = ast.parse(expr.strip(), mode="eval").body
        return str(_eval_node(node))
    except Exception:
        return None


def _eval_node(node: ast.AST) -> float | int:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_OPS:
        return _SAFE_OPS[type(node.op)](_eval_node(node.left), _eval_node(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_OPS:
        return _SAFE_OPS[type(node.op)](_eval_node(node.operand))
    raise ValueError("Unsupported expression")


def run_web_search(query: str, max_results: int = 4) -> list[dict[str, str]]:
    try:
        with DDGS() as ddgs:
            raw = list(ddgs.text(query, max_results=max_results))
        return [
            {
                "title": r.get("title", ""),
                "url": r.get("href", ""),
                "snippet": r.get("body", ""),
            }
            for r in raw
        ]
    except Exception:
        return []


def _extract_math_expression(text: str) -> str | None:
    match = re.search(r"(?:calculate|compute|what is|eval)\s+([0-9\.\+\-\*\/\(\)\s\^]+)", text, re.I)
    if match:
        expr = match.group(1).strip().replace("^", "**")
        if any(op in expr for op in "+-*/"):
            return expr
    return None


async def list_ollama_models() -> list[dict[str, Any]]:
    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(f"{settings.ollama_url.rstrip('/')}/api/tags")
        resp.raise_for_status()
        data = resp.json()
        return data.get("models", [])


async def stream_agent_response(
    user_id: int,
    query: str,
    history: list[dict[str, str]],
    model: str,
    use_rag: bool = True,
    use_web: bool = False,
) -> AsyncGenerator[dict[str, Any], None]:
    """Run multi-step agent tools (RAG, Web Search, Calculator) and stream Ollama response."""
    tool_steps: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    context_blocks: list[str] = []

    # Step 1: Safe Calculator check
    math_expr = _extract_math_expression(query)
    if math_expr:
        step = {"tool": "calculator", "status": "running", "detail": f"Evaluating `{math_expr}`"}
        yield {"type": "tool_step", **step}
        calc_res = safe_calculate(math_expr)
        if calc_res is not None:
            step = {
                "tool": "calculator",
                "status": "done",
                "detail": f"`{math_expr}` = **{calc_res}**",
            }
            tool_steps.append(step)
            yield {"type": "tool_step", **step}
            context_blocks.append(f"[Calculator Result]\n{math_expr} = {calc_res}")

    # Step 2: Hybrid RAG Document Search
    if use_rag:
        collection = get_user_collection(user_id)
        if collection.count() > 0:
            yield {
                "type": "tool_step",
                "tool": "rag_search",
                "status": "running",
                "detail": "Searching your uploaded knowledge base (Hybrid Vector + BM25)...",
            }
            rag_hits = hybrid_search(user_id, query, top_k=5)
            if rag_hits:
                step = {
                    "tool": "rag_search",
                    "status": "done",
                    "detail": f"Found {len(rag_hits)} relevant passages across your documents.",
                }
                tool_steps.append(step)
                yield {"type": "tool_step", **step}

                for hit in rag_hits:
                    citations.append(
                        {
                            "index": hit["index"],
                            "source_type": "document",
                            "filename": hit["filename"],
                            "chunk_index": hit["chunk_index"],
                            "snippet": hit["snippet"],
                            "score": hit["score"],
                        }
                    )
                    context_blocks.append(
                        f"[{hit['index']}] (Document: {hit['filename']}, chunk {hit['chunk_index']})\n{hit['content']}"
                    )
            else:
                step = {
                    "tool": "rag_search",
                    "status": "done",
                    "detail": "No closely matching passages found in uploaded documents.",
                }
                tool_steps.append(step)
                yield {"type": "tool_step", **step}

    # Step 3: Live Web Search (when enabled)
    if use_web:
        yield {
            "type": "tool_step",
            "tool": "web_search",
            "status": "running",
            "detail": f"Searching the web for: {query[:80]}",
        }
        web_hits = run_web_search(query, max_results=4)
        if web_hits:
            step = {
                "tool": "web_search",
                "status": "done",
                "detail": f"Retrieved {len(web_hits)} web results.",
            }
            tool_steps.append(step)
            yield {"type": "tool_step", **step}

            start_idx = len(citations) + 1
            for offset, wh in enumerate(web_hits):
                idx = start_idx + offset
                citations.append(
                    {
                        "index": idx,
                        "source_type": "web",
                        "filename": wh["title"] or wh["url"],
                        "url": wh["url"],
                        "snippet": wh["snippet"],
                        "score": 1.0,
                    }
                )
                context_blocks.append(
                    f"[{idx}] (Web: {wh['title']} - {wh['url']})\n{wh['snippet']}"
                )
        else:
            step = {
                "tool": "web_search",
                "status": "done",
                "detail": "Web search returned no results.",
            }
            tool_steps.append(step)
            yield {"type": "tool_step", **step}

    if citations:
        yield {"type": "citations", "citations": citations}

    # Step 4: Construct grounded prompt and stream from Ollama
    system_prompt = (
        "You are NexusAI, an accurate, helpful AI assistant running on a private server. "
        "Format responses cleanly in Markdown."
    )
    if context_blocks:
        system_prompt += (
            "\n\nUse the following retrieved context to answer the user's question. "
            "Cite your sources inline using [1], [2], etc. matching the source numbers below. "
            "If the context does not contain the answer, say so clearly instead of fabricating.\n\n"
            "=== CONTEXT ===\n" + "\n\n---\n\n".join(context_blocks)
        )

    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(history[-10:])  # Keep recent conversation window
    messages.append({"role": "user", "content": query})

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0)) as client:
            async with client.stream(
                "POST",
                f"{settings.ollama_url.rstrip('/')}/api/chat",
                json={"model": model, "messages": messages, "stream": True},
            ) as resp:
                if resp.status_code != 200:
                    body = await resp.aread()
                    yield {
                        "type": "error",
                        "message": f"Ollama error ({resp.status_code}): {body.decode('utf-8', errors='replace')}",
                    }
                    return

                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    chunk = json.loads(line)
                    token = chunk.get("message", {}).get("content", "")
                    if token:
                        yield {"type": "token", "content": token}
                    if chunk.get("done"):
                        break
    except httpx.ConnectError:
        yield {
            "type": "error",
            "message": f"Cannot reach Ollama at {settings.ollama_url}. Ensure Ollama is running on the server.",
        }
    except Exception as exc:
        yield {"type": "error", "message": f"Generation failed: {exc}"}
