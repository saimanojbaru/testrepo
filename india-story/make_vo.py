"""Placeholder voiceover: synthesise each line with Piper, trim, join with short gaps, write vo.mp3 + spans.json.
Replace vo.mp3 with a real recording later and re-time with silencedetect (see SKILL.md section 5)."""
import json
import re
import os
import subprocess
import sys
import wave

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = sys.argv[1] if len(sys.argv) > 1 else "v.onnx"
GAP = 0.36
LINES = [
    "In sixteen hundred, Queen Elizabeth gave a charter to a company of London merchants.",
    "Its ships sailed round Africa to reach India, seven thousand kilometres away.",
    "In sixteen thirteen, the Mughal emperor let it open a trading post at Surat.",
    "It built forts on the coast and hired its own army.",
    "In seventeen fifty-seven, at Plassey, Robert Clive led about three thousand men against fifty thousand.",
    "Most of them never fought.",
    "Their commander, Mir Jafar, had been promised the throne.",
    "In seventeen sixty-five, the emperor gave the Company the right to tax Bengal and its neighbours.",
    "Then the wars: Tipu Sultan fell in seventeen ninety-nine, the Marathas in eighteen eighteen, and Punjab in eighteen forty-nine.",
    "In eighteen fifty-seven, the Company's own soldiers rebelled.",
    "Parliament shut the Company down, and in eighteen fifty-eight India passed to the Crown.",
]


def synth(text: str, path: str) -> tuple[np.ndarray, int]:
    subprocess.run([sys.executable, "-m", "piper", "-m", MODEL, "--length-scale", "0.86", "-f", path], input=text.encode(), check=True, capture_output=True)
    with wave.open(path) as w:
        sr = w.getframerate()
        a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
    loud = np.nonzero(np.abs(a) > 0.02)[0]
    return a[max(0, loud[0] - int(0.02 * sr)): loud[-1] + int(0.05 * sr)], sr


def sub_spans(a: np.ndarray, sr: int, t0: float, text: str) -> list[tuple[float, float, str]]:
    """Split a line at its punctuation pauses when the number of pauses matches the number of chunks."""
    chunks = [c.strip() for c in re.split(r"(?<=[,:])\s+", text) if c.strip()]
    hop = int(0.01 * sr)
    env = np.array([np.abs(a[i:i + hop]).max() for i in range(0, len(a) - hop, hop)])
    quiet = env < 0.015
    gaps, i = [], 0
    while i < len(quiet):
        if quiet[i]:
            j = i
            while j < len(quiet) and quiet[j]: j += 1
            if j - i >= 9 and i > 0 and j < len(quiet): gaps.append((i * 0.01, j * 0.01))
            i = j
        else: i += 1
    gaps = sorted(sorted(gaps, key=lambda g: g[0] - g[1])[:len(chunks) - 1])
    if len(gaps) != len(chunks) - 1:
        return [(round(t0, 3), round(t0 + len(a) / sr, 3), text)]
    edges = [0.0] + [x for g in gaps for x in g] + [len(a) / sr]
    return [(round(t0 + edges[2 * k], 3), round(t0 + edges[2 * k + 1], 3), c) for k, c in enumerate(chunks)]


def main() -> None:
    out, spans, t, sr = [], [], 0.05, 22050
    tmp = os.path.join(HERE, "_line.wav")
    for i, text in enumerate(LINES):
        a, sr = synth(text, tmp)
        if not out:
            out.append(np.zeros(int(0.05 * sr), np.float32))
        spans += sub_spans(a, sr, t, text)
        out += [a, np.zeros(int(GAP * sr), np.float32)]
        t += len(a) / sr + GAP
    os.remove(tmp)
    audio = np.concatenate(out)
    with wave.open(os.path.join(HERE, "vo.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", os.path.join(HERE, "vo.wav"), "-b:a", "192k", os.path.join(HERE, "vo.mp3")], check=True)
    json.dump(spans, open(os.path.join(HERE, "spans.json"), "w"), indent=1)
    for s in spans:
        print(s)
    print("total", round(t, 2))


if __name__ == "__main__":
    main()
