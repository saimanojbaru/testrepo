---
name: charbaby
description: Use when building a rigged, textured 3D character from reference photos (front, profile, three-quarter, back), exporting GLB/FBX/USD from them, or when charbaby fails to install or run.
---

# charbaby

Photos to rigged character, locally: `ingest → base → fit_face → skin → hair → eval`.
CLI `charbaby`, MCP server `charbaby-mcp`.

Source: https://github.com/directed-games/charbaby (checked at `cc93f62`). Code is MIT.

**Experimental.** Upstream says nothing has passed independent human visual review and a
fresh end-to-end build is still on the roadmap. Do not promise a likeness.

## Needs

Python 3.12+, Blender (developed on 5.3, with MPFB2 for the default base), NVIDIA GPU
(dev machine has 24 GB). `--cpu-only` exists and is slower. Developed on Windows.

## Install

```bash
git clone https://github.com/directed-games/charbaby.git && cd charbaby
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev,gpu]" pyyaml
charbaby doctor
```

`pyyaml` is added by hand because the CLI imports `yaml` but `pyproject.toml` does not list it.
Installing `.[dev]` alone is not enough: the CLI also imports `torch`.

## Build

```bash
charbaby init out/demo path/to/refs --name demo
charbaby build out/demo --from ingest --to eval --pipe deterministic
charbaby deliver out/demo
```

Views come from file names: `front.png`, `three_quarter_left.png`, `profile_left.png`,
`back.png`. Check `05_eval/compare_sheet.png` and `05_eval/metrics.json` first.

`python -m pytest tests/unit -m "not gpu"` on Linux CPU, no Blender, with `pyyaml` and
`trimesh` added: 895 passed, 21 failed, 66 skipped, about 12 minutes. Compare with that
before blaming your own change.

## Agent use

Follow `skills/charbaby-director/SKILL.md` in the clone: three checkpoints (face, skin and
eyes, hair), each approved by a person before the next.

## Before commercial use

Read `LICENSES.md`. Several optional models are marked TEST ONLY, some entries say
"confirm upstream", and some hair components are withheld from the public release.

Only use photos of people who agreed to be turned into a 3D character.
