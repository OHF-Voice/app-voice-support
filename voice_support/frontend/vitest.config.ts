import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    include: ["test/**/*.test.ts"],
    // Clears document.body between tests (see test/_setup-dom.ts).
    setupFiles: ["./test/_setup-dom.ts"],
    environment: "node",
    globals: false,
    silent: true,
  },
  resolve: {
    extensions: [".ts", ".js"],
  },
});
