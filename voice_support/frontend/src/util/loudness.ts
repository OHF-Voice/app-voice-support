/**
 * Playing every recording at about one loudness. Satellites send what their
 * microphones picked up, as it was: in 31 calls recorded on a Voice PE, a
 * wake word's loudest stretch was at a median of -36 dBFS and as low as -44,
 * where a microphone close by puts it nearer -10. Each recording's
 * ``audio.level_db`` (its loudest stretch, which the server measures) is
 * brought to ``TARGET_DB``, within limits, and a limiter after the gain keeps
 * a loud click in a quiet recording from blaring.
 *
 * Only playback changes. The WAVs, and the archive, are as the satellite sent
 * them.
 */

/** Where the loudest stretch of a recording plays, in dB of full scale. */
export const TARGET_DB = -20;

/** At most this much louder: a recording of near silence stays near silent. */
export const MAX_BOOST_DB = 36;

/** At most this much quieter. */
export const MAX_CUT_DB = 12;

/** How much louder (or, below zero, quieter) to play a recording whose
 * loudest stretch is at ``levelDb``. Nothing for a level not measured. */
export function balanceDb(levelDb: number | null | undefined): number {
  if (levelDb === null || levelDb === undefined || !Number.isFinite(levelDb)) return 0;
  return Math.min(MAX_BOOST_DB, Math.max(-MAX_CUT_DB, TARGET_DB - levelDb));
}

export function dbToGain(db: number): number {
  return 10 ** (db / 20);
}
