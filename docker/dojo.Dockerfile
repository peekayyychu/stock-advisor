FROM node:22-bookworm-slim AS widgets

WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/src/ ./src/
RUN npm exec --no -- esbuild src/widgets.js --bundle --format=esm --outfile=/web/widgets.mjs

FROM node:22-bookworm-slim

ENV NX_DAEMON=false \
    NEXT_TELEMETRY_DISABLED=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends protobuf-compiler \
    && rm -rf /var/lib/apt/lists/* \
    && corepack enable \
    && mkdir -p /app \
    && chown node:node /app

WORKDIR /app
COPY --chown=node:node ag-ui-fork/ .
COPY --chown=node:node docker/dojo/ apps/dojo/src/components/stock-advisor/
COPY --chown=node:node --from=widgets /web/widgets.mjs /web/src/widgets.css apps/dojo/src/components/stock-advisor/
USER node

RUN pnpm install --frozen-lockfile

# The pinned LangGraph release ships the same package version with compiled files.
RUN npm pack --ignore-scripts --pack-destination /tmp @ag-ui/langgraph@0.0.48 \
    && tar -xzf /tmp/ag-ui-langgraph-0.0.48.tgz --strip-components=1 \
        -C integrations/langgraph/typescript package/dist \
    && rm /tmp/ag-ui-langgraph-0.0.48.tgz

# The upstream root layout adds public-site trackers. Remove them from the local image.
RUN node <<'JS'
const { readFileSync, writeFileSync } = require("node:fs");
const file = "apps/dojo/src/app/layout.tsx";
const source = readFileSync(file, "utf8");
const trackingHead = /^      <head>\r?\n[\s\S]*?^      <\/head>\r?\n/m;
const head = source.match(trackingHead)?.[0];
if (!head || !["hubspot-script", "gtag-loader", "gtag-init", "rb2b-script", "reo-init-script"].every(id => head.includes(id))) {
  throw new Error("The Dojo tracking layout changed. Review the local image patch.");
}
const localSource = source.replace(trackingHead, "")
  .replace(/^import Script from "next\/script";\r?\n/m, "")
  .replace(/^import \{ PHProvider \}.*\r?\n/m, "")
  .replace(/^import \{ ScarfPixel \}.*\r?\n/m, "")
  .replace(/^const REO_KEY = .*\r?\n/m, "")
  .replace(/^        <\/?PHProvider>\r?\n/gm, "")
  .replace(/^          <ScarfPixel \/>\r?\n/m, "");
writeFileSync(file, localSource);

const chatFile = "apps/dojo/src/app/[integrationId]/feature/(v2)/agentic_chat/page.tsx";
const chatSource = readFileSync(chatFile, "utf8");
const clientDirective = /^"use client";\r?\n/;
const integration = '  const { integrationId } = React.use(params);';
if (!clientDirective.test(chatSource) || !chatSource.includes(integration)) {
  throw new Error("The Dojo agentic chat entry point changed. Review the Stock Advisor integration.");
}
writeFileSync(
  chatFile,
  chatSource.replace(clientDirective, '$&import StockChat from "@/components/stock-advisor/stock-chat";\n')
    .replace(integration, '$&\n  if (integrationId === "pydantic-ai") return <StockChat />;\n'),
);

const langgraphFile = "integrations/langgraph/typescript/package.json";
const langgraph = JSON.parse(readFileSync(langgraphFile, "utf8"));
if (langgraph.version !== "0.0.48") {
  throw new Error("Update the prebuilt LangGraph release for this checkout.");
}
langgraph.scripts.build = "test -s dist/index.mjs && test -s dist/middlewares/index.mjs";
writeFileSync(langgraphFile, JSON.stringify(langgraph, null, 2) + "\n");

const dojoFile = "apps/dojo/package.json";
const dojo = JSON.parse(readFileSync(dojoFile, "utf8"));
dojo.scripts.build = "tsx scripts/generate-content-json.ts";
writeFileSync(dojoFile, JSON.stringify(dojo, null, 2) + "\n");
JS

RUN pnpm build --projects=demo-viewer --parallel=2 --outputStyle=stream

EXPOSE 3000
CMD ["pnpm", "--filter", "demo-viewer", "exec", "next", "dev", "--webpack", "--hostname", "0.0.0.0", "--port", "3000"]
