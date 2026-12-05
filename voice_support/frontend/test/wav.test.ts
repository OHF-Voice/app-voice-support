import { describe, expect, it } from "vitest";

import { parseWav, peaks } from "../src/util/wav.js";

/** A WAV as Python's ``wave`` writes it, with an optional chunk before the
 * audio, as other writers add. */
function wav(samples: number[], { extra = false, bits = 16 } = {}): ArrayBuffer {
  const chunks: [string, Uint8Array][] = [];
  const fmt = new DataView(new ArrayBuffer(16));
  fmt.setUint16(0, 1, true);
  fmt.setUint16(2, 1, true);
  fmt.setUint32(4, 16000, true);
  fmt.setUint32(8, 32000, true);
  fmt.setUint16(12, 2, true);
  fmt.setUint16(14, bits, true);
  chunks.push(["fmt ", new Uint8Array(fmt.buffer)]);
  if (extra) chunks.push(["LIST", new Uint8Array([1, 2, 3])]);
  const data = new DataView(new ArrayBuffer(samples.length * 2));
  samples.forEach((sample, i) => data.setInt16(i * 2, sample, true));
  chunks.push(["data", new Uint8Array(data.buffer)]);

  const size = chunks.reduce(
    (total, [, body]) => total + 8 + body.length + (body.length % 2),
    12
  );
  const out = new Uint8Array(size);
  const view = new DataView(out.buffer);
  const tag = (offset: number, text: string) =>
    [...text].forEach((c, i) => view.setUint8(offset + i, c.charCodeAt(0)));
  tag(0, "RIFF");
  view.setUint32(4, size - 8, true);
  tag(8, "WAVE");
  let offset = 12;
  for (const [id, body] of chunks) {
    tag(offset, id);
    view.setUint32(offset + 4, body.length, true);
    out.set(body, offset + 8);
    offset += 8 + body.length + (body.length % 2);
  }
  return out.buffer;
}

describe("parseWav", () => {
  it("reads 16-bit mono PCM", () => {
    const pcm = parseWav(wav([0, 16384, -32768, 32767]));
    expect(pcm.sampleRate).toBe(16000);
    expect([...pcm.samples]).toEqual([0, 0.5, -1, 32767 / 32768]);
  });

  it("walks past chunks it does not need, odd-sized ones included", () => {
    expect([...parseWav(wav([100, -100], { extra: true })).samples]).toHaveLength(2);
  });

  it("refuses what it cannot read", () => {
    expect(() => parseWav(new ArrayBuffer(4))).toThrow(/not a WAV/);
    expect(() => parseWav(wav([1], { bits: 8 }))).toThrow(/16-bit mono/);
  });
});

describe("peaks", () => {
  it("gives each column its lowest and highest sample", () => {
    const samples = Float32Array.from([0.1, -0.5, 0.3, 0.9, -0.2, 0]);
    expect([...peaks(samples, 2)].map((v) => Math.round(v * 10) / 10)).toEqual([
      -0.5, 0.3, -0.2, 0.9,
    ]);
  });

  it("is empty for no audio", () => {
    expect([...peaks(new Float32Array(0), 3)]).toEqual([0, 0, 0, 0, 0, 0]);
  });
});
