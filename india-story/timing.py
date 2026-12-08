"""Word timings from pause detection: each speech span gets its words, spread by syllable weight."""
import os
HERE = os.path.dirname(os.path.abspath(__file__))
import json, re

FPS = 30
# speech spans (seconds) with their words: written by make_vo.py from the placeholder voice.
# With a real recording, replace this with the silencedetect spans (SKILL.md section 5).
SPANS = [tuple(x) for x in json.load(open(os.path.join(HERE, "spans.json")))]
# span index where each beat (one script line) starts
BEATS = [0, 1, 2, 4, 5, 8, 10, 12, 13, 15]
SYL = {"sixteen": 2, "seventeen": 3, "eighteen": 2, "hundred": 2, "thirteen": 2, "fifty-seven": 3, "fifty-eight": 3,
       "sixty-five": 3, "ninety-nine": 3, "forty-nine": 3, "elizabeth": 4, "africa": 3, "india": 3, "kilometres": 4,
       "mughal": 2, "emperor": 3, "surat": 2, "plassey": 2, "thousand": 2, "jafar": 2, "promised": 2, "company": 3,
       "companys": 3, "neighbours": 2, "marathas": 3, "punjab": 2, "parliament": 3, "rebelled": 2, "merchants": 2,
       "charter": 2, "tipu": 2, "sultan": 2, "commander": 3, "trading": 2, "soldiers": 2}


def syl(w):
    w = re.sub(r"[^a-z0-9\-]", "", w.lower())
    if w in SYL: return SYL[w]
    return max(1, len(re.findall(r"[aeiouy]+", w)) - (1 if w.endswith("e") and len(w) > 3 else 0))


words = []
for i, (a, b, text) in enumerate(SPANS):
    ws = text.split(); wt = [syl(w) for w in ws]; tot = sum(wt); t = a
    for w, k in zip(ws, wt):
        words.append({"w": re.sub(r"[^a-z0-9]", "", w.lower()), "raw": w, "t": round(t, 3), "f": round(t * FPS), "span": i})
        t += (b - a) * k / tot

json.dump({"words": words, "beats": BEATS, "spans": SPANS, "duration": round(SPANS[-1][1] + 0.1, 2)}, open(os.path.join(HERE, "timing.json"), "w"), indent=1)
if __name__ == "__main__":
    for w in words: print(f'{w["f"]:4d} {w["raw"]}')
