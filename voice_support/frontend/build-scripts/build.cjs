const { createRspackConfig } = require("./rspack.cjs");
const rspack = require("@rspack/core");

const compiler = rspack.rspack(createRspackConfig({ isProdBuild: true }));

compiler.run((err, stats) => {
  if (err) {
    console.error(err);
    process.exit(1);
  }
  console.log(stats.toString({ colors: true, chunks: false, modules: false }));
  if (stats.hasErrors()) {
    process.exitCode = 1;
  }
  compiler.close((closeErr) => {
    if (closeErr) console.error(closeErr);
  });
});
