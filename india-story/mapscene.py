"""How the British came to rule India - map animation. One engraved map from Britain to India, a keyframed camera, collage pieces pinned to places."""
import os
HERE = os.path.dirname(os.path.abspath(__file__))
import math
import numpy as np, cv2
from lib import *
import figures as fg
import atlas
import scene as base     # timing, cue(), pieces, cards, sfx helpers

cue, STARTS, DUR = base.cue, base.STARTS, base.DUR
SFX = []


def sfx(name, at, vol=1.0): SFX.append((name, int(at), vol))


A = atlas
MIPS = YA = YS = None
PAPER = SPECKS = None
P = base.P

# places
LON = (-0.13, 51.51); SUR = (72.83, 21.17); MAD = (80.27, 13.08); BOM = (72.88, 19.08); CAL = (88.36, 22.57)
PLA = (88.25, 23.80); ALL = (81.85, 25.44); SER = (76.69, 12.42); POO = (73.86, 18.52); LAH = (74.36, 31.55); MEE = (77.71, 28.98)


# ------------------------------------------------------------------ camera
def C(lon, lat, z):
    x, y = A.M(lon, lat); return (x, y, z)


HOME = C(-7, 50, 0.6); HOME2 = C(-7.5, 49.8, 0.66)
SOUTH = C(43, 4, 0.27); NORTH = C(41, 33.5, 0.29); NORTH2 = C(41, 33.5, 0.3)
SURAT = C(70.2, 20.6, 0.95); SURAT2 = C(70.2, 20.6, 1.02)
INDIA = C(80.5, 19.5, 0.58); PLASSEY = C(86.6, 23.3, 1.35); PLASSEY2 = C(86.8, 23.4, 1.45)
ALLA = C(85, 24.4, 1.0); WARS = C(79.5, 22.2, 0.6); WARS2 = C(79.5, 22.2, 0.63); MEERUT = C(78.6, 28.4, 1.1)

KEYS = [(0, HOME), (STARTS[1] + 2, HOME2), (STARTS[1] + 30, SOUTH), (cue(1, "india", -6), SOUTH), (cue(1, "seven", -2), NORTH),
        (STARTS[2], NORTH2), (STARTS[2] + 26, SURAT), (STARTS[3], SURAT2), (STARTS[3] + 20, INDIA),
        (STARTS[4], INDIA), (STARTS[4] + 26, PLASSEY), (STARTS[5], PLASSEY), (STARTS[6], PLASSEY2), (STARTS[6] + 20, ALLA),
        (STARTS[7], ALLA), (STARTS[7] + 20, WARS), (STARTS[8], WARS2), (STARTS[8] + 20, MEERUT),
        (STARTS[9], MEERUT), (STARTS[9] + 30, NORTH), (DUR, NORTH2)]


def cam(f):
    for (f0, a), (f1, b) in zip(KEYS, KEYS[1:]):
        if f0 <= f <= f1:
            t = ease((f - f0) / max(1, f1 - f0))
            z = math.exp(math.log(a[2]) + (math.log(b[2]) - math.log(a[2])) * t)
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, z)
    return KEYS[-1][1]


def S(lon, lat, c, dx=0, dy=0):
    x, y = A.M(lon, lat)
    return ((x - c[0]) * c[2] + W / 2 + dx, (y - c[1]) * c[2] + H / 2 + dy)


def draw_map(cv, c, f):
    cx, cy, z = c
    L = int(min(3, max(0, math.floor(math.log2(1 / z) + 0.15))))
    sL = 0.5 ** L; Az = z / sL
    Mx = np.float32([[Az, 0, W / 2 - cx * z], [0, Az, H / 2 - cy * z]])
    g = cv2.warpAffine(MIPS[L], Mx, (W, H), flags=cv2.INTER_LINEAR, borderValue=255).astype(np.float32) / 255
    cv[:] = BOARD[None, None] * g[..., None] + INK[None, None] * (1 - g[..., None])
    # the subcontinent paints yellow, south -> north, on the word "India"
    t0 = cue(1, "india", -4)
    if f >= t0:
        My = np.float32([[z * 2, 0, W / 2 - cx * z], [0, z * 2, H / 2 - cy * z]])
        a = cv2.warpAffine(YA, My, (W, H), flags=cv2.INTER_LINEAR, borderValue=0)
        if a.max() > 0:
            sh = cv2.warpAffine(YS, My, (W, H), flags=cv2.INTER_LINEAR, borderValue=1)
            p = min(1, (f - t0) / 16)
            if p < 1:
                y_lo = A.M(78, 7.0)[1]; y_hi = A.M(78, 37.5)[1]; thr = y_lo + (y_hi - y_lo) * p
                ys = (np.arange(H, dtype=np.float32) - H / 2) / z + cy
                a = a * np.clip((ys[:, None] - thr) / 40 + 0.5, 0, 1)
            a = (a * 0.9)[..., None]
            col = YEL[None, None] / 255 * sh[..., None]
            cv[:] = cv * (1 - a) + cv * col * a


# ------------------------------------------------------------------ elements
def E(kind, at, **k):
    k.update(kind=kind, at=int(at)); return k


def anchor(el, c):
    if "ll" in el: return S(*el["ll"], c, el.get("dx", 0), el.get("dy", 0))
    return el["x"], el["y"]


def bez_point(pts, t):
    sp = spline(pts, 30); L = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(sp, axis=0).T))])
    s = t * L[-1]; i = int(np.clip(np.searchsorted(L, s), 1, len(sp) - 1))
    k = (s - L[i - 1]) / max(1e-6, L[i] - L[i - 1]); p = sp[i - 1] + (sp[i] - sp[i - 1]) * k
    d = sp[i] - sp[i - 1]; return p, math.degrees(math.atan2(-d[1], d[0]))


def draw_el(el, cv, f, c):
    at = el["at"]
    if f < at or f >= el.get("until", 10 ** 9): return
    t = f - at; key = el["id"]
    bx, by, br = boil(key, f, el.get("boil", 1.3))
    k = el["kind"]
    if k in ("piece", "sheet", "fig", "clip"):
        x, y = anchor(el, c)
        if x < -500 or x > W + 500 or y < -500 or y > H + 500: return
        if k == "piece": img = P[el["name"]]["img"]
        elif k == "sheet": img = base.plain_sheet(el["w"], el["h"], el.get("seed", 3), el.get("color", "beige"))
        elif k == "clip": img = base.clipping(el["head"], el["dek"], el["body"], el.get("w", 400), el.get("seed", 4))
        else: img = base.fig_tag(el["text"], el.get("size", 24))
        sc = (slap(t) if el.get("slap", True) else 1.0) * el.get("scale", 1.0)
        place(cv, img, x + bx, y + by, el.get("ang", 0) + br, sc)
    elif k == "mover":
        pts = [S(lo, la, c) for lo, la in el["path"]]
        p = ease((f - at) / (el["end"] - at)); pos, ang = bez_point(pts, min(1, p))
        img = P[el["name"]]["img"]
        place(cv, img, pos[0] + bx, pos[1] + by, el.get("ang", 0) + math.sin(t / 3) * 4, slap(t))
    elif k == "title":
        x, y = anchor(el, c); n = int(t * el.get("cps", 1.0)) + 1
        draw_text(cv, el["text"], x, y, el.get("font", "serif"), el["size"], n=n, spacing=el.get("sp", 0), anchor=el.get("anchor", "lt"))
    elif k == "note":
        x, y = anchor(el, c); lines = el["text"].split("\n"); n = int(t * 1.3) + 1
        for i, l in enumerate(lines):
            draw_text(cv, l, x + bx * .5, y + i * el["size"] * 1.05 + by * .5, "marker", el["size"], n=n, ang=el.get("ang", 0))
            n -= len(l)
            if n <= 0: break
    elif k == "ink":
        dur = el.get("dur", 12); frac = min(1.0, (t + 1) / dur)
        if "path" in el:
            pts = [S(lo, la, c) for lo, la in el["path"]]
            st = [spline(pts, 30)]
            if el.get("arrow"): st = arrow_strokes(st[0], el.get("head", 26))
        elif "circle" in el:
            x, y = S(*el["circle"], c, el.get("dx", 0), el.get("dy", 0)); rx, ry = el["r"]
            st = [ellipse_pts(x, y, rx, ry, seed=el.get("seed", 1))]
        elif "cross" in el:
            x, y = S(*el["cross"], c, el.get("dx", 0), el.get("dy", 0)); r = el.get("r", 22)
            st = [np.array([(x - r, y - r), (x + r, y + r)]), np.array([(x + r, y - r), (x - r, y + r)])]
        elif "splash" in el:
            x, y = anchor(el, c); st = []
            for a_ in (-150, -110, -70, -30):
                a = math.radians(a_); st.append(np.array([(x + math.cos(a) * 28, y + math.sin(a) * 22), (x + math.cos(a) * 52, y + math.sin(a) * 40)]))
        else:
            st = [spline(el["pts"], 20)]
        ink(cv, st, frac, f, weight=el.get("w", 5), key=key, color=el.get("color", INK), kind=el.get("style", "marker"), dashed=el.get("dashed", False))
    elif k == "ransom":
        x, y = anchor(el, c)
        ransom(cv, el["text"], x, y, el["size"], f, at, seed=el.get("seed", 3), every=el.get("every", 3))


def card(b, lines, until, h=None, note=None, fig=None):
    """Title card, top-left: a beige sheet with typed serif lines."""
    s = STARTS[b]
    h = h or (90 + len(lines) * 78 + (100 if note else 0))
    els = [E("sheet", s, x=330, y=40 + h / 2, w=560, h=h, seed=80 + b, ang=-1.2, until=until),
           E("fig", s + 2, x=110, y=72, text=fig or f"FIG. {b + 1:02d}", until=until)]
    for i, (text, at) in enumerate(lines):
        els.append(E("title", at, x=78, y=100 + i * 78, text=text, size=68, until=until))
    if note:
        els.append(E("note", note[1], x=90, y=100 + len(lines) * 78 + 4, text=note[0], size=74, ang=-3, until=until))
    return els


def build():
    global MIPS, YA, YS
    base.build_pieces()
    for name, pic, sc, kw in [("ship_m", fg.ship(), 0.4, {}), ("ship_xs", fg.ship(), 0.22, {}), ("fort_s", fg.fort(), 0.3, {}),
                              ("cannon_m", fg.cannon(), 0.5, {}), ("crown_m", fg.crown(), 0.5, {}), ("bag_m", fg.money_bag(), 0.55, {}),
                              ("permit_m", fg.declaration(), 0.3, dict(ht=False, tint=CREAM)), ("permit_xs", fg.declaration(), 0.17, dict(ht=False, tint=CREAM)),
                              ("coin_m", fg.coin(mark=""), 0.5, {}), ("crown_xs", fg.crown(), 0.3, {})]:
        P[name] = base.piece_from(pic, sc, **kw)
    MIPS, YA, YS = atlas.build()
    els = []
    # ---- beat 1: 1600, a charter for London merchants
    e1 = STARTS[1]
    els += card(0, [("1600:", 4), ("a charter.", cue(0, "charter", -4))], e1)
    els += [
        E("ransom", cue(0, "sixteen", -4), ll=LON, dx=330, dy=140, text="1600", size=130, seed=5, every=4, until=e1 + 6),
        E("ink", cue(0, "charter", 12), pts=[(72, 250), (400, 245), (430, 252)], w=30, color=YEL, style="highlight", dur=8, until=e1),
        E("ink", cue(0, "london", -2), circle=LON, r=(46, 36), seed=3, w=5, dur=10, until=e1 + 10),
        E("fig", cue(0, "london", 4), ll=LON, dx=0, dy=-70, text="LONDON", size=24, until=e1 + 10),
        E("piece", cue(0, "charter", -2), name="permit_m", ll=LON, dx=-330, dy=200, ang=-5, until=e1),
        E("note", cue(0, "merchants", -4), ll=LON, dx=140, dy=260, text="just shopkeepers.", size=58, ang=-4, until=e1),
    ]
    # ---- beat 2: round Africa to India, 7,000 km away
    e2 = STARTS[2]; s2 = STARTS[1]
    route = [LON, (-12, 45), (-22, 26), (-23, 8), (-12, -12), (4, -29), (18, -38.5), (34, -36), (52, -29), (59, -12), (63, 5), (69, 15), SUR]
    els += card(1, [("Next: India.", cue(1, "india", -4))], e2 + 4)
    els += [
        E("ink", s2 + 8, path=route, dashed=True, w=4, dur=cue(1, "india", 2) - s2 - 8, until=STARTS[2] + 10),
        E("mover", s2 + 8, end=cue(1, "india", 2), name="ship_xs", path=route, until=cue(1, "india", 4)),
        E("fig", cue(1, "africa", -2), ll=(18, -38.5), dx=0, dy=60, text="ROUND THE CAPE", size=24, until=cue(1, "seven", -6)),
        E("ink", cue(1, "seven", -2), path=[LON, (25, 43), (52, 33), SUR], dashed=True, w=5, dur=14, arrow=True, until=e2 + 10),
        E("fig", cue(1, "thousand", -2), ll=(36, 39), dx=40, dy=-60, text="7,000 KM AS THE CROW FLIES", size=26, until=e2 + 6),
        E("piece", cue(1, "india", 4), name="ship_m", ll=SUR, dx=-250, dy=60, ang=-3, until=e2),
        E("note", cue(1, "away", 2), ll=(36, 39), dx=120, dy=40, text="months at sea.", size=56, ang=3, until=e2),
    ]
    # ---- beat 3: 1613, a trading post at Surat
    e3 = STARTS[3]; s3 = STARTS[2]
    els += card(2, [("Surat,", s3 + 6), ("1613.", cue(2, "sixteen", -4))], e3)
    els += [
        E("ink", cue(2, "surat", -10), circle=SUR, r=(46, 36), seed=7, w=5, dur=10, until=e3),
        E("fig", cue(2, "surat", -4), ll=SUR, dx=40, dy=72, text="SURAT", size=26, until=e3),
        E("piece", s3 + 4, name="ship_m", ll=SUR, dx=-300, dy=170, ang=-3, until=e3),
        E("piece", cue(2, "mughal", -4), name="permit_m", ll=SUR, dx=420, dy=-140, ang=4, until=e3),
        E("fig", cue(2, "emperor", 0), ll=SUR, dx=420, dy=30, text="THE MUGHAL EMPEROR'S PERMIT", size=24, until=e3),
        E("note", cue(2, "trading", 0), ll=SUR, dx=280, dy=150, text="just trading.", size=66, ang=-5, until=e3),
    ]
    # ---- beat 4: forts on the coast and its own army
    e4 = STARTS[4]; s4 = STARTS[3]
    els += card(3, [("Forts.", cue(3, "forts", -4)), ("An army.", cue(3, "army", -8))], e4)
    for i, (ll, name, dx, dy) in enumerate([(BOM, "BOMBAY", -170, 0), (MAD, "MADRAS", 170, 10), (CAL, "CALCUTTA", 160, 70)]):
        at = cue(3, "forts", -2) + i * 6 if i < 2 else cue(3, "coast", -2)
        els += [E("piece", at, name="fort_s", ll=ll, dx=dx, dy=dy - 40, ang=(-3, 2, -2)[i], until=e4),
                E("fig", at + 4, ll=ll, dx=dx, dy=dy + 40, text=name, size=22, until=e4)]
    els += [
        E("piece", cue(3, "army", -4), name="cannon_m", x=1540, y=840, ang=-4, until=e4 + 2),
        E("note", cue(3, "army", 4), x=1430, y=690, text="its OWN army?", size=64, ang=-4, until=e4),
    ]
    # ---- beat 5: Plassey 1757, about 3,000 against 50,000
    e5 = STARTS[5]; s5 = STARTS[4]
    els += card(4, [("Plassey,", cue(4, "plassey", -4)), ("1757.", cue(4, "seventeen", -2))], STARTS[6])
    els += [
        E("ink", cue(4, "plassey", 0), cross=PLA, r=22, w=7, dur=6, until=STARTS[6]),
        E("fig", cue(4, "plassey", 4), ll=PLA, dx=-60, dy=-70, text="PLASSEY, 23 JUNE 1757", size=24, until=STARTS[6]),
        E("piece", cue(4, "clive", -2), name="cannon_m", ll=PLA, dx=-330, dy=200, ang=4, until=STARTS[5]),
        E("fig", cue(4, "clive", 4), ll=PLA, dx=-330, dy=310, text="ROBERT CLIVE", size=24, until=STARTS[5]),
        E("ransom", cue(4, "three", -2), x=1480, y=380, text="~3,000", size=104, seed=4, every=3, until=STARTS[6]),
        E("fig", cue(4, "men", 0), x=1480, y=470, text="COMPANY TROOPS", size=24, until=STARTS[6]),
        E("note", cue(4, "against", -2), x=1440, y=545, text="vs.", size=70, ang=-6, until=STARTS[6]),
        E("ransom", cue(4, "fifty", -2, nth=1), x=1480, y=690, text="~50,000", size=104, seed=9, every=3, until=STARTS[6]),
        E("fig", cue(4, "thousand", 6, nth=1), x=1480, y=780, text="THE NAWAB OF BENGAL'S ARMY", size=24, until=STARTS[6]),
    ]
    # ---- beat 6: most never fought; Mir Jafar had been promised the throne
    e6 = STARTS[6]; s6 = STARTS[5]
    els += card(5, [("Most of them", s6 + 4), ("never fought.", cue(5, "never", -4))], e6, note=("a deal.", cue(5, "promised", 4)))
    els += [
        E("ink", cue(5, "fought", 0), pts=[(1250, 650), (1480, 700), (1710, 740)], w=8, dur=8, until=e6),
        E("piece", cue(5, "jafar", -4), name="crown_m", ll=PLA, dx=-340, dy=180, ang=-8, until=e6),
        E("fig", cue(5, "jafar", 2), ll=PLA, dx=-340, dy=280, text="MIR JAFAR", size=26, until=e6),
        E("note", cue(5, "throne", 4), ll=PLA, dx=-560, dy=330, text="new nawab.", size=60, ang=-4, until=e6),
    ]
    # ---- beat 7: 1765, the right to tax Bengal and its neighbours
    e7 = STARTS[7]; s7 = STARTS[6]
    tpath = [ALL, (84.5, 26.2), (87.2, 24.6), CAL]
    els += card(6, [("Allahabad,", cue(6, "seventeen", -4)), ("1765.", cue(6, "sixty", -4))], e7)
    els += [
        E("ink", s7 + 16, circle=ALL, r=(46, 36), seed=13, w=5, dur=10, until=e7),
        E("fig", s7 + 22, ll=ALL, dx=-20, dy=70, text="ALLAHABAD", size=24, until=e7),
        E("piece", cue(6, "emperor", -4), name="permit_m", ll=ALL, dx=-60, dy=-170, ang=-4, until=cue(6, "gave", 0)),
        E("mover", cue(6, "gave", 0), end=cue(6, "company", 6), name="permit_xs", path=tpath, until=e7),
        E("ink", cue(6, "gave", 2), path=tpath, dashed=True, w=4, dur=cue(6, "company", 6) - cue(6, "gave", 2), arrow=True, until=e7),
        E("ink", cue(6, "bengal", -4), circle=(88.6, 23.6), r=(190, 140), seed=21, w=6, dur=12, until=e7),
        E("fig", cue(6, "tax", -4), ll=CAL, dx=330, dy=-250, text="THE RIGHT TO TAX", size=30, until=e7),
        E("note", cue(6, "neighbours", 0), ll=CAL, dx=170, dy=200, text="+ Bihar & Orissa", size=56, ang=-4, until=e7),
    ]
    for i, (dx, dy, a) in enumerate([(330, -150, -8), (430, -90, 12), (320, -50, 4)]):
        els.append(E("piece", cue(6, "tax", 0) + i * 4, name="coin_m", ll=CAL, dx=dx, dy=dy, ang=a, until=e7))
    # ---- beat 8: then the wars
    e8 = STARTS[8]; s8 = STARTS[7]
    els += card(7, [("Then:", s8 + 6), ("the wars.", cue(7, "wars", -4))], e8)
    els += [E("piece", cue(7, "wars", -2), name="cannon_m", x=1560, y=820, ang=-4, until=e8)]
    for (name, ll, at, dx, dy) in [("SERINGAPATAM 1799", SER, cue(7, "tipu", -2), 190, 0), ("POONA 1818", POO, cue(7, "marathas", -2), -150, 0),
                                   ("LAHORE 1849", LAH, cue(7, "punjab", -2), 140, 0)]:
        els += [E("ink", at, cross=ll, r=20, w=7, dur=6, until=e8),
                E("fig", at + 4, ll=ll, dx=dx, dy=dy, text=name, size=26, until=e8)]
    # ---- beat 9: 1857, the Company's own soldiers rebel
    e9 = STARTS[9]; s9 = STARTS[8]
    els += card(8, [("1857:", cue(8, "eighteen", -4)), ("revolt.", cue(8, "rebelled", -4))], e9)
    els += [
        E("ink", cue(8, "eighteen", 0), circle=MEE, r=(46, 36), seed=17, w=5, dur=10, until=e9),
        E("fig", cue(8, "eighteen", 6), ll=MEE, dx=0, dy=72, text="MEERUT, MAY 1857", size=26, until=e9),
        E("ransom", cue(8, "fifty", -2), x=1430, y=360, text="1857", size=130, seed=12, every=3, until=e9),
        E("ink", cue(8, "rebelled", 0), splash=True, ll=MEE, dy=-10, w=6, dur=6, until=e9),
        E("note", cue(8, "soldiers", 0), x=1150, y=560, text="their OWN soldiers.", size=62, ang=-4, until=e9),
    ]
    # ---- beat 10: Parliament shuts the Company; India passes to the Crown
    s10 = STARTS[9]
    cpath = [LON, (24, 47), (52, 35), (77, 23)]
    els += card(9, [("1858.", cue(9, "eighteen", -4))], DUR + 1)
    els += [
        E("fig", max(cue(9, "parliament", 4), STARTS[9] + 30), ll=LON, dx=0, dy=-60, text="PARLIAMENT", size=24),
        E("piece", cue(9, "company", -4), name="bag_m", ll=LON, dx=230, dy=150, ang=6),
        E("fig", cue(9, "company", 2), ll=LON, dx=230, dy=255, text="THE COMPANY", size=24),
        E("mover", cue(9, "passed", -6), end=cue(9, "crown", 6), name="crown_xs", path=cpath, until=cue(9, "crown", 6)),
        E("ink", cue(9, "passed", -4), path=cpath, dashed=True, w=5, dur=cue(9, "crown", 4) - cue(9, "passed", -4), arrow=True),
        E("piece", cue(9, "crown", 6), name="crown_m", ll=(77, 23), dx=0, dy=-20, ang=-4),
        E("sheet", cue(9, "india", -8), x=1100, y=930, w=900, h=230, seed=90, ang=0.8),
        E("title", cue(9, "india", -4), x=750, y=840, text="INDIA PASSED TO THE", size=56, font="serifb", cps=1.4),
        E("ransom", cue(9, "crown", -2), x=1100, y=960, text="CROWN.", size=88, seed=6, every=3),
        E("ink", cue(9, "crown", 14), pts=[(860, 1012), (1100, 1006), (1340, 1014)], w=24, color=YEL, style="highlight", dur=10),
    ]
    els.append(E("ink", cue(9, "down", -4), cross=LON, dx=230, dy=150, r=70, w=8, dur=8))
    els = [e for e in els if e.get("until", 1) > 0 and not (e["kind"] == "ink" and "path" not in e and "circle" not in e and "cross" not in e and "splash" not in e and not e.get("pts"))]
    for i, e in enumerate(els): e["id"] = ("m", i)
    for e in els:
        k, at = e["kind"], e["at"]
        if e.get("silent"): continue
        if k in ("piece", "clip") and e.get("slap", True): sfx("slap", at, 0.45)
        elif k in ("sheet", "fig"): sfx("slap", at, 0.35)
        elif k == "title": sfx("type", at, 0.45)
        elif k == "note": sfx("marker", at, 0.55)
        elif k == "ink": sfx("scribble" if e.get("style") == "highlight" else "marker", at, 0.35 if e.get("style") == "highlight" else 0.45)
        elif k == "mover": sfx("slide", at, 0.5)
        elif k == "ransom":
            for i, ch in enumerate(e["text"]):
                if ch not in " .,": sfx("slap", at + i * e.get("every", 3), 0.38)
    for (f0, a), (f1, b) in zip(KEYS, KEYS[1:]):
        if a != b and f1 - f0 < 40: sfx("slide", f0, 0.35)
    sfx("scribble", cue(1, "india", -4), 0.4)
    return els


ELS = []


def frame(f):
    global PAPER, SPECKS, ELS
    if PAPER is None:
        PAPER = make_paper(); SPECKS = [make_specks(s) for s in (1, 2, 3)]
    sf = (f // 2) * 2
    c = cam(sf)
    cv = np.empty((H, W, 3), np.float32)
    draw_map(cv, c, sf)
    for el in ELS: draw_el(el, cv, sf, c)
    cv *= PAPER[..., None]
    cv *= SPECKS[(f // 8) % 3][..., None] * 0.35 + 0.65
    return np.clip(cv, 0, 255).astype(np.uint8)


def setup():
    global ELS
    ELS = build()
