import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { APIError } from "../../src/api/api-error.js";
import { archiveUrl, recordingUrl, VoiceApi } from "../../src/api/voice-api.js";

/** Just enough of a browser WebSocket: records what is sent, and lets a
 * test play the server. */
class FakeSocket extends EventTarget {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSED = 3;
  static last: FakeSocket | null = null;

  readyState = FakeSocket.OPEN;
  sent: Record<string, unknown>[] = [];

  constructor(public url: string) {
    super();
    FakeSocket.last = this;
  }

  send(data: string): void {
    this.sent.push(JSON.parse(data));
  }

  close(): void {
    this.readyState = FakeSocket.CLOSED;
    this.dispatchEvent(new Event("close"));
  }

  receive(message: unknown): void {
    this.dispatchEvent(new MessageEvent("message", { data: JSON.stringify(message) }));
  }
}

const HELLO = {
  server_version: "1.0",
  user_id: "u-1",
  user_name: "Alex",
  requires_auth: false,
};

function connected(): { api: VoiceApi; socket: FakeSocket } {
  const api = new VoiceApi(() => "ws://test/ws");
  api.connect();
  const socket = FakeSocket.last!;
  socket.receive(HELLO);
  return { api, socket };
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("WebSocket", FakeSocket);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("VoiceApi", () => {
  it("is connected once the server says hello", () => {
    const api = new VoiceApi(() => "ws://test/ws");
    const onConnected = vi.fn();
    api.onConnected = onConnected;
    api.connect();
    expect(api.connected).toBe(false);

    FakeSocket.last!.receive(HELLO);
    expect(api.connected).toBe(true);
    expect(onConnected).toHaveBeenCalledWith(HELLO);
    expect(api.serverInfo?.user_id).toBe("u-1");
  });

  it("answers a command with its result", async () => {
    const { api, socket } = connected();
    const answer = api.tagRecordings(["20261205-143012-345-ab12"], "wake_word");
    const sent = socket.sent[0];
    expect(sent).toMatchObject({
      command: "wake_debug/tag",
      args: { ids: ["20261205-143012-345-ab12"], tag: "wake_word" },
    });
    socket.receive({ message_id: sent.message_id, result: [{ tag: "wake_word" }] });
    await expect(answer).resolves.toEqual([{ tag: "wake_word" }]);
  });

  it("sends an untagging as a null tag", () => {
    const { api, socket } = connected();
    void api.tagRecordings(["20261205-143012-345-ab12"], null);
    expect(socket.sent[0].args).toEqual({ ids: ["20261205-143012-345-ab12"], tag: null });
  });

  it("sets the sensitivity", async () => {
    const { api, socket } = connected();
    const answer = api.setSensitivity("fewer_misses");
    expect(socket.sent[0]).toMatchObject({
      command: "settings/sensitivity",
      args: { sensitivity: "fewer_misses" },
    });
    const state = {
      sensitivity: "fewer_misses",
      sensitivities: ["fewer_false_wakes", "balanced", "fewer_misses"],
      adjustable: true,
    };
    socket.receive({ message_id: socket.sent[0].message_id, result: state });
    await expect(answer).resolves.toEqual(state);
  });

  it("turns an error into an APIError with its code", async () => {
    const { api, socket } = connected();
    const answer = api.deleteRecordings(["nope"]);
    socket.receive({
      message_id: socket.sent[0].message_id,
      error_code: "invalid_args",
      details: "ids must be a list of strings",
    });
    await expect(answer).rejects.toBeInstanceOf(APIError);
    await expect(answer).rejects.toMatchObject({ errorCode: "invalid_args" });
  });

  it("hands a subscription its events", async () => {
    const { api, socket } = connected();
    const events: [string, unknown][] = [];
    const subscribed = api.subscribe((event, data) => events.push([event, data]));
    const id = socket.sent[0].message_id;
    expect(socket.sent[0].command).toBe("subscribe");

    socket.receive({ message_id: id, result: { subscribed: true } });
    await subscribed;
    socket.receive({
      message_id: id,
      event: "wake_debug/state",
      data: { enabled: true },
    });
    socket.receive({ message_id: id, event: "wake_debug/removed", data: ["a"] });
    expect(events).toEqual([
      ["wake_debug/state", { enabled: true }],
      ["wake_debug/removed", ["a"]],
    ]);
  });

  it("gives up waiting on a command that is never answered", async () => {
    const { api } = connected();
    const answer = api.clearRecordings();
    vi.advanceTimersByTime(10001);
    await expect(answer).rejects.toThrow(/timed out/);
  });

  it("fails what is pending when the connection drops, then connects again", async () => {
    const { api, socket } = connected();
    const onDisconnected = vi.fn();
    api.onDisconnected = onDisconnected;
    const answer = api.setDebugMode(true);

    socket.close();
    await expect(answer).rejects.toThrow(/closed/);
    expect(api.connected).toBe(false);
    expect(onDisconnected).toHaveBeenCalledOnce();

    vi.advanceTimersByTime(1000);
    expect(FakeSocket.last).not.toBe(socket);
  });

  it("refuses to send while not connected", async () => {
    const api = new VoiceApi(() => "ws://test/ws");
    await expect(api.setDebugMode(false)).rejects.toThrow(/not connected/);
  });
});

describe("URLs", () => {
  it("are relative, so they resolve under ingress's base", () => {
    expect(recordingUrl("20261205-143012-345-ab12")).toBe(
      "api/wake_debug/recordings/20261205-143012-345-ab12.wav"
    );
    expect(archiveUrl(false)).toBe("api/wake_debug/archive.zip");
    expect(archiveUrl(true)).toBe("api/wake_debug/archive.zip?tagged=1");
  });
});
