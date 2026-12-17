# AG-UI Dojo deployment status

The local deployment builds the vendored AG-UI Dojo app on the host. PostgreSQL, database initialization, chat, and forecast run in Docker Compose. [Deployment commands](../README.md#launch-the-full-local-app)

## Work record

| Date | Work | Result |
| --- | --- | --- |
| 2026-12-16 | Added separate host build and start commands and restored the Stock Advisor chat and chart integration in Dojo. | The launcher stages a copy of the vendored workspace under `.dojo/`. [Launcher](../scripts/dojo.mjs) |
| 2026-12-16 to 2026-12-17 | Ran the first native Windows build. | The pinned dependency install and Nx SDK and integration builds completed. The run was interrupted during the Next.js production build before it produced a build ID. |
| 2026-12-17 | Restarted the production build using the existing dependency cache. | Build output is recorded locally in `.dojo/production-build.log`. |
| 2026-12-17 | Resumed the paused Compose services. | Compose confirmed PostgreSQL, chat, and forecast were healthy and database initialization exited successfully. |
| 2026-12-17 | Diagnosed a Webpack error during production compilation and restarted the build. | Webpack rejected an optional `AudioBlock` export missing from the pinned AWS Strands SDK. The rebuilt package uses a dynamic lookup. Retry output is in `.dojo/production-build-retry.log`. |
| 2026-12-17 | Completed the native Windows production build and started Dojo with the README command. | Next.js passed TypeScript checking, generated all 44 static pages, and wrote a production build ID. The Pydantic AI chat page returned HTTP 200 on port 3000. |
| 2026-12-17 | Verified the synthetic demo through the host Dojo server in Chrome. | The same-origin CopilotKit stream completed successfully. The page rendered the synthetic Today price of ₹119.25 and live chart canvases for Earlier and Next. |

## Deployment checklist

- [x] Confirm the production build finishes and writes `.dojo/ag-ui-fork/apps/dojo/.next/BUILD_ID`.
- [x] Launch the host Dojo server on `127.0.0.1:3000` against the healthy Compose backend.
- [x] Open the Pydantic AI agentic chat in Dojo and send `Show Earlier, Today and Next for DEMO`. Confirm the synthetic Today price and both charts appear.
