---
name: humanoit
description: Use when shaping, dressing, grooming or posing a 3D character in a browser editor, fitting a face or clothes to references, editing garment patterns, or connecting an assistant to Humanoit (humanoit.dev) over MCP.
---

# Humanoit

Browser editor (Three.js) for faces, bodies, strand hair, pattern-based clothing and poses.
Exports rigged GLB, OBJ, measurements CSV. Desktop Chrome or Edge only.

Source: https://github.com/azakhary/humanoit (checked at `7c9c898`). Code is MIT.
Models, maps and artwork are **not** covered by MIT: read `LICENSES.md` before shipping an export.

## Ways to use it

| Goal | Path |
| --- | --- |
| Just edit a character | Hosted editor, https://humanoit.dev/ |
| Change the code | Clone, `npm ci`, `npm run test:public` (Node 22.12+) |
| Run the editor locally | `npm run dev`, port 5848. Needs private character files, below |
| Let an assistant edit | MCP bridge `mcp/server.mjs`, below |

**A fresh clone cannot show a character.** `npm run dev` needs a private asset directory
(`HUMANOIT_PREVIEW_HOME`, see `docs/packages.md`) that the repository does not include.

## MCP

```json
{"mcpServers": {"humanoit": {"command": "node",
  "args": ["/abs/path/humanoit/mcp/server.mjs", "https://humanoit.dev"]}}}
```

The argument is the exact editor origin from the address bar. The user then enables
**Settings → Integrations → AI assistant (MCP)** and gives a one-time pairing code.
The code goes only into the `humanoit_pair` tool call.

The bridge talks over loopback, so it must run **on the same computer as the browser**.
A cloud session cannot reach it.

## Upstream skills

The clone ships detailed skills. Read the matching one before fitting work:
`skills/humanoit-{fitting,body,face,hair,clothing,hands,feet,smoothing,stylization,anime,tripo,wizard}/SKILL.md`
and `mcp/SKILL.md`. Start with `humanoit-fitting` for likeness work.

The wizard can trigger **paid** image and Tripo requests once those are enabled.
