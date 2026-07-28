import json
import logging
import os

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


@app.post("/api/chat")
async def chat(req: ChatRequest):
    logger.info(f"Chat request: {len(req.messages)} messages")
    logger.info(f"API key configured: {bool(DEEPSEEK_API_KEY)}")

    async def stream():
        if not DEEPSEEK_API_KEY:
            err = json.dumps({"type": "content", "content": "错误: 未配置 DEEPSEEK_API_KEY，请在 backend/.env 中设置"})
            yield f"data: {err}\n\n"
            yield "data: [DONE]\n\n"
            return

        api_messages = [{"role": m.role, "content": m.content} for m in req.messages]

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

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.get("/api/health")
async def health():
    return {"status": "ok"}
