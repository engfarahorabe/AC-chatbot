from typing import Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app import Chatbot, add_answer_for_missed_question, read_missed_questions


app = FastAPI(
    title="AC Chatbot API",
    description="API-only backend for the AC chatbot.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

chatbot = Chatbot()


class ChatRequest(BaseModel):
    message: str
    user_id: str = "guest"
    conversation_id: Optional[int] = None


class ClearMemoriesRequest(BaseModel):
    user_id: str = "guest"


class MissedQuestionAnswerRequest(BaseModel):
    question: str
    answer: str
    language: Optional[str] = None


@app.get("/")
def api_info():
    return {
        "name": "AC Chatbot API",
        "status": "running",
        "docs": "/docs",
        "endpoints": {
            "health": "/api/health",
            "chat": "/chat",
            "api_chat": "/api/chat",
            "memories": "/memories/USER_ID",
            "api_memories": "/api/memories?user_id=USER_ID",
            "clear_memories": "DELETE /memories/USER_ID",
            "api_clear_memories": "/api/memories/clear",
            "missed_questions": "/api/missed-questions",
            "answer_missed_question": "/api/missed-questions/answer",
        },
    }


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.post("/chat")
@app.post("/api/chat")
def chat(payload: ChatRequest):
    message = payload.message.strip()
    user_id = payload.user_id.strip() or "guest"

    if not message:
        raise HTTPException(status_code=400, detail="message is required")

    reply, conversation_id = chatbot.get_response(
        message,
        user_id=user_id,
        conversation_id=payload.conversation_id,
    )

    return {
        "response": reply,
        "conversation_id": conversation_id,
    }


@app.get("/api/memories")
def memories(user_id: str = Query("guest")):
    clean_user_id = user_id.strip() or "guest"
    return chatbot.get_all_memories(user_id=clean_user_id)


@app.get("/memories/{user_id}")
def memories_by_user(user_id: str):
    clean_user_id = user_id.strip() or "guest"
    return chatbot.get_all_memories(user_id=clean_user_id)


@app.post("/api/memories/clear")
def clear_memories(payload: ClearMemoriesRequest):
    user_id = payload.user_id.strip() or "guest"
    success = chatbot.clear_memories(user_id=user_id)

    if not success:
        raise HTTPException(status_code=500, detail="Error clearing memory")

    return {"message": "Memory cleared"}


@app.delete("/memories/{user_id}")
def clear_memories_by_user(user_id: str):
    clean_user_id = user_id.strip() or "guest"
    success = chatbot.clear_memories(user_id=clean_user_id)

    if not success:
        raise HTTPException(status_code=500, detail="Error clearing memory")

    return {"success": True, "message": "Memory cleared"}


@app.get("/api/missed-questions")
def missed_questions():
    return read_missed_questions()


@app.post("/api/missed-questions/answer", status_code=201)
def answer_missed_question(payload: MissedQuestionAnswerRequest):
    question = payload.question.strip()
    answer = payload.answer.strip()
    language = (payload.language or "").strip().lower()

    if not question:
        raise HTTPException(status_code=400, detail="question is required")

    if not answer:
        raise HTTPException(status_code=400, detail="answer is required")

    learned_intent = add_answer_for_missed_question(question, answer, language)

    return {
        "message": "Answer saved. The chatbot can now reply to this question.",
        "intent": learned_intent,
    }
