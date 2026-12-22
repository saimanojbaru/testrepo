---
name: handcraft
description: Use when a 3D character needs hand or finger animation such as grips, gestures, catching, rope handling, stylus or climbing motions, in Three.js, glTF, Blender or Unreal Engine.
---

# Handcraft

64 hand motions at 60 fps, left or right hand. Ready-made files, no build needed.

Source: https://github.com/kevintngo/handcraft (checked at `af2c578`). MIT, keep `NOTICE`.
Demo: https://kevintngo.github.io/handcraft/

## Pick a file

| Target | File |
| --- | --- |
| Three.js / glTF, finger and wrist layer | `library/hands.glb` |
| Rest rig without animation | `library/neutral.glb` |
| Blender 5.2, fingers only | `blender/Handcraft.blend` |
| Blender 5.2, with arms and props | `blender/Interactions.blend` |
| Unreal Engine 5.9 | `unreal/Plugins/Handcraft` |

## Names

Clips in `hands.glb` are `<Id>_<l|r>` for fingers and `<Id>_<l|r>_wrist` for the optional
wrist layer, for example `Rest_l` and `Rest_l_wrist`. Ids, groups, loop flags and event
frames are in `library/catalog.json`. Bones are `hand_l`, `index_01_l` … `thumb_03_l`.
Joint masks are in `library/bindings.json`. Catalog units are millimetres.

## Use on your own character

- Map finger chains by bone name. The demo can also fit clips to your rig in the browser.
- Keep the scale keys on the last finger bones; they fake fingertip compression.
- After changing hand proportions or prop size, check fingertip contact again. Upstream
  checks only cover the reference rig.
- Full interactions (arms and props): export from the demo with
  **Export clip → Reference hands → Full interaction**. Details in `library/interactions.md`.

## Rebuild

Node 22.12+: `npm ci && npm test && npm run build`.
