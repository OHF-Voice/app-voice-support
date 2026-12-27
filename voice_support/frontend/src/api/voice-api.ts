/**
 * The page's connection to its server: one WebSocket at ``<base>/ws``.
 *
 * The connection, dispatch, reconnect and liveness core of the ESPHome
 * Device Builder's ``ESPHomeAPI`` (esphome/device-builder-frontend,
 * Apache-2.0), without its login (ingress has logged the person in) or its
 * streaming commands, and with the sensitivity's and debug mode's commands
 * in their place. Audio
 * and the archive are not on the socket: they are plain URLs
 * (``recordingUrl``, ``archiveUrl``) the browser fetches itself.
 */
import { BASE_PATH } from "../util/base-path.js";
import { APIError, CommandTimeoutError } from "./api-error.js";
import { LivenessMonitor } from "./liveness.js";
import type {
  CommandMessage,
  ErrorMessage,
  EventMessage,
  Recording,
  ResultMessage,
  LookedUpWord,
  ServerInfoMessage,
  Sensitivity,
  SensitivitySuggestion,
  SettingsState,
  SubscriptionCallback,
  Tag,
  WakeDebugState,
  WakeWordEdit,
  WakeWordsState,
} from "./types.js";

/** How long an edit may take to build: a wake word's graphs are rebuilt
 * and a decoder started on them in about 2 s on a desktop PC; not yet timed
 * on a Home Assistant Green, so this leaves a wide margin. */
const EDIT_TIMEOUT_MS = 300000;

const CONNECT_TIMEOUT_MS = 30000;
const RECONNECT_MAX_DELAY_MS = 30000;

interface PendingRequest {
  resolve: (result: unknown) => void;
  reject: (error: unknown) => void;
}

export class VoiceApi {
  private _ws: WebSocket | null = null;
  private _messageId = 0;
  private _pending = new Map<string, PendingRequest>();
  private _subscriptions = new Map<string, SubscriptionCallback>();
  private _serverInfo: ServerInfoMessage | null = null;
  private _connected = false;
  private _reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private _reconnectDelay = 1000;
  private _intentionalDisconnect = false;
  private _connectTimeoutTimer: ReturnType<typeof setTimeout> | null = null;
  private readonly _liveness = new LivenessMonitor({
    getSocket: () => this._ws,
    ping: (timeoutMs) => this.sendCommand("ping", undefined, timeoutMs),
    onDead: (ws) => this._forceClose(ws),
    onOnline: () => this._onNetworkOnline(),
  });

  /** Called on every (re)connection, once the server has said hello. */
  onConnected?: (info: ServerInfoMessage) => void;
  onDisconnected?: () => void;

  constructor(private readonly _url: () => string = defaultUrl) {}

  get connected(): boolean {
    return this._connected;
  }

  get serverInfo(): ServerInfoMessage | null {
    return this._serverInfo;
  }

  connect(): void {
    if (this._ws) return;
    this._intentionalDisconnect = false;
    this._liveness.registerNetworkListeners();

    let ws: WebSocket;
    try {
      ws = new WebSocket(this._url());
    } catch (err) {
      console.error("[WS] Failed to open a socket", err);
      this._onClose();
      return;
    }
    this._ws = ws;
    ws.addEventListener("message", (event) => {
      if (this._ws === ws) this._onMessage(event);
    });
    ws.addEventListener("close", () => {
      if (this._ws === ws) this._onClose();
    });

    this._clearConnectTimeout();
    this._connectTimeoutTimer = setTimeout(() => {
      this._connectTimeoutTimer = null;
      if (this._ws === ws && !this._connected) this._forceClose(ws);
    }, CONNECT_TIMEOUT_MS);
  }

  disconnect(): void {
    this._intentionalDisconnect = true;
    if (this._reconnectTimer) {
      clearTimeout(this._reconnectTimer);
      this._reconnectTimer = null;
    }
    this._liveness.unregisterNetworkListeners();
    if (this._ws) this._forceClose(this._ws);
  }

  // ------------------------------------------------------------------
  // Settings and debug mode

  /** Hear the server's events: at once ``wake_debug/state``,
   * ``wake_debug/recordings`` (all of them) and ``settings/state``, then
   * ``wake_debug/recording`` (one new or retagged), ``wake_debug/removed``
   * (their ids), ``wake_debug/state``, ``settings/state`` and
   * ``wake_words/state`` as they happen (the last also at once, from a
   * server that has wake words to edit). Lost on a disconnect: subscribe again on the next
   * ``onConnected``. */
  async subscribe(callback: SubscriptionCallback): Promise<void> {
    const messageId = this._nextMessageId();
    this._subscriptions.set(messageId, callback);
    await this._send<unknown>("subscribe", undefined, 10000, messageId);
  }

  setSensitivity(sensitivity: Sensitivity): Promise<SettingsState> {
    return this.sendCommand<SettingsState>("settings/sensitivity", { sensitivity });
  }

  /** ``wakeWord``'s own sensitivity; ``null`` gives it the app's again. */
  setWakeWordSensitivity(
    wakeWord: string,
    sensitivity: Sensitivity | null
  ): Promise<SettingsState> {
    return this.sendCommand<SettingsState>("settings/sensitivity", {
      wake_word: wakeWord,
      sensitivity,
    });
  }

  /** Each word of ``phrase`` and the pronunciations ``wakeWord`` would use. */
  lookUpPhrase(wakeWord: string, phrase: string): Promise<LookedUpWord[]> {
    return this.sendCommand<LookedUpWord[]>("wake_words/lookup", {
      wake_word: wakeWord,
      phrase,
    });
  }

  /** ``phonemes`` tidied, or an ``invalid_args`` error naming the ones the
   * model does not have. */
  checkPhonemes(wakeWord: string, phonemes: string): Promise<string> {
    return this.sendCommand<string>("wake_words/check_phonemes", {
      wake_word: wakeWord,
      phonemes,
    });
  }

  /** Verify ``wakeWord`` with ``edit`` from now on: answered once it is
   * built and in use. */
  editWakeWord(wakeWord: string, edit: WakeWordEdit): Promise<WakeWordsState> {
    return this.sendCommand<WakeWordsState>(
      "wake_words/set",
      { wake_word: wakeWord, edit },
      EDIT_TIMEOUT_MS
    );
  }

  /** ``wakeWord`` as wake.yaml has it again. */
  resetWakeWord(wakeWord: string): Promise<WakeWordsState> {
    return this.sendCommand<WakeWordsState>(
      "wake_words/reset",
      { wake_word: wakeWord },
      EDIT_TIMEOUT_MS
    );
  }

  setDebugMode(enabled: boolean): Promise<WakeDebugState> {
    return this.sendCommand<WakeDebugState>("wake_debug/enable", { enabled });
  }

  /** ``null`` takes the tag off again. */
  /** Tag every one of ``ids``, or none of them. */
  tagRecordings(ids: string[], tag: Tag | null): Promise<Recording[]> {
    return this.sendCommand<Recording[]>("wake_debug/tag", { ids, tag });
  }

  deleteRecordings(ids: string[]): Promise<string[]> {
    return this.sendCommand<string[]>("wake_debug/delete", { ids });
  }

  clearRecordings(): Promise<string[]> {
    return this.sendCommand<string[]>("wake_debug/clear");
  }

  /** Per wake word, what its tagged recordings would have come to at each
   * sensitivity, and the one to use. */
  suggestSensitivity(): Promise<SensitivitySuggestion[]> {
    return this.sendCommand<SensitivitySuggestion[]>("wake_debug/suggest");
  }

  // ------------------------------------------------------------------

  sendCommand<T = unknown>(
    command: string,
    args?: Record<string, unknown>,
    timeout = 10000
  ): Promise<T> {
    return this._send<T>(command, args, timeout, this._nextMessageId());
  }

  private _send<T>(
    command: string,
    args: Record<string, unknown> | undefined,
    timeout: number,
    messageId: string
  ): Promise<T> {
    const ws = this._ws;
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      return Promise.reject(new Error("WebSocket not connected"));
    }
    const message: CommandMessage = { command, message_id: messageId };
    if (args && Object.keys(args).length > 0) message.args = args;

    return new Promise<T>((resolve, reject) => {
      const timer = setTimeout(() => {
        this._pending.delete(messageId);
        reject(new CommandTimeoutError(command, timeout));
      }, timeout);
      this._pending.set(messageId, {
        resolve: (result) => {
          clearTimeout(timer);
          resolve(result as T);
        },
        reject: (error) => {
          clearTimeout(timer);
          reject(error);
        },
      });
      ws.send(JSON.stringify(message));
    });
  }

  private _nextMessageId(): string {
    return String(++this._messageId);
  }

  private _onMessage(event: MessageEvent): void {
    this._liveness.noteMessage();
    let data: Record<string, unknown>;
    try {
      data = JSON.parse(event.data as string);
    } catch {
      console.error("Invalid JSON from WebSocket");
      return;
    }

    if ("server_version" in data) {
      this._serverInfo = data as unknown as ServerInfoMessage;
      this._connected = true;
      this._reconnectDelay = 1000;
      this._clearConnectTimeout();
      this._liveness.startHeartbeat();
      this.onConnected?.(this._serverInfo);
      return;
    }

    const messageId = data.message_id as string | null;
    if (!messageId) return;

    if ("error_code" in data) {
      const err = data as unknown as ErrorMessage;
      const pending = this._pending.get(messageId);
      if (pending) {
        this._pending.delete(messageId);
        pending.reject(new APIError(err.error_code, err.details));
      }
      this._subscriptions.delete(messageId);
      return;
    }
    if ("event" in data) {
      const evt = data as unknown as EventMessage;
      this._subscriptions.get(messageId)?.(evt.event, evt.data);
      return;
    }
    if ("result" in data) {
      const pending = this._pending.get(messageId);
      if (pending) {
        this._pending.delete(messageId);
        pending.resolve((data as unknown as ResultMessage).result);
      }
    }
  }

  private _onNetworkOnline(): void {
    if (this._intentionalDisconnect || this._connected) return;
    const stalled = this._ws;
    if (stalled && stalled.readyState === WebSocket.CONNECTING) this._forceClose(stalled);
    this._reconnectDelay = 1000;
    if (this._reconnectTimer) {
      clearTimeout(this._reconnectTimer);
      this._reconnectTimer = null;
    }
    if (!this._ws) this.connect();
  }

  private _clearConnectTimeout(): void {
    if (this._connectTimeoutTimer) {
      clearTimeout(this._connectTimeoutTimer);
      this._connectTimeoutTimer = null;
    }
  }

  private _forceClose(ws: WebSocket): void {
    ws.close();
    if (this._ws === ws) this._onClose();
  }

  private _onClose(): void {
    const wasConnected = this._connected;
    this._connected = false;
    this._ws = null;
    this._liveness.stopHeartbeat();
    this._clearConnectTimeout();

    for (const pending of this._pending.values()) {
      pending.reject(new Error("WebSocket connection closed"));
    }
    this._pending.clear();
    this._subscriptions.clear();

    if (wasConnected) {
      try {
        this.onDisconnected?.();
      } catch (err) {
        console.error("[WS] onDisconnected handler threw", err);
      }
    }

    if (!this._intentionalDisconnect) {
      const offline = globalThis.navigator?.onLine === false;
      const delay = offline ? RECONNECT_MAX_DELAY_MS : this._reconnectDelay;
      if (!offline) {
        this._reconnectDelay = Math.min(this._reconnectDelay * 2, RECONNECT_MAX_DELAY_MS);
      }
      this._reconnectTimer = setTimeout(() => {
        this._reconnectTimer = null;
        this.connect();
      }, delay);
    }
  }
}

function defaultUrl(): string {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${window.location.host}${BASE_PATH}ws`;
}

/** Where a recording's WAV is, relative to the page's ``<base href>``. */
export function recordingUrl(id: string): string {
  return `api/wake_debug/recordings/${encodeURIComponent(id)}.wav`;
}

/** The zip of every recording, or of the tagged ones. */
export function archiveUrl(taggedOnly: boolean): string {
  return `api/wake_debug/archive.zip${taggedOnly ? "?tagged=1" : ""}`;
}
