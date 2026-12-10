import { describe, expect, it } from "vitest";

import { PAGES, pageFromPath, pagePath } from "../src/util/route.js";

// Under vitest the page is mounted at "/" (no document to read a base from).
describe("pages", () => {
  it("are found from their path", () => {
    expect(pageFromPath("/settings")).toBe("settings");
    expect(pageFromPath("/debug")).toBe("debug");
    expect(pageFromPath("/debug/")).toBe("debug");
  });

  it("fall back to the first page for the base and anything unknown", () => {
    expect(PAGES[0]).toBe("settings");
    expect(pageFromPath("/")).toBe("settings");
    expect(pageFromPath("/recordings")).toBe("settings");
    expect(pageFromPath("/debug/more")).toBe("settings");
  });

  it("link under the base", () => {
    expect(pagePath("debug")).toBe("/debug");
    expect(pageFromPath(pagePath("debug"))).toBe("debug");
  });
});
