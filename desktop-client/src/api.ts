export interface User {
  id: number;
  username: string;
  email: string;
  is_admin: boolean;
  created_at: string;
}

export interface HealthStatus {
  status: string;
  service: string;
  ollama_connected: boolean;
  models_available: number;
  default_model: string;
  allow_registration: boolean;
}

export interface ModelInfo {
  name: string;
  size: number;
  parameter_size: string;
  family: string;
}

export interface DocumentItem {
  id: number;
  filename: string;
  file_type: string;
  file_size: number;
  chunk_count: number;
  created_at: string;
}

export interface Citation {
  index: number;
  source_type: "document" | "web";
  filename: string;
  chunk_index?: number;
  url?: string;
  snippet: string;
  score: number;
}

export interface ToolStep {
  tool: string;
  status: "running" | "done";
  detail: string;
}

export interface ChatMessage {
  id?: number;
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
  tool_steps?: ToolStep[];
}

export interface ConversationSummary {
  id: number;
  title: string;
  model: string;
  updated_at: string;
}

export interface StreamEvent {
  type: "meta" | "tool_step" | "citations" | "token" | "done" | "error";
  conversation_id?: number;
  model?: string;
  tool?: string;
  status?: "running" | "done";
  detail?: string;
  citations?: Citation[];
  content?: string;
  message?: string;
}

function normalizeUrl(serverUrl: string): string {
  return serverUrl.trim().replace(/\/+$/, "");
}

async function apiFetch<T>(
  serverUrl: string,
  path: string,
  token?: string | null,
  options: RequestInit = {}
): Promise<T> {
  const headers = new Headers(options.headers || {});
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }
  if (!(options.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }

  const resp = await fetch(`${normalizeUrl(serverUrl)}${path}`, {
    ...options,
    headers,
  });
  if (!resp.ok) {
    let detail = resp.statusText;
    try {
      const errBody = await resp.json();
      detail = errBody.detail || detail;
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  if (resp.status === 204) {
    return undefined as T;
  }
  return resp.json();
}

export const api = {
  health: (serverUrl: string) => apiFetch<HealthStatus>(serverUrl, "/api/health"),

  login: (serverUrl: string, username: string, password: string) =>
    apiFetch<{ access_token: string; user: User }>(serverUrl, "/api/auth/login", null, {
      method: "POST",
      body: JSON.stringify({ username, password }),
    }),

  register: (serverUrl: string, username: string, email: string, password: string) =>
    apiFetch<{ access_token: string; user: User }>(serverUrl, "/api/auth/register", null, {
      method: "POST",
      body: JSON.stringify({ username, email, password }),
    }),

  me: (serverUrl: string, token: string) => apiFetch<User>(serverUrl, "/api/auth/me", token),

  models: (serverUrl: string, token: string) =>
    apiFetch<{ default_model: string; models: ModelInfo[] }>(serverUrl, "/api/models", token),

  documents: (serverUrl: string, token: string) =>
    apiFetch<DocumentItem[]>(serverUrl, "/api/documents", token),

  uploadDocument: (serverUrl: string, token: string, file: File) => {
    const form = new FormData();
    form.append("file", file);
    return apiFetch<DocumentItem>(serverUrl, "/api/documents/upload", token, {
      method: "POST",
      body: form,
    });
  },

  deleteDocument: (serverUrl: string, token: string, docId: number) =>
    apiFetch<void>(serverUrl, `/api/documents/${docId}`, token, { method: "DELETE" }),

  conversations: (serverUrl: string, token: string) =>
    apiFetch<ConversationSummary[]>(serverUrl, "/api/conversations", token),

  conversationDetail: (serverUrl: string, token: string, convId: number) =>
    apiFetch<ConversationSummary & { messages: ChatMessage[] }>(
      serverUrl,
      `/api/conversations/${convId}`,
      token
    ),

  deleteConversation: (serverUrl: string, token: string, convId: number) =>
    apiFetch<void>(serverUrl, `/api/conversations/${convId}`, token, { method: "DELETE" }),

  async streamChat(
    serverUrl: string,
    token: string,
    body: {
      message: string;
      conversation_id: number | null;
      model: string;
      use_rag: boolean;
      use_web: boolean;
    },
    onEvent: (ev: StreamEvent) => void
  ) {
    const resp = await fetch(`${normalizeUrl(serverUrl)}/api/chat/stream`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify(body),
    });

    if (!resp.ok || !resp.body) {
      let detail = resp.statusText;
      try {
        const err = await resp.json();
        detail = err.detail || detail;
      } catch {
        // ignore
      }
      throw new Error(detail);
    }

    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";

      for (const rawLine of lines) {
        const line = rawLine.trim();
        if (!line.startsWith("data: ")) continue;
        try {
          const parsed: StreamEvent = JSON.parse(line.slice(6));
          onEvent(parsed);
        } catch {
          // ignore malformed chunk
        }
      }
    }
  },
};
