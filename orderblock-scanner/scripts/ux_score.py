"""Score each captured phone screen for a newcomer: words, jargon, reading grade, numbers, small text, small targets.

Reads screens.json from scripts/ux_capture.cjs. Reading grade is Flesch-Kincaid on the screen's words with numbers
left out; syllables are counted by vowel groups, so treat it as a rough level, not a precise one.
"""
import json
import re
import sys
from collections import Counter

# Terms a newcomer to trading, or a basic trader, would need explained. Grouped so the report can say which kind.
JARGON = {
    "method": ["zone", "demand", "supply", "order block", "sweep", "breakout", "touch", "reaction candle", "long",
               "short", "vwap", "breadth", "structure", "grade", "tier", "cooldown", "digest", "2r", "1r", "3r",
               "r a trade", "1:", "timeframe", "15m", "5m", "1m", "setup", "bias", "fill", "tick"],
    "options": ["ce", "pe", "iv", "implied volatility", "open interest", "oi", "max pain", "straddle", "wall",
                "lot", "premium", "spread", "bps", "theta", "delta", "gamma", "pin", "pcr", "strike", "atm"],
    "statistics": ["±", "se", "|z|", "z ", "held-out", "design year", "clustered", "expectancy", "edge", "estimate",
                   "forward test", "protocol", "out-of-sample", "control", "random entries", "drawdown",
                   "correlation", "significan", "measured"],
    "data": ["gaps", "corporate-action", "feed", "sim", "practice"],
}
NUM = re.compile(r"[-+−]?\d[\d,]*(?:\.\d+)?%?R?")
WORD = re.compile(r"[A-Za-z][A-Za-z'’-]*")


def syllables(word: str) -> int:
    w = word.lower().strip("'’-")
    groups = re.findall(r"[aeiouy]+", w)
    n = len(groups) - (1 if w.endswith("e") and len(groups) > 1 and not w.endswith("le") else 0)
    return max(1, n)


def reading(text: str) -> tuple[int, int, float]:
    sentences = max(1, len(re.findall(r"[.!?:;](?:\s|$)", text)) + text.count("\n") // 2)
    words = WORD.findall(NUM.sub(" ", text))
    if not words:
        return 0, sentences, 0.0
    syl = sum(syllables(w) for w in words)
    grade = 0.39 * len(words) / sentences + 11.8 * syl / len(words) - 15.59
    return len(words), sentences, round(grade, 1)


def jargon_in(text: str) -> dict[str, list[str]]:
    low = " " + re.sub(r"\s+", " ", text.lower()) + " "
    found: dict[str, list[str]] = {}
    for group, terms in JARGON.items():
        hits = []
        for t in terms:
            whole_word = t[0].isalnum() and t[-1].isalnum()
            pat = r"(?<![a-z])" + re.escape(t) + r"(?![a-z])" if whole_word else re.escape(t)
            if re.search(pat, low):
                hits.append(t.strip())
        if hits:
            found[group] = hits
    return found


def main(path: str) -> None:
    data = json.load(open(path))
    print(f"viewport {data['viewport']}, page errors: {data['errors'] or 'none'}\n")
    rows = []
    for s in data["screens"]:
        text = s["text"]
        words, sentences, grade = reading(text)
        nums = len(NUM.findall(text))
        jar = jargon_in(text)
        vis = s["visible"]
        small = [v for v in vis if v["fs"] < 12]
        tiny = [v for v in vis if v["fs"] < 11]
        targets = s["targets"]
        under48 = [t for t in targets if t["w"] < 48 or t["h"] < 48]
        under24 = [t for t in targets if t["w"] < 24 or t["h"] < 24]
        rows.append((s["name"], words, nums, sum(len(v) for v in jar.values()), grade, len(vis), len(small), len(tiny),
                     min((v["fs"] for v in vis), default=0), len(targets), len(under48), len(under24), jar, under48))
    print(f"{'screen':24} {'words':>6} {'nums':>5} {'jargon':>6} {'grade':>5} {'texts':>5} {'<12px':>5} {'<11px':>5} "
          f"{'minpx':>5} {'taps':>4} {'<48dp':>5} {'<24dp':>5}")
    for r in rows:
        print(f"{r[0]:24} {r[1]:6} {r[2]:5} {r[3]:6} {r[4]:5} {r[5]:5} {r[6]:5} {r[7]:5} {r[8]:5} {r[9]:4} "
              f"{r[10]:5} {r[11]:5}")
    print("\nJargon met per screen (term groups):")
    for r in rows:
        print(f"  {r[0]}: " + "; ".join(f"{g}: {', '.join(v)}" for g, v in r[12].items()))
    print("\nTap targets under 48 dp, by screen (label w x h):")
    for r in rows:
        c = Counter(f"{t['label'] or t['tag']} {t['w']}x{t['h']}" for t in r[13])
        if c:
            print(f"  {r[0]}: " + "; ".join(f"{k}" + (f" (x{n})" if n > 1 else "") for k, n in c.most_common(8)))
    every = set()
    for r in rows:
        for v in r[12].values():
            every.update(v)
    print(f"\nDistinct jargon terms across the screens: {len(every)}")


if __name__ == "__main__":
    main(sys.argv[1])
