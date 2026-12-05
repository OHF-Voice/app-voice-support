// From the ESPHome Device Builder frontend (esphome/device-builder-frontend, Apache-2.0).
import { vi } from "vitest";

// Stubs the Web Awesome components every dialog test must mock (real ones
// crash under happy-dom). Import for side effect before any component
// import, with the relative path matching the test's depth:
//   import "../_mock-webawesome.js";
// The vi.mock calls run when this module is evaluated, so they register
// before later imports pull in the components.
vi.mock("@home-assistant/webawesome/dist/components/dialog/dialog.js", () => ({}));
vi.mock("@home-assistant/webawesome/dist/components/icon/icon.js", () => ({}));
vi.mock("@home-assistant/webawesome/dist/components/spinner/spinner.js", () => ({}));
vi.mock("@home-assistant/webawesome/dist/components/tooltip/tooltip.js", () => ({}));
vi.mock("@home-assistant/webawesome/dist/components/avatar/avatar.js", () => ({}));
vi.mock("@home-assistant/webawesome/dist/components/badge/badge.js", () => ({}));
vi.mock("@home-assistant/webawesome/dist/components/callout/callout.js", () => ({}));
vi.mock("@home-assistant/webawesome/dist/components/option/option.js", () => ({}));
vi.mock("@home-assistant/webawesome/dist/components/select/select.js", () => ({}));
vi.mock("@home-assistant/webawesome/dist/components/icon/library.js", () => ({
  registerIconLibrary: () => undefined,
}));
