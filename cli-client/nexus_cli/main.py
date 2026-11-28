from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import httpx
from rich.console import Console
from rich.live import Live
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
import typer

app = typer.Typer(help="NexusAI CLI — Connect to your self-hosted NexusAI server.")
console = Console()

CONFIG_DIR = Path.home() / ".nexusai"
CONFIG_FILE = CONFIG_DIR / "config.json"


def load_config() -> dict:
    if not CONFIG_FILE.exists():
        return {"server_url": "http://localhost:8000", "token": None, "username": None}
    return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))


def save_config(cfg: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def require_auth() -> tuple[str, dict[str, str]]:
    cfg = load_config()
    if not cfg.get("token"):
        console.print("[red]Not logged in.[/red] Run [bold]nexus login[/bold] or [bold]nexus register[/bold] first.")
        raise typer.Exit(1)
    return cfg["server_url"].rstrip("/"), {"Authorization": f"Bearer {cfg['token']}"}


@app.command()
def config(
    server: str = typer.Option(..., "--server", "-s", help="NexusAI server URL, e.g. http://192.168.1.10:8000"),
):
    """Configure the NexusAI server URL."""
    cfg = load_config()
    cfg["server_url"] = server.rstrip("/")
    save_config(cfg)
    console.print(f"[green]Server URL saved:[/green] {cfg['server_url']}")


@app.command()
def status():
    """Check connection to the configured NexusAI server."""
    cfg = load_config()
    url = cfg["server_url"].rstrip("/")
    try:
        resp = httpx.get(f"{url}/api/health", timeout=8.0)
        resp.raise_for_status()
        data = resp.json()
        console.print(
            Panel.fit(
                f"[bold green]Connected[/bold green] to {url}\n"
                f"Ollama Connected: [cyan]{data.get('ollama_connected')}[/cyan]\n"
                f"Models Available: [cyan]{data.get('models_available')}[/cyan]\n"
                f"Default Model: [cyan]{data.get('default_model')}[/cyan]",
                title="NexusAI Server Status",
            )
        )
    except Exception as exc:
        console.print(f"[red]Failed to reach {url}:[/red] {exc}")
        raise typer.Exit(1)


@app.command()
def register(
    username: str = typer.Option(..., prompt=True),
    email: str = typer.Option(..., prompt=True),
    password: str = typer.Option(..., prompt=True, hide_input=True, confirmation_prompt=True),
):
    """Register a new account on the NexusAI server."""
    cfg = load_config()
    url = cfg["server_url"].rstrip("/")
    resp = httpx.post(
        f"{url}/api/auth/register",
        json={"username": username, "email": email, "password": password},
        timeout=15.0,
    )
    if resp.status_code >= 400:
        console.print(f"[red]Registration failed:[/red] {resp.json().get('detail', resp.text)}")
        raise typer.Exit(1)
    data = resp.json()
    cfg["token"] = data["access_token"]
    cfg["username"] = data["user"]["username"]
    save_config(cfg)
    console.print(f"[green]Registered and logged in as {cfg['username']}![/green]")


@app.command()
def login(
    username: str = typer.Option(..., prompt=True),
    password: str = typer.Option(..., prompt=True, hide_input=True),
):
    """Log in to the NexusAI server."""
    cfg = load_config()
    url = cfg["server_url"].rstrip("/")
    resp = httpx.post(
        f"{url}/api/auth/login",
        json={"username": username, "password": password},
        timeout=15.0,
    )
    if resp.status_code >= 400:
        console.print(f"[red]Login failed:[/red] {resp.json().get('detail', resp.text)}")
        raise typer.Exit(1)
    data = resp.json()
    cfg["token"] = data["access_token"]
    cfg["username"] = data["user"]["username"]
    save_config(cfg)
    console.print(f"[green]Logged in as {cfg['username']}![/green]")


@app.command()
def models():
    """List available AI models on the server."""
    url, headers = require_auth()
    resp = httpx.get(f"{url}/api/models", headers=headers, timeout=15.0)
    resp.raise_for_status()
    data = resp.json()
    table = Table(title="Available Server Models")
    table.add_column("Model", style="cyan")
    table.add_column("Family", style="magenta")
    table.add_column("Params", style="green")
    for m in data.get("models", []):
        name = m["name"]
        if name == data.get("default_model"):
            name += " (default)"
        table.add_row(name, m.get("family", ""), m.get("parameter_size", ""))
    console.print(table)


@app.command()
def upload(file_path: Path = typer.Argument(..., exists=True, readable=True)):
    """Upload a document (PDF, DOCX, TXT, MD, code) to your private RAG knowledge base."""
    url, headers = require_auth()
    with console.status(f"Uploading & indexing [bold]{file_path.name}[/bold]..."):
        with file_path.open("rb") as f:
            resp = httpx.post(
                f"{url}/api/documents/upload",
                headers=headers,
                files={"file": (file_path.name, f)},
                timeout=120.0,
            )
    if resp.status_code >= 400:
        console.print(f"[red]Upload failed:[/red] {resp.json().get('detail', resp.text)}")
        raise typer.Exit(1)
    doc = resp.json()
    console.print(
        f"[green]Indexed {doc['filename']}[/green] ({doc['chunk_count']} chunks, ID: {doc['id']})"
    )


@app.command()
def docs():
    """List your uploaded documents on the server."""
    url, headers = require_auth()
    resp = httpx.get(f"{url}/api/documents", headers=headers, timeout=15.0)
    resp.raise_for_status()
    items = resp.json()
    table = Table(title="Your Knowledge Base Documents")
    table.add_column("ID", style="dim")
    table.add_column("Filename", style="cyan")
    table.add_column("Type")
    table.add_column("Chunks", justify="right")
    for d in items:
        table.add_row(str(d["id"]), d["filename"], d["file_type"], str(d["chunk_count"]))
    console.print(table)


def _stream_turn(
    url: str,
    headers: dict[str, str],
    message: str,
    conversation_id: Optional[int],
    model: Optional[str],
    use_rag: bool,
    use_web: bool,
) -> Optional[int]:
    payload = {
        "message": message,
        "conversation_id": conversation_id,
        "model": model,
        "use_rag": use_rag,
        "use_web": use_web,
    }
    full_text = ""
    citations = []
    conv_id = conversation_id

    with httpx.Client(timeout=httpx.Timeout(180.0, connect=10.0)) as client:
        with client.stream(
            "POST", f"{url}/api/chat/stream", headers=headers, json=payload
        ) as resp:
            if resp.status_code >= 400:
                console.print(f"[red]Error ({resp.status_code}):[/red] {resp.read().decode()}")
                return conv_id

            with Live(Markdown(""), console=console, refresh_per_second=12) as live:
                for line in resp.iter_lines():
                    if not line or not line.startswith("data: "):
                        continue
                    event = json.loads(line[6:])
                    etype = event.get("type")
                    if etype == "meta":
                        conv_id = event.get("conversation_id")
                    elif etype == "tool_step":
                        status_icon = "⏳" if event.get("status") == "running" else "✓"
                        console.print(f"[dim]{status_icon} [{event.get('tool')}] {event.get('detail')}[/dim]")
                    elif etype == "citations":
                        citations = event.get("citations", [])
                    elif etype == "token":
                        full_text += event.get("content", "")
                        live.update(Markdown(full_text))
                    elif etype == "error":
                        console.print(f"[red]{event.get('message')}[/red]")

    if citations:
        console.print("\n[bold dim]Sources:[/bold dim]")
        for c in citations:
            loc = c.get("url") or f"chunk {c.get('chunk_index', 0)}"
            console.print(f"  [cyan][{c['index']}][/cyan] {c['filename']} ({loc})")

    return conv_id


@app.command()
def ask(
    prompt: str = typer.Argument(..., help="Question to ask NexusAI"),
    model: Optional[str] = typer.Option(None, "--model", "-m"),
    no_rag: bool = typer.Option(False, "--no-rag", help="Disable document RAG"),
    web: bool = typer.Option(False, "--web", help="Enable live web search"),
):
    """Ask a single question and stream the response."""
    url, headers = require_auth()
    _stream_turn(url, headers, prompt, None, model, use_rag=not no_rag, use_web=web)


@app.command()
def chat(
    model: Optional[str] = typer.Option(None, "--model", "-m"),
    no_rag: bool = typer.Option(False, "--no-rag"),
    web: bool = typer.Option(False, "--web"),
):
    """Start an interactive streaming chat session."""
    url, headers = require_auth()
    conv_id: Optional[int] = None
    use_rag = not no_rag
    use_web = web

    console.print(
        Panel.fit(
            f"Server: [cyan]{url}[/cyan] | RAG: [green]{use_rag}[/green] | Web: [green]{use_web}[/green]\n"
            "Commands: [bold]/new[/bold] (new chat), [bold]/web[/bold] (toggle web), [bold]/rag[/bold] (toggle RAG), [bold]/exit[/bold]",
            title="NexusAI Interactive Chat",
        )
    )

    while True:
        try:
            prompt = console.input("\n[bold green]You>[/bold green] ").strip()
        except (EOFError, KeyboardInterrupt):
            break

        if not prompt:
            continue
        if prompt == "/exit":
            break
        if prompt == "/new":
            conv_id = None
            console.print("[yellow]Started a new conversation.[/yellow]")
            continue
        if prompt == "/web":
            use_web = not use_web
            console.print(f"[yellow]Web search: {use_web}[/yellow]")
            continue
        if prompt == "/rag":
            use_rag = not use_rag
            console.print(f"[yellow]Document RAG: {use_rag}[/yellow]")
            continue

        console.print("[bold cyan]NexusAI>[/bold cyan]")
        conv_id = _stream_turn(url, headers, prompt, conv_id, model, use_rag, use_web)


if __name__ == "__main__":
    app()
