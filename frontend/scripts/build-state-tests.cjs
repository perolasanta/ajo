// Bundles the page-render tests with test-only query and button stand-ins.
// No new dependencies: esbuild ships with Vite, which is already installed.
const path = require("node:path");
const esbuild = require(path.join(__dirname, "..", "node_modules", "esbuild"));

const root = path.resolve(__dirname, "..");
const support = path.join(root, "src", "testSupport");

esbuild
  .build({
    entryPoints: [path.join(root, "scripts", "uiStateWiring.entry.mjs")],
    bundle: true,
    platform: "node",
    format: "cjs",
    target: "node20",
    outfile: path.join(root, "src", "uiStateWiring.generated.cjs"),
    nodePaths: [path.join(root, "node_modules")],
    alias: { "@tanstack/react-query": path.join(support, "queryStub.mjs") },
    plugins: [
      {
        name: "capture-buttons",
        setup(build) {
          build.onResolve({ filter: /Button$/ }, (args) => {
            if (args.path === "../ui/Button" || args.path === "./Button") {
              return { path: path.join(support, "buttonStub.mjs") };
            }
            return undefined;
          });
        },
      },
    ],
    logLevel: "error",
  })
  .catch((error) => {
    console.error(error.message);
    process.exit(1);
  });
