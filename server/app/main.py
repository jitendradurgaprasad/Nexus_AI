from __future__ import annotations

from contextlib import asynccontextmanager
import json
from pathlib import Path
from typing import AsyncGenerator

from fastapi import Depends, FastAPI, File, HTTPException, UploadFile, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from .agent import list_ollama_models, stream_agent_response
from .auth import create_access_token, get_current_user, hash_password, verify_password
from .config import settings
from .database import Conversation, Document, Message, User, get_db, init_db, utcnow
from .rag import (
    SUPPORTED_EXTENSIONS,
    delete_document_chunks,
    extract_text,
    index_document,
)
from .rate_limit import chat_rate_limiter
from .schemas import (
    AuthResponse,
    ChatRequest,
    ConversationDetailOut,
    ConversationOut,
    DocumentOut,
    LoginRequest,
    MessageOut,
    RegisterRequest,
    UserOut,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    yield


app = FastAPI(
    title="NexusAI Server",
    version="1.0.0",
    description="Self-hosted multi-user Agentic RAG server powered by local Ollama",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _user_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        username=user.username,
        email=user.email,
        is_admin=user.is_admin,
        created_at=user.created_at,
    )


@app.get("/api/health")
async def health_check():
    ollama_ok = False
    models_count = 0
    try:
        models = await list_ollama_models()
        ollama_ok = True
        models_count = len(models)
    except Exception:
        pass
    return {
        "status": "ok",
        "service": "NexusAI Server",
        "ollama_connected": ollama_ok,
        "models_available": models_count,
        "default_model": settings.default_model,
        "allow_registration": settings.allow_registration,
    }


@app.post("/api/auth/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, db: Session = Depends(get_db)):
    if not settings.allow_registration:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="New user registration is disabled on this server.",
        )
    existing = (
        db.query(User)
        .filter((User.username == payload.username) | (User.email == payload.email))
        .first()
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Username or email is already registered.",
        )

    is_first_user = db.query(User).count() == 0
    user = User(
        username=payload.username,
        email=payload.email,
        hashed_password=hash_password(payload.password),
        is_admin=is_first_user,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_access_token(user.id, user.username)
    return AuthResponse(access_token=token, user=_user_out(user))


@app.post("/api/auth/login", response_model=AuthResponse)
def login(payload: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.username == payload.username).first()
    if not user or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid username or password.",
        )
    token = create_access_token(user.id, user.username)
    return AuthResponse(access_token=token, user=_user_out(user))


@app.get("/api/auth/me", response_model=UserOut)
def get_me(current_user: User = Depends(get_current_user)):
    return _user_out(current_user)


@app.get("/api/models")
async def get_models(current_user: User = Depends(get_current_user)):
    try:
        raw_models = await list_ollama_models()
        models = [
            {
                "name": m.get("name"),
                "size": m.get("size", 0),
                "parameter_size": m.get("details", {}).get("parameter_size", ""),
                "family": m.get("details", {}).get("family", ""),
            }
            for m in raw_models
        ]
        return {"default_model": settings.default_model, "models": models}
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Unable to reach Ollama at {settings.ollama_url}: {exc}",
        )


@app.get("/api/documents", response_model=list[DocumentOut])
def list_documents(
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    docs = (
        db.query(Document)
        .filter(Document.user_id == current_user.id)
        .order_by(Document.created_at.desc())
        .all()
    )
    return [
        DocumentOut(
            id=d.id,
            filename=d.filename,
            file_type=d.file_type,
            file_size=d.file_size,
            chunk_count=d.chunk_count,
            created_at=d.created_at,
        )
        for d in docs
    ]


@app.post("/api/documents/upload", response_model=DocumentOut, status_code=status.HTTP_201_CREATED)
async def upload_document(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    filename = Path(file.filename or "untitled.txt").name
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(SUPPORTED_EXTENSIONS))}",
        )

    data = await file.read()
    max_bytes = settings.max_upload_mb * 1024 * 1024
    if len(data) > max_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds {settings.max_upload_mb} MB limit.",
        )

    try:
        text = extract_text(filename, data)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to parse document: {exc}")

    if not text.strip():
        raise HTTPException(status_code=400, detail="Document contains no extractable text.")

    doc = Document(
        user_id=current_user.id,
        filename=filename,
        file_type=ext.lstrip("."),
        file_size=len(data),
        chunk_count=0,
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)

    try:
        chunk_count = index_document(current_user.id, doc.id, filename, text)
    except Exception as exc:
        db.delete(doc)
        db.commit()
        raise HTTPException(status_code=500, detail=f"Failed to index document: {exc}")

    doc.chunk_count = chunk_count
    db.commit()
    db.refresh(doc)

    return DocumentOut(
        id=doc.id,
        filename=doc.filename,
        file_type=doc.file_type,
        file_size=doc.file_size,
        chunk_count=doc.chunk_count,
        created_at=doc.created_at,
    )


@app.delete("/api/documents/{doc_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    doc_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = (
        db.query(Document)
        .filter(Document.id == doc_id, Document.user_id == current_user.id)
        .first()
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found.")

    try:
        delete_document_chunks(current_user.id, doc.id)
    except Exception:
        pass
    db.delete(doc)
    db.commit()


@app.get("/api/conversations", response_model=list[ConversationOut])
def list_conversations(
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
):
    convs = (
        db.query(Conversation)
        .filter(Conversation.user_id == current_user.id)
        .order_by(Conversation.updated_at.desc())
        .all()
    )
    return [
        ConversationOut(
            id=c.id,
            title=c.title,
            model=c.model,
            created_at=c.created_at,
            updated_at=c.updated_at,
        )
        for c in convs
    ]


@app.get("/api/conversations/{conv_id}", response_model=ConversationDetailOut)
def get_conversation(
    conv_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conv = (
        db.query(Conversation)
        .filter(Conversation.id == conv_id, Conversation.user_id == current_user.id)
        .first()
    )
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    return ConversationDetailOut(
        id=conv.id,
        title=conv.title,
        model=conv.model,
        created_at=conv.created_at,
        updated_at=conv.updated_at,
        messages=[
            MessageOut(
                id=m.id,
                role=m.role,
                content=m.content,
                citations=json.loads(m.citations_json or "[]"),
                tool_steps=json.loads(m.tool_steps_json or "[]"),
                created_at=m.created_at,
            )
            for m in conv.messages
        ],
    )


@app.delete("/api/conversations/{conv_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(
    conv_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conv = (
        db.query(Conversation)
        .filter(Conversation.id == conv_id, Conversation.user_id == current_user.id)
        .first()
    )
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    db.delete(conv)
    db.commit()


@app.post("/api/chat/stream")
async def chat_stream(
    payload: ChatRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    chat_rate_limiter.check(f"user:{current_user.id}")

    model = payload.model or settings.default_model

    if payload.conversation_id is not None:
        conv = (
            db.query(Conversation)
            .filter(
                Conversation.id == payload.conversation_id,
                Conversation.user_id == current_user.id,
            )
            .first()
        )
        if not conv:
            raise HTTPException(status_code=404, detail="Conversation not found.")
    else:
        title = payload.message.strip().splitlines()[0][:60] or "New Chat"
        conv = Conversation(user_id=current_user.id, title=title, model=model)
        db.add(conv)
        db.commit()
        db.refresh(conv)

    history = [{"role": m.role, "content": m.content} for m in conv.messages]

    user_msg = Message(conversation_id=conv.id, role="user", content=payload.message)
    db.add(user_msg)
    conv.updated_at = utcnow()
    db.commit()

    conv_id = conv.id
    user_id = current_user.id

    async def event_generator() -> AsyncGenerator[str, None]:
        full_tokens: list[str] = []
        collected_citations: list[dict] = []
        collected_steps: list[dict] = []

        yield f"data: {json.dumps({'type': 'meta', 'conversation_id': conv_id, 'model': model})}\n\n"

        async for event in stream_agent_response(
            user_id=user_id,
            query=payload.message,
            history=history,
            model=model,
            use_rag=payload.use_rag,
            use_web=payload.use_web,
        ):
            etype = event.get("type")
            if etype == "token":
                full_tokens.append(event["content"])
            elif etype == "citations":
                collected_citations = event["citations"]
            elif etype == "tool_step" and event.get("status") == "done":
                collected_steps.append(event)

            yield f"data: {json.dumps(event)}\n\n"

        assistant_text = "".join(full_tokens).strip()
        if assistant_text:
            assistant_msg = Message(
                conversation_id=conv_id,
                role="assistant",
                content=assistant_text,
                citations_json=json.dumps(collected_citations),
                tool_steps_json=json.dumps(collected_steps),
            )
            db.add(assistant_msg)
            conv_obj = db.query(Conversation).filter(Conversation.id == conv_id).first()
            if conv_obj:
                conv_obj.updated_at = utcnow()
            db.commit()

        yield f"data: {json.dumps({'type': 'done', 'conversation_id': conv_id})}\n\n"

    return StreamingResponse(event_generator(), media_type="text/event-stream")
