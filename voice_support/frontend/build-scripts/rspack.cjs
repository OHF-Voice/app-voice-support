// Adapted from the ESPHome Device Builder's frontend
// (esphome/device-builder-frontend, Apache-2.0): the same bundler, loaders and
// mount-anywhere output, without its second (ESPHome Web) build.
const fs = require("fs");
const path = require("path");
const rspack = require("@rspack/core");

const ROOT_DIR = path.resolve(__dirname, "..");
const SRC_DIR = path.resolve(ROOT_DIR, "src");
const OUTPUT_DIR = path.resolve(ROOT_DIR, "dist");
const PUBLIC_DIR = path.resolve(ROOT_DIR, "public");

// The page's server in a checkout: `python3 -m voice --ui-port 8099`.
const parsedBackendPort = parseInt(process.env.BACKEND_PORT, 10);
const BACKEND_PORT =
  Number.isFinite(parsedBackendPort) && parsedBackendPort > 0 ? parsedBackendPort : 8099;

const moduleRules = () => ({
  rules: [
    {
      test: /\.ts$/,
      exclude: /node_modules/,
      use: [
        {
          loader: "builtin:swc-loader",
          options: {
            jsc: {
              parser: { syntax: "typescript", decorators: true },
              transform: {
                legacyDecorator: true,
                decoratorMetadata: false,
                useDefineForClassFields: false,
              },
              target: "es2021",
            },
          },
        },
      ],
      resolve: { fullySpecified: false },
    },
    { test: /\.css$/, type: "asset/source" },
  ],
});

const resolveConfig = () => ({
  extensions: [".ts", ".js", ".json"],
  extensionAlias: { ".js": [".ts", ".js"] },
});

// The server swaps this for where the page is mounted (`voice/ui/server.py`);
// the dev server has nobody to do that, so it is "/" there.
const BASE_PLACEHOLDER = /__VOICE_BASE_HREF__/g;

const createRspackConfig = ({ isProdBuild = false } = {}) => ({
  name: "voice-frontend",
  mode: isProdBuild ? "production" : "development",
  target: "browserslist:modern",
  // eval-based source maps clash with the page's CSP (no 'unsafe-eval').
  devtool: isProdBuild ? "nosources-source-map" : "cheap-module-source-map",
  entry: { app: path.resolve(SRC_DIR, "entrypoint.ts") },
  node: false,
  module: moduleRules(),
  optimization: {
    minimizer: isProdBuild
      ? [new rspack.SwcJsMinimizerRspackPlugin({ extractComments: true })]
      : [],
    moduleIds: isProdBuild ? "deterministic" : "named",
    chunkIds: isProdBuild ? "deterministic" : "named",
  },
  plugins: [
    new rspack.DefinePlugin({
      __DEV__: JSON.stringify(!isProdBuild),
      __BUILD_VERSION__: JSON.stringify(
        require(path.resolve(ROOT_DIR, "package.json")).version
      ),
    }),
    new rspack.HtmlRspackPlugin({
      templateContent: fs
        .readFileSync(path.resolve(PUBLIC_DIR, "index.html"), "utf-8")
        .replace(BASE_PLACEHOLDER, isProdBuild ? "__VOICE_BASE_HREF__" : "/"),
      inject: "body",
    }),
    new rspack.CopyRspackPlugin({
      patterns: [
        {
          from: path.resolve(PUBLIC_DIR, "assets"),
          to: path.resolve(OUTPUT_DIR, "assets"),
          noErrorOnMissing: true,
        },
      ],
    }),
  ],
  resolve: resolveConfig(),
  // Web Awesome and its theme are most of it; it is served from the same
  // machine, once, and cached by its hash.
  performance: { maxAssetSize: 512000, maxEntrypointSize: 512000 },
  output: {
    filename: isProdBuild ? "[name].[contenthash].js" : "[name].js",
    chunkFilename: isProdBuild ? "[name].[contenthash].js" : "[name].js",
    path: OUTPUT_DIR,
    // Resolved at runtime from the entry script's URL, so one build loads
    // from `/`, from `/api/hassio_ingress/<token>/`, or from behind a proxy.
    publicPath: "auto",
    clean: true,
    hashFunction: "xxhash64",
  },
  devServer: {
    static: { directory: PUBLIC_DIR },
    port: 5173,
    hot: true,
    client: { webSocketURL: { pathname: "/hmr-ws" } },
    webSocketServer: { options: { path: "/hmr-ws" } },
    historyApiFallback: { disableDotRule: true },
    proxy: [
      {
        context: ["/ws"],
        target: `ws://localhost:${BACKEND_PORT}`,
        ws: true,
      },
      {
        // Recordings and the archive.
        context: ["/api"],
        target: `http://localhost:${BACKEND_PORT}`,
      },
    ],
  },
});

module.exports = { createRspackConfig, BACKEND_PORT };
