import React, { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import {
  Bot,
  CheckCircle2,
  Database,
  FileText,
  Globe,
  Loader2,
  LogOut,
  MessageSquarePlus,
  Send,
  Server,
  Sparkles,
  Trash2,
  Upload,
  User as UserIcon,
} from "lucide-react";
import {
  api,
  ChatMessage,
  ConversationSummary,
  DocumentItem,
  HealthStatus,
  ModelInfo,
  User,
} from "./api";

export default function App() {
  const [serverUrl, setServerUrl] = useState(
    () => localStorage.getItem("nexus_server_url") || "http://localhost:8000"
  );
  const [token, setToken] = useState<string | null>(() => localStorage.getItem("nexus_token"));
  const [user, setUser] = useState<User | null>(null);
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);

  // Auth form
  const [authMode, setAuthMode] = useState<"login" | "register">("login");
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [authError, setAuthError] = useState<string | null>(null);
  const [authLoading, setAuthLoading] = useState(false);

  // Workspace state
  const [sidebarTab, setSidebarTab] = useState<"chats" | "docs">("chats");
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [selectedModel, setSelectedModel] = useState("qwen2.5:3b");
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConvId, setActiveConvId] = useState<number | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [uploading, setUploading] = useState(false);

  // Chat controls
  const [input, setInput] = useState("");
  const [useRag, setUseRag] = useState(true);
  const [useWeb, setUseWeb] = useState(false);
  const [streaming, setStreaming] = useState(false);
  const chatEndRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, streaming]);

  async function checkServer(urlToCheck = serverUrl) {
    setHealthError(null);
    try {
      const h = await api.health(urlToCheck);
      setHealth(h);
      localStorage.setItem("nexus_server_url", urlToCheck.trim().replace(/\/+$/, ""));
      return h;
    } catch (err) {
      setHealth(null);
      setHealthError(err instanceof Error ? err.message : "Cannot reach server");
      return null;
    }
  }

  useEffect(() => {
    checkServer();
  }, []);

  useEffect(() => {
    if (!token) return;
    (async () => {
      try {
        const me = await api.me(serverUrl, token);
        setUser(me);
        await refreshWorkspace(serverUrl, token);
      } catch {
        handleLogout();
      }
    })();
  }, [token]);

  async function refreshWorkspace(url: string, tok: string) {
    const [mRes, cRes, dRes] = await Promise.all([
      api.models(url, tok).catch(() => ({ default_model: "qwen2.5:3b", models: [] })),
      api.conversations(url, tok),
      api.documents(url, tok),
    ]);
    setModels(mRes.models);
    if (mRes.models.length > 0) {
      const hasDefault = mRes.models.some((m) => m.name === mRes.default_model);
      setSelectedModel(hasDefault ? mRes.default_model : mRes.models[0].name);
    } else if (mRes.default_model) {
      setSelectedModel(mRes.default_model);
    }
    setConversations(cRes);
    setDocuments(dRes);
  }

  function handleLogout() {
    localStorage.removeItem("nexus_token");
    setToken(null);
    setUser(null);
    setConversations([]);
    setDocuments([]);
    setMessages([]);
    setActiveConvId(null);
  }

  async function handleAuthSubmit(e: React.FormEvent) {
    e.preventDefault();
    setAuthError(null);
    setAuthLoading(true);
    try {
      const h = await checkServer(serverUrl);
      if (!h) {
        throw new Error("Server is unreachable. Check the URL and ensure NexusAI Server is running.");
      }
      const res =
        authMode === "login"
          ? await api.login(serverUrl, username, password)
          : await api.register(serverUrl, username, email, password);

      localStorage.setItem("nexus_token", res.access_token);
      setToken(res.access_token);
      setUser(res.user);
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setAuthLoading(false);
    }
  }

  async function openConversation(convId: number) {
    if (!token) return;
    const detail = await api.conversationDetail(serverUrl, token, convId);
    setActiveConvId(convId);
    setMessages(detail.messages);
    if (detail.model) setSelectedModel(detail.model);
  }

  function startNewChat() {
    setActiveConvId(null);
    setMessages([]);
  }

  async function handleDeleteConv(convId: number, e: React.MouseEvent) {
    e.stopPropagation();
    if (!token) return;
    await api.deleteConversation(serverUrl, token, convId);
    setConversations((prev) => prev.filter((c) => c.id !== convId));
    if (activeConvId === convId) startNewChat();
  }

  async function handleUploadFiles(files: FileList | null) {
    if (!files || !token) return;
    setUploading(true);
    try {
      for (const file of Array.from(files)) {
        const uploaded = await api.uploadDocument(serverUrl, token, file);
        setDocuments((prev) => [uploaded, ...prev]);
      }
    } catch (err) {
      alert(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploading(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  async function handleDeleteDoc(docId: number) {
    if (!token) return;
    await api.deleteDocument(serverUrl, token, docId);
    setDocuments((prev) => prev.filter((d) => d.id !== docId));
  }

  async function handleSend(e?: React.FormEvent) {
    e?.preventDefault();
    if (!input.trim() || !token || streaming) return;

    const prompt = input.trim();
    setInput("");
    setStreaming(true);

    const userMsg: ChatMessage = { role: "user", content: prompt };
    const assistantMsg: ChatMessage = {
      role: "assistant",
      content: "",
      tool_steps: [],
      citations: [],
    };
    setMessages((prev) => [...prev, userMsg, assistantMsg]);

    let nextConvId = activeConvId;

    try {
      await api.streamChat(
        serverUrl,
        token,
        {
          message: prompt,
          conversation_id: activeConvId,
          model: selectedModel,
          use_rag: useRag,
          use_web: useWeb,
        },
        (ev) => {
          if (ev.type === "meta" && ev.conversation_id) {
            nextConvId = ev.conversation_id;
            setActiveConvId(ev.conversation_id);
          } else if (ev.type === "tool_step" && ev.tool && ev.detail) {
            setMessages((prev) => {
              const copy = [...prev];
              const last = { ...copy[copy.length - 1] };
              const steps = [...(last.tool_steps || [])];
              const idx = steps.findIndex((s) => s.tool === ev.tool);
              const nextStep = {
                tool: ev.tool!,
                status: ev.status || "done",
                detail: ev.detail!,
              };
              if (idx >= 0) steps[idx] = nextStep;
              else steps.push(nextStep);
              last.tool_steps = steps;
              copy[copy.length - 1] = last;
              return copy;
            });
          } else if (ev.type === "citations" && ev.citations) {
            setMessages((prev) => {
              const copy = [...prev];
              const last = { ...copy[copy.length - 1], citations: ev.citations };
              copy[copy.length - 1] = last;
              return copy;
            });
          } else if (ev.type === "token" && ev.content) {
            setMessages((prev) => {
              const copy = [...prev];
              const last = {
                ...copy[copy.length - 1],
                content: (copy[copy.length - 1].content || "") + ev.content,
              };
              copy[copy.length - 1] = last;
              return copy;
            });
          } else if (ev.type === "error") {
            setMessages((prev) => {
              const copy = [...prev];
              const last = {
                ...copy[copy.length - 1],
                content: `⚠️ ${ev.message || "Error generating response"}`,
              };
              copy[copy.length - 1] = last;
              return copy;
            });
          }
        }
      );

      if (nextConvId) {
        const convList = await api.conversations(serverUrl, token);
        setConversations(convList);
      }
    } catch (err) {
      setMessages((prev) => {
        const copy = [...prev];
        copy[copy.length - 1] = {
          ...copy[copy.length - 1],
          content: `⚠️ ${err instanceof Error ? err.message : "Request failed"}`,
        };
        return copy;
      });
    } finally {
      setStreaming(false);
    }
  }

  // ---- Login / Server Connect View ----
  if (!token || !user) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-zinc-950 p-6">
        <div className="w-full max-w-md rounded-2xl border border-zinc-800 bg-zinc-900/80 p-8 shadow-2xl">
          <div className="mb-6 flex items-center gap-3">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-indigo-600/20 text-indigo-400">
              <Sparkles className="h-6 w-6" />
            </div>
            <div>
              <h1 className="text-xl font-bold tracking-tight text-white">NexusAI</h1>
              <p className="text-xs text-zinc-400">Connect to your private AI server</p>
            </div>
          </div>

          <div className="mb-5 rounded-xl border border-zinc-800 bg-zinc-950/70 p-3">
            <label className="mb-1.5 flex items-center gap-1.5 text-xs font-medium text-zinc-400">
              <Server className="h-3.5 w-3.5" /> Server URL
            </label>
            <div className="flex gap-2">
              <input
                type="url"
                value={serverUrl}
                onChange={(e) => setServerUrl(e.target.value)}
                placeholder="http://192.168.1.10:8000"
                className="w-full rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-1.5 text-sm text-zinc-100 outline-none focus:border-indigo-500"
              />
              <button
                type="button"
                onClick={() => checkServer(serverUrl)}
                className="shrink-0 rounded-lg border border-zinc-700 bg-zinc-800 px-3 py-1.5 text-xs font-medium text-zinc-200 hover:bg-zinc-700"
              >
                Test
              </button>
            </div>
            {health && (
              <p className="mt-2 flex items-center gap-1.5 text-xs text-emerald-400">
                <CheckCircle2 className="h-3.5 w-3.5" />
                Connected • Ollama {health.ollama_connected ? "online" : "offline"} ({health.models_available} models)
              </p>
            )}
            {healthError && <p className="mt-2 text-xs text-rose-400">{healthError}</p>}
          </div>

          <div className="mb-4 flex rounded-lg bg-zinc-950 p-1">
            <button
              type="button"
              onClick={() => setAuthMode("login")}
              className={`flex-1 rounded-md py-1.5 text-xs font-medium transition ${
                authMode === "login" ? "bg-indigo-600 text-white" : "text-zinc-400 hover:text-white"
              }`}
            >
              Sign In
            </button>
            <button
              type="button"
              onClick={() => setAuthMode("register")}
              className={`flex-1 rounded-md py-1.5 text-xs font-medium transition ${
                authMode === "register" ? "bg-indigo-600 text-white" : "text-zinc-400 hover:text-white"
              }`}
            >
              Create Account
            </button>
          </div>

          <form onSubmit={handleAuthSubmit} className="space-y-3">
            <div>
              <label className="mb-1 block text-xs text-zinc-400">Username</label>
              <input
                type="text"
                required
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white outline-none focus:border-indigo-500"
              />
            </div>
            {authMode === "register" && (
              <div>
                <label className="mb-1 block text-xs text-zinc-400">Email</label>
                <input
                  type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white outline-none focus:border-indigo-500"
                />
              </div>
            )}
            <div>
              <label className="mb-1 block text-xs text-zinc-400">Password</label>
              <input
                type="password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-sm text-white outline-none focus:border-indigo-500"
              />
            </div>

            {authError && (
              <div className="rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-300">
                {authError}
              </div>
            )}

            <button
              type="submit"
              disabled={authLoading}
              className="mt-2 flex w-full items-center justify-center gap-2 rounded-lg bg-indigo-600 py-2.5 text-sm font-semibold text-white transition hover:bg-indigo-500 disabled:opacity-50"
            >
              {authLoading && <Loader2 className="h-4 w-4 animate-spin" />}
              {authMode === "login" ? "Connect & Sign In" : "Create Account & Connect"}
            </button>
          </form>
        </div>
      </div>
    );
  }

  // ---- Main Workspace View ----
  return (
    <div className="flex h-screen overflow-hidden bg-zinc-950 text-zinc-100">
      {/* Sidebar */}
      <aside className="flex w-72 shrink-0 flex-col border-r border-zinc-800/80 bg-zinc-900/50">
        <div className="flex items-center justify-between border-b border-zinc-800/80 px-4 py-3.5">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-indigo-600/20 text-indigo-400">
              <Sparkles className="h-4 w-4" />
            </div>
            <span className="font-semibold tracking-tight">NexusAI</span>
          </div>
          <button
            onClick={startNewChat}
            title="New Chat"
            className="rounded-lg p-1.5 text-zinc-400 hover:bg-zinc-800 hover:text-white"
          >
            <MessageSquarePlus className="h-4 w-4" />
          </button>
        </div>

        <div className="flex border-b border-zinc-800/80 px-2 pt-2">
          <button
            onClick={() => setSidebarTab("chats")}
            className={`flex-1 border-b-2 pb-2 text-xs font-medium transition ${
              sidebarTab === "chats"
                ? "border-indigo-500 text-white"
                : "border-transparent text-zinc-400 hover:text-zinc-200"
            }`}
          >
            Chats ({conversations.length})
          </button>
          <button
            onClick={() => setSidebarTab("docs")}
            className={`flex-1 border-b-2 pb-2 text-xs font-medium transition ${
              sidebarTab === "docs"
                ? "border-indigo-500 text-white"
                : "border-transparent text-zinc-400 hover:text-zinc-200"
            }`}
          >
            Knowledge ({documents.length})
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-2.5">
          {sidebarTab === "chats" ? (
            <div className="space-y-1">
              {conversations.length === 0 && (
                <p className="px-2 py-6 text-center text-xs text-zinc-500">
                  No conversations yet. Ask anything!
                </p>
              )}
              {conversations.map((c) => (
                <div
                  key={c.id}
                  onClick={() => openConversation(c.id)}
                  className={`group flex cursor-pointer items-center justify-between rounded-lg px-3 py-2 text-xs transition ${
                    activeConvId === c.id
                      ? "bg-indigo-600/20 text-indigo-200"
                      : "text-zinc-300 hover:bg-zinc-800/70"
                  }`}
                >
                  <span className="truncate">{c.title}</span>
                  <button
                    onClick={(e) => handleDeleteConv(c.id, e)}
                    className="hidden shrink-0 text-zinc-500 hover:text-rose-400 group-hover:block"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <div className="space-y-3">
              <input
                ref={fileInputRef}
                type="file"
                multiple
                className="hidden"
                onChange={(e) => handleUploadFiles(e.target.files)}
              />
              <button
                onClick={() => fileInputRef.current?.click()}
                disabled={uploading}
                className="flex w-full items-center justify-center gap-2 rounded-lg border border-dashed border-zinc-700 bg-zinc-900/70 py-2.5 text-xs font-medium text-zinc-300 transition hover:border-indigo-500 hover:text-white disabled:opacity-50"
              >
                {uploading ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Upload className="h-3.5 w-3.5" />
                )}
                {uploading ? "Indexing..." : "Upload PDF, DOCX, MD, Code"}
              </button>

              <div className="space-y-1.5">
                {documents.map((d) => (
                  <div
                    key={d.id}
                    className="group flex items-center justify-between rounded-lg border border-zinc-800/80 bg-zinc-900/60 px-2.5 py-2 text-xs"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5 font-medium text-zinc-200">
                        <FileText className="h-3.5 w-3.5 shrink-0 text-indigo-400" />
                        <span className="truncate">{d.filename}</span>
                      </div>
                      <span className="text-[11px] text-zinc-500">
                        {d.chunk_count} chunks • {(d.file_size / 1024).toFixed(1)} KB
                      </span>
                    </div>
                    <button
                      onClick={() => handleDeleteDoc(d.id)}
                      className="shrink-0 text-zinc-500 hover:text-rose-400"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>

        <div className="border-t border-zinc-800/80 p-3">
          <div className="flex items-center justify-between">
            <div className="min-w-0">
              <p className="truncate text-xs font-medium text-zinc-200">
                {user.username} {user.is_admin ? "(Admin)" : ""}
              </p>
              <p className="truncate text-[11px] text-zinc-500">{serverUrl}</p>
            </div>
            <button
              onClick={handleLogout}
              title="Disconnect"
              className="rounded-lg p-1.5 text-zinc-400 hover:bg-zinc-800 hover:text-rose-400"
            >
              <LogOut className="h-4 w-4" />
            </button>
          </div>
        </div>
      </aside>

      {/* Main Chat Area */}
      <main className="flex flex-1 flex-col overflow-hidden">
        <header className="flex items-center justify-between border-b border-zinc-800/80 bg-zinc-950/80 px-6 py-3">
          <div className="flex items-center gap-3">
            <select
              value={selectedModel}
              onChange={(e) => setSelectedModel(e.target.value)}
              className="rounded-lg border border-zinc-800 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-200 outline-none focus:border-indigo-500"
            >
              {models.length === 0 ? (
                <option value={selectedModel}>{selectedModel}</option>
              ) : (
                models.map((m) => (
                  <option key={m.name} value={m.name}>
                    {m.name} {m.parameter_size ? `(${m.parameter_size})` : ""}
                  </option>
                ))
              )}
            </select>
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={() => setUseRag((v) => !v)}
              className={`flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
                useRag
                  ? "border-indigo-500/50 bg-indigo-500/15 text-indigo-300"
                  : "border-zinc-800 bg-zinc-900 text-zinc-400 hover:text-zinc-200"
              }`}
            >
              <Database className="h-3.5 w-3.5" /> Docs RAG
            </button>
            <button
              onClick={() => setUseWeb((v) => !v)}
              className={`flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
                useWeb
                  ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-300"
                  : "border-zinc-800 bg-zinc-900 text-zinc-400 hover:text-zinc-200"
              }`}
            >
              <Globe className="h-3.5 w-3.5" /> Web Search
            </button>
          </div>
        </header>

        <div className="flex-1 overflow-y-auto px-6 py-6">
          {messages.length === 0 ? (
            <div className="mx-auto flex h-full max-w-2xl flex-col items-center justify-center text-center">
              <div className="mb-4 flex h-14 w-14 items-center justify-center rounded-2xl bg-indigo-600/15 text-indigo-400">
                <Bot className="h-7 w-7" />
              </div>
              <h2 className="mb-2 text-xl font-semibold text-white">
                Private Agentic Workspace
              </h2>
              <p className="max-w-md text-sm text-zinc-400">
                Running on <span className="text-zinc-200">{serverUrl}</span>. Upload PDFs, code,
                or notes in the Knowledge tab, or ask questions with live web search.
              </p>
            </div>
          ) : (
            <div className="mx-auto max-w-3xl space-y-6">
              {messages.map((m, idx) => (
                <div key={idx} className="flex gap-3.5">
                  <div
                    className={`mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${
                      m.role === "user"
                        ? "bg-zinc-800 text-zinc-300"
                        : "bg-indigo-600/20 text-indigo-400"
                    }`}
                  >
                    {m.role === "user" ? (
                      <UserIcon className="h-4 w-4" />
                    ) : (
                      <Bot className="h-4 w-4" />
                    )}
                  </div>

                  <div className="min-w-0 flex-1 space-y-2.5">
                    {m.tool_steps && m.tool_steps.length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {m.tool_steps.map((step, sIdx) => (
                          <div
                            key={sIdx}
                            className="flex items-center gap-1.5 rounded-md border border-zinc-800 bg-zinc-900/90 px-2.5 py-1 text-[11px] text-zinc-300"
                          >
                            {step.status === "running" ? (
                              <Loader2 className="h-3 w-3 animate-spin text-indigo-400" />
                            ) : (
                              <CheckCircle2 className="h-3 w-3 text-emerald-400" />
                            )}
                            <span className="font-mono text-indigo-300">{step.tool}</span>
                            <span className="text-zinc-400">{step.detail}</span>
                          </div>
                        ))}
                      </div>
                    )}

                    <div className="prose-chat text-sm leading-relaxed text-zinc-100">
                      {m.content ? (
                        <ReactMarkdown remarkPlugins={[remarkGfm]}>{m.content}</ReactMarkdown>
                      ) : (
                        streaming &&
                        idx === messages.length - 1 && (
                          <span className="inline-flex items-center gap-1.5 text-xs text-zinc-400">
                            <Loader2 className="h-3.5 w-3.5 animate-spin" /> Thinking...
                          </span>
                        )
                      )}
                    </div>

                    {m.citations && m.citations.length > 0 && (
                      <div className="mt-2 grid gap-2 sm:grid-cols-2">
                        {m.citations.map((c) => (
                          <div
                            key={c.index}
                            className="rounded-lg border border-zinc-800/90 bg-zinc-900/60 p-2.5 text-xs"
                          >
                            <div className="mb-1 flex items-center gap-1.5 font-medium text-indigo-300">
                              <span>[{c.index}]</span>
                              <span className="truncate">{c.filename}</span>
                            </div>
                            <p className="line-clamp-2 text-[11px] text-zinc-400">{c.snippet}</p>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                </div>
              ))}
              <div ref={chatEndRef} />
            </div>
          )}
        </div>

        <form onSubmit={handleSend} className="border-t border-zinc-800/80 bg-zinc-950 px-6 py-4">
          <div className="mx-auto flex max-w-3xl items-end gap-2 rounded-xl border border-zinc-800 bg-zinc-900/80 p-2 focus-within:border-indigo-500">
            <textarea
              rows={1}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  handleSend();
                }
              }}
              placeholder="Ask your NexusAI server anything..."
              className="max-h-40 flex-1 resize-none bg-transparent px-2 py-1.5 text-sm text-white placeholder-zinc-500 outline-none"
            />
            <button
              type="submit"
              disabled={!input.trim() || streaming}
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-indigo-600 text-white transition hover:bg-indigo-500 disabled:opacity-40"
            >
              {streaming ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Send className="h-4 w-4" />
              )}
            </button>
          </div>
        </form>
      </main>
    </div>
  );
}
