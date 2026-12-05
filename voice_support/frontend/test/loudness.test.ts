import { describe, expect, it } from "vitest";

import {
  balanceDb,
  dbToGain,
  MAX_BOOST_DB,
  MAX_CUT_DB,
  TARGET_DB,
} from "../src/util/loudness.js";

describe("balanceDb", () => {
  it("brings a recording's loudest stretch to the target", () => {
    // A Voice PE across the room
    expect(balanceDb(-35)).toBe(TARGET_DB + 35);
    // A microphone close by
    expect(balanceDb(-14)).toBe(TARGET_DB + 14);
  });

  it("goes only so far either way", () => {
    // Digital silence stays silent rather than becoming hiss
    expect(balanceDb(-180)).toBe(MAX_BOOST_DB);
    expect(balanceDb(-1)).toBe(-MAX_CUT_DB);
  });

  it("leaves alone what was never measured", () => {
    expect(balanceDb(null)).toBe(0);
    expect(balanceDb(undefined)).toBe(0);
    expect(balanceDb(Number.NaN)).toBe(0);
  });
});

describe("dbToGain", () => {
  it("is an amplitude ratio", () => {
    expect(dbToGain(0)).toBe(1);
    expect(dbToGain(20)).toBeCloseTo(10);
    expect(dbToGain(-6)).toBeCloseTo(0.501, 3);
  });
});
