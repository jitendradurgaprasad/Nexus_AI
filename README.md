# NexusAI — Self-Hosted Multi-User Agentic RAG Platform

**NexusAI** turns your laptop into a private, multi-user AI server and lets anyone install a lightweight **Desktop App** (Windows/macOS/Linux) or **CLI Client** on their own laptop to chat, upload documents, and run agentic RAG workflows powered by your machine.

## Architecture

```
┌────────────────────────────────────────────────────────────────────┐
│                    Any User's Laptop (Clients)                     │
│  ┌──────────────────────────┐    ┌──────────────────────────────┐  │
│  │  Electron + React App    │    │  Python CLI (`nexus`)        │  │
│  │  (.exe / .dmg / AppImage)│    │  pip install ./cli-client    │  │
│  └────────────┬─────────────┘    └──────────────┬───────────────┘  │
└───────────────┼─────────────────────────────────┼──────────────────┘
                │   HTTPS / SSE Streaming + JWT   │
                ▼                                 ▼
┌────────────────────────────────────────────────────────────────────┐
│                    Your Laptop (NexusAI Server)                    │
│  ┌──────────────────────────────────────────────────────────────┐  │
│  │  FastAPI Gateway (Auth, Rate Limiting, SSE, Multi-User DB)   │  │
│  └──────────────┬───────────────────────────────┬───────────────┘  │
│                 ▼                               ▼                  │
│  ┌──────────────────────────┐    ┌──────────────────────────────┐  │
│  │  Agentic Hybrid RAG      │    │  Ollama Local LLM Runtime    │  │
│  │  ChromaDB + BM25 + Tools │    │  (qwen2.5:3b / qwen3.5:4b)   │  │
│  └──────────────────────────┘    └──────────────────────────────┘  │
└────────────────────────────────────────────────────────────────────┘
```

## Components

1. **`server/`** — FastAPI backend with JWT auth, SQLite/SQLAlchemy multi-user storage, hybrid RAG (ChromaDB + BM25), multi-step tool-calling agent (document search, web search, calculator), and SSE streaming.
2. **`desktop-client/`** — Electron + React + TypeScript + Tailwind desktop app with `electron-builder` packaging for Windows, macOS, and Linux.
3. **`cli-client/`** — Installable Python CLI (`nexus`) with streaming markdown output, document management, and server profile configuration.

## Quick Start

### 1. Start the Server (on your laptop)

```powershell
cd server
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

> **Note:** Make sure [Ollama](https://ollama.com) is running (`ollama serve`) and you have a chat model (e.g., `qwen2.5:3b` or `qwen3.5:4b`) pulled.

### 2. Connect from Any Laptop

- **Same Wi-Fi / LAN:** Use `http://<your-laptop-local-ip>:8000`
- **Over the Internet (Recommended):** Use [Tailscale](https://tailscale.com/) or a [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/) (`cloudflared tunnel --url http://localhost:8000`) for encrypted remote access without opening router ports.

### 3. Install a Client (on any user's laptop)

**Desktop App:**
```bash
cd desktop-client
npm install
npm run dev          # Development mode
npm run dist:win     # Build Windows .exe installer in release/
```

**CLI Client:**
```bash
cd cli-client
pip install -e .
nexus config --server http://<your-server-ip>:8000
nexus register
nexus chat
```
