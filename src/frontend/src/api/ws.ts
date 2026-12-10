import type { WsEvent } from "./schemas";

export type WsHandler = (event: WsEvent) => void;

export class WsClient {
  private socket: WebSocket | null = null;
  private retryMs = 500;
  private reconnectTimer: number | null = null;
  private closed = false;
  private readonly handlers = new Set<WsHandler>();

  connect(): void {
    this.closed = false;
    this.open();
  }

  close(): void {
    this.closed = true;
    if (this.reconnectTimer !== null) window.clearTimeout(this.reconnectTimer);
    this.reconnectTimer = null;
    this.socket?.close();
    this.socket = null;
  }

  subscribe(handler: WsHandler): () => void {
    this.handlers.add(handler);
    return () => this.handlers.delete(handler);
  }

  private open(): void {
    const protocol = location.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(`${protocol}//${location.host}/ws`);
    this.socket = socket;
    socket.addEventListener("open", () => {
      this.retryMs = 500;
    });
    socket.addEventListener("message", (message) => {
      let value: unknown;
      try {
        value = JSON.parse(String(message.data)) as unknown;
      } catch {
        return;
      }
      if (!isWsEvent(value)) return;
      for (const handler of this.handlers) handler(value);
    });
    socket.addEventListener("close", () => {
      if (this.socket === socket) this.socket = null;
      if (!this.closed) this.scheduleReconnect();
    });
  }

  private scheduleReconnect(): void {
    if (this.reconnectTimer !== null) return;
    const delay = this.retryMs;
    this.retryMs = Math.min(this.retryMs * 2, 30_000);
    this.reconnectTimer = window.setTimeout(() => {
      this.reconnectTimer = null;
      this.open();
    }, delay);
  }
}

function isWsEvent(value: unknown): value is WsEvent {
  if (!value || typeof value !== "object") return false;
  const record = value as Record<string, unknown>;
  return typeof record.type === "string" && !!record.payload && typeof record.payload === "object";
}
