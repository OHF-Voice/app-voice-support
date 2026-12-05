/**
 * Reading a recording's WAV for its waveform. The server writes 16-bit mono
 * PCM; this reads that and nothing else, and walks the chunks rather than
 * assuming a 44-byte header.
 */

export interface Pcm {
  sampleRate: number;
  /** -1 to 1. */
  samples: Float32Array;
}

export function parseWav(buffer: ArrayBuffer): Pcm {
  const view = new DataView(buffer);
  const tag = (offset: number) =>
    String.fromCharCode(
      view.getUint8(offset),
      view.getUint8(offset + 1),
      view.getUint8(offset + 2),
      view.getUint8(offset + 3)
    );
  if (buffer.byteLength < 12 || tag(0) !== "RIFF" || tag(8) !== "WAVE") {
    throw new Error("not a WAV file");
  }

  let sampleRate = 0;
  let offset = 12;
  while (offset + 8 <= buffer.byteLength) {
    const id = tag(offset);
    const size = view.getUint32(offset + 4, true);
    const body = offset + 8;
    if (id === "fmt ") {
      const format = view.getUint16(body, true);
      const channels = view.getUint16(body + 2, true);
      const bits = view.getUint16(body + 14, true);
      if (format !== 1 || channels !== 1 || bits !== 16) {
        throw new Error("not 16-bit mono PCM");
      }
      sampleRate = view.getUint32(body + 4, true);
    } else if (id === "data") {
      if (!sampleRate) throw new Error("data before fmt");
      const end = Math.min(body + size, buffer.byteLength);
      const samples = new Float32Array(Math.floor((end - body) / 2));
      for (let i = 0; i < samples.length; i++) {
        samples[i] = view.getInt16(body + i * 2, true) / 32768;
      }
      return { sampleRate, samples };
    }
    // Chunks are padded to an even length.
    offset = body + size + (size % 2);
  }
  throw new Error("no audio in the WAV file");
}

/** The lowest and highest sample in each of ``buckets`` equal stretches:
 * what a waveform of that many columns draws. */
export function peaks(samples: Float32Array, buckets: number): Float32Array {
  const out = new Float32Array(buckets * 2);
  if (samples.length === 0 || buckets <= 0) return out;
  const per = samples.length / buckets;
  for (let bucket = 0; bucket < buckets; bucket++) {
    const start = Math.floor(bucket * per);
    const end = Math.max(start + 1, Math.floor((bucket + 1) * per));
    let low = 0;
    let high = 0;
    for (let i = start; i < end && i < samples.length; i++) {
      const sample = samples[i];
      if (sample < low) low = sample;
      if (sample > high) high = sample;
    }
    out[bucket * 2] = low;
    out[bucket * 2 + 1] = high;
  }
  return out;
}
