import json
import logging
import os
import re
from urllib.parse import quote_plus

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

load_dotenv()

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)

DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY")
DEEPSEEK_BASE_URL = "https://api.deepseek.com"
MODEL = "deepseek-v4-flash"


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    messages: list[ChatMessage]
    web_search: bool = False


SYSTEM_PROMPT = (
    "你是一个有帮助的AI助手。请用中文回答。"
)


async def call_deepseek(api_messages: list[dict], stream: bool = False, client: httpx.AsyncClient = None):
    kwargs = dict(
        method="POST",
        url=f"{DEEPSEEK_BASE_URL}/chat/completions",
        headers={
            "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": MODEL,
            "messages": api_messages,
            "stream": stream,
        },
    )
    if client:
        return await client.request(**kwargs)
    async with httpx.AsyncClient(timeout=120) as c:
        return await c.request(**kwargs)


async def judge_search_needed(messages: list[dict], client: httpx.AsyncClient) -> dict:
    judge_messages = [
        {"role": "system", "content": (
            "你是一个判断助手。根据用户的对话内容，判断是否需要上网搜索实时信息来回答。\n"
            "如果用户的提问涉及以下内容，请返回需要搜索：\n"
            "- 最新的新闻、事件、数据\n"
            "- 实时信息（天气、股价、赛果等）\n"
            "- 可能过时的知识（新发布的产品、政策变化等）\n"
            "请严格按以下 JSON 格式返回（不要返回其他内容）：\n"
            '{"need_search": true, "keywords": "搜索关键词"} 或 {"need_search": false, "keywords": ""}'
        )},
        *messages,
    ]
    resp = await call_deepseek(judge_messages, stream=False, client=client)
    if resp.status_code != 200:
        return {"need_search": False, "keywords": ""}
    data = resp.json()
    content = data["choices"][0]["message"]["content"].strip()
    try:
        match = re.search(r'\{[^}]+\}', content)
        if match:
            return json.loads(match.group())
    except json.JSONDecodeError:
        pass
    return {"need_search": False, "keywords": ""}


async def fetch_search_results(keywords: str, client: httpx.AsyncClient) -> list[dict]:
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(keywords)}"
    try:
        resp = await client.get(url, headers={
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        })
        if resp.status_code != 200:
            logger.error(f"Search failed: {resp.status_code}")
            return []
        return parse_search_results(resp.text)
    except Exception as e:
        logger.error(f"Search error: {e}")
        return []


def parse_search_results(html: str) -> list[dict]:
    results = []
    blocks = re.findall(
        r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?class="result__snippet"[^>]*>(.*?)</span>',
        html, re.DOTALL
    )
    for raw_url, title, snippet in blocks[:10]:
        title = re.sub(r'<[^>]+>', '', title).strip()
        snippet = re.sub(r'<[^>]+>', '', snippet).strip()
        url_match = re.search(r'uddg=([^&]+)', raw_url)
        from urllib.parse import unquote
        url = unquote(url_match.group(1)) if url_match else raw_url
        if title:
            results.append({"title": title, "url": url, "snippet": snippet})
    return results


async def stream_deepseek(api_messages: list[dict]):
    async with httpx.AsyncClient(timeout=120) as client:
        try:
            async with client.stream(
                "POST",
                f"{DEEPSEEK_BASE_URL}/chat/completions",
                headers={
                    "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": MODEL,
                    "messages": api_messages,
                    "stream": True,
                },
            ) as resp:
                logger.info(f"DeepSeek response status: {resp.status_code}")
                if resp.status_code != 200:
                    body = await resp.aread()
                    logger.error(f"DeepSeek error: {body.decode()}")
                    err = json.dumps({"type": "content", "content": f"API 错误 ({resp.status_code}): {body.decode()[:200]}"})
                    yield f"data: {err}\n\n"
                    yield "data: [DONE]\n\n"
                    return

                async for line in resp.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data = line[6:]
                    if data == "[DONE]":
                        yield f"data: [DONE]\n\n"
                        break
                    try:
                        chunk = json.loads(data)
                        delta = chunk["choices"][0]["delta"]
                        if "reasoning_content" in delta and delta["reasoning_content"]:
                            yield f"data: {json.dumps({'type': 'thinking', 'content': delta['reasoning_content']})}\n\n"
                        if "content" in delta and delta["content"]:
                            yield f"data: {json.dumps({'type': 'content', 'content': delta['content']})}\n\n"
                    except (json.JSONDecodeError, KeyError, IndexError):
                        continue
        except Exception as e:
            logger.error(f"Request failed: {e}")
            err = json.dumps({"type": "content", "content": f"请求失败: {str(e)}"})
            yield f"data: {err}\n\n"
            yield "data: [DONE]\n\n"


@app.post("/api/chat")
async def chat(req: ChatRequest):
    logger.info(f"Chat request: {len(req.messages)} messages, web_search={req.web_search}")

    async def stream():
        if not DEEPSEEK_API_KEY:
            err = json.dumps({"type": "content", "content": "错误: 未配置 DEEPSEEK_API_KEY，请在 backend/.env 中设置"})
            yield f"data: {err}\n\n"
            yield "data: [DONE]\n\n"
            return

        if not req.web_search:
            api_messages = [{"role": m.role, "content": m.content} for m in req.messages]
            if api_messages and api_messages[0]["role"] != "system":
                api_messages.insert(0, {"role": "system", "content": SYSTEM_PROMPT})
            async for chunk in stream_deepseek(api_messages):
                yield chunk
            return

        # Web search flow
        async with httpx.AsyncClient(timeout=120) as client:
            # Step 1: Ask LLM if search is needed
            yield f"data: {json.dumps({'type': 'status', 'content': '正在判断是否需要搜索...'})}\n\n"

            chat_history = [{"role": m.role, "content": m.content} for m in req.messages]
            judge_result = await judge_search_needed(chat_history, client)
            need_search = judge_result.get("need_search", False)
            keywords = judge_result.get("keywords", "")

            logger.info(f"Search judge: need_search={need_search}, keywords={keywords}")

            if not need_search:
                api_messages = [{"role": m.role, "content": m.content} for m in req.messages]
                if api_messages and api_messages[0]["role"] != "system":
                    api_messages.insert(0, {"role": "system", "content": SYSTEM_PROMPT})
                async for chunk in stream_deepseek(api_messages):
                    yield chunk
                return

            # Step 2: Perform Google search
            yield f"data: {json.dumps({'type': 'status', 'content': f'正在搜索: {keywords}...'})}\n\n"

            search_results = await fetch_search_results(keywords, client)
            logger.info(f"Got {len(search_results)} search results")

            if not search_results:
                api_messages = [{"role": m.role, "content": m.content} for m in req.messages]
                if api_messages and api_messages[0]["role"] != "system":
                    api_messages.insert(0, {"role": "system", "content": SYSTEM_PROMPT})
                async for chunk in stream_deepseek(api_messages):
                    yield chunk
                return

            # Step 3: Build context and stream final answer
            yield f"data: {json.dumps({'type': 'status', 'content': '搜索完成，正在生成回答...'})}\n\n"

            context = "\n\n".join(
                f"[{i+1}] {r['title']}\n{r['snippet']}\n来源: {r['url']}"
                for i, r in enumerate(search_results)
            )

            api_messages = [
                {"role": "system", "content": (
                    SYSTEM_PROMPT +
                    "\n\n以下是关于该问题的网络搜索结果，请基于这些信息回答用户的问题。"
                    "如果搜索结果与问题无关，请忽略搜索结果直接回答。\n\n"
                    f"--- 搜索结果 ---\n{context}\n--- 搜索结果结束 ---"
                )},
                *chat_history,
            ]

            async for chunk in stream_deepseek(api_messages):
                yield chunk

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.get("/api/health")
async def health():
    return {"status": "ok"}
