---
name: mesh-2-hair
description: Use when converting sculpted or AI-generated mesh hair, beards or eyebrows (GLB from Tripo, Meshy, Rodin, ZBrush) into strand curves, or exporting a hair groom as Alembic for Unreal Engine, MetaHuman or Blender.
---

# Mesh2Hair

Browser app (Three.js WebGPU) that turns baked mesh hair into strands.
Exports `.abc` groom, `.obj` polylines, curves `.json`, `.glb`.

Source: https://github.com/vibegameengine/mesh-2-hair (checked at `c60789f`).

## Licence

This repository is MIT, but the app builds on the `packages/studio-engine` submodule,
which is **GPL-3.0-only**. Distributing a combined build means complying with GPL-3.0.

## Input requirement

The `.GLB` must have skin and clothing painted **chroma-key green**, hair keeping its own
texture. An ordinary textured character will not separate correctly. Examples in `example/`.

## Run

```bash
git clone --recurse-submodules https://github.com/vibegameengine/mesh-2-hair.git
cd mesh-2-hair && npm install && npm run dev     # http://localhost:3000
npm run lint && npm run build
bun test packages/plugin-mesh2hair/tests
```

## Headless

`convertMeshToHair(gltf.scene, config)` and `serializeStrandCloudToAlembicBytes(...)` from
`packages/plugin-mesh2hair/src`.

**Trap:** in plain Node or Bun, `GLTFLoader` logs `Couldn't load texture`, then conversion
still succeeds and writes an `.abc`. Without the texture there is no green key to read, so
the result is not a real hair separation. Run conversion in a browser (not tried here, e.g.
Playwright), and treat that warning as a failure.
