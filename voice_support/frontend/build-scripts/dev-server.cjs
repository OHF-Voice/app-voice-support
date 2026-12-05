const { createRspackConfig, BACKEND_PORT } = require("./rspack.cjs");
const { RspackDevServer } = require("@rspack/dev-server");
const rspack = require("@rspack/core");

const config = createRspackConfig({ isProdBuild: false });

// PORT lets a harness run the dev server beside another on a free port.
const envPort = parseInt(process.env.PORT, 10);
if (Number.isFinite(envPort) && envPort > 0) {
  config.devServer.port = envPort;
}

const compiler = rspack.rspack(config);
const server = new RspackDevServer(config.devServer, compiler);

server.start().then(() => {
  console.log(`\n  Page: http://localhost:${config.devServer.port}/`);
  console.log(`  /ws and /api proxied to localhost:${BACKEND_PORT}\n`);
});
