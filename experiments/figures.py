"""Rebuild the four study plates from the public CSVs with Pillow 10+.
Run from a checkout using python -I -B experiments/figures.py.
"""
import csv
import math
from pathlib import Path
from functools import lru_cache
from PIL import Image, ImageDraw, ImageFont

root = Path(__file__).resolve().parents[1]
(root / "figures").mkdir(exist_ok=True)
S = 2
ink, slate, rule, paper = "#122E42", "#425F74", "#C7D6DD", "#FCFCF9"
blue, teal, rust, pale = "#2454B3", "#006D60", "#AA3B17", "#E8EFF3"
white, mint, coral = "#FFFFFF", "#76E2CF", "#FF9E72"


def rows(name):
    with (root / "data" / (name + ".csv")).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


@lru_cache(None)
def font(n, style):
    win, fallback = {
        "r": ("segoeui.ttf", "DejaVuSans.ttf"),
        "b": ("segoeuib.ttf", "DejaVuSans-Bold.ttf"),
        "m": ("consolab.ttf", "DejaVuSansMono-Bold.ttf"),
    }[style]
    path = Path("C:/Windows/Fonts") / win
    return ImageFont.truetype(str(path) if path.exists() else fallback, n*S)


def txt(x, y, label, n=22, c=ink, face="r", anchor="lm", width=1120):
    label = str(label)
    while d.textlength(label, font=font(n, face)) > width*S:
        n -= 1
    d.text((x*S, y*S), label, font=font(n, face), fill=c, anchor=anchor)


def line(x, y, X, Y, c=rule, w=2):
    d.line((x*S, y*S, X*S, Y*S), fill=c, width=int(w*S))


def box(x, y, X, Y, c):
    d.rectangle((x*S, y*S, X*S, Y*S), c)


def poly(pts, c):
    d.polygon([(x*S, y*S) for x, y in pts], c)


def dot(x, y, r, c):
    d.ellipse(((x-r)*S, (y-r)*S, (x+r)*S, (y+r)*S), c)


def arrow(path, c, w=3):
    for (x, y), (X, Y) in zip(path, path[1:]):
        line(x, y, X, Y, c, w)
    a = math.atan2(Y-y, X-x)
    poly([(X, Y)] + [(X-14*math.cos(a+p), Y-14*math.sin(a+p)) for p in (-.47, .47)], c)


def canvas(h, color):
    global im, d
    im = Image.new("RGB", (1200*S, h*S), color)
    d = ImageDraw.Draw(im)


def plate(k, subject, headline, sub):
    canvas(710, paper)
    box(0, 0, 15, 710, ink)
    txt(50, 37, f"FARRZ–PLE   /   {subject}", 20, teal, "m")
    txt(1153, 37, f"FIG. 0{k}    /    03", 20, slate, "m", "rm")
    txt(48, 92, headline, 43, ink, "b")
    txt(50, 147, sub, 23, slate)
    line(50, 185, 1150, 185, ink, 2)


def foot(s):
    line(50, 641, 1150, 641)
    txt(50, 672, s, 20, slate, width=1100)


def save(name):
    im.save(root / "figures" / (name + ".png"), optimize=True)


# A technical illustration of three equipment rows, not benchmark geometry.
canvas(675, "#0D263B")
def iso(a, b, h=0):
    return 911+(a-b)*35, 468-(a+b)*17-h


for i in range(-8, 22):
    for j in range(-8, 22):
        x, y = iso(i, j)
        if 590 < x < 1250 and -50 < y < 725:
            for dx in [-35, 35]:
                line(x, y, x+dx, y-17, "#1B394E", 1)
box(0, 0, 609, 675, "#0D263B")


def rack(i, j):
    x, y = iso(i, j)
    w, z, h = 30, 14.57, 102
    poly([(x, y), (x+w, y-z), (x+w, y-z-h), (x, y-h)], "#315578")
    poly([(x, y), (x-w, y-z), (x-w, y-z-h), (x, y-h)], "#1B4058")
    poly([(x, y-h), (x+w, y-z-h), (x, y-2*z-h), (x-w, y-z-h)], "#6E97AA")
    line(x, y, x, y-h, "#82A9BF", 1)
    for t in range(9, 98, 9):
        line(x+4, y-t-2, x+26, y-t-12.7, "#91B7C7", 2)
    for t in range(11, 85, 6):
        line(x-24, y-t-12, x-18, y-t-9, "#4C758E", 1)
    dot(x+7, y-96, 2, mint)


for j in [5, 2, -1]:
    for i in range(5, -1, -1):
        rack(i, j)
    for i in [0, 2, 4]:
        line(*iso(i+.4, j+.4, 117), *iso(i+.4, j+.4, 149), mint, 2)
    line(*iso(-1.2, j+.4, 149), *iso(6, j+.4, 149), mint, 6)
    dot(*iso(6, j+.4, 149), 5, mint)
line(*iso(-1.2, 6.6, 149), *iso(-1.2, -.6, 149), mint, 6)
for j in [5, 2, -1]:
    dot(*iso(-1.2, j+.4, 149), 7, mint)
    dot(*iso(-1.2, j+.4, 149), 3, ink)
p = iso(-1.2, -.6, 149)
line(*p, p[0], 512, coral, 4)
line(p[0], 512, 956, 547, coral, 4)
dot(956, 547, 7, coral)
txt(977, 546, "SERVICE ENTRY", 18, coral, "m")
line(52, 65, 111, 65, coral, 6)
txt(127, 65, "FARRZ–PLE    /    FIELD STUDY", 21, mint, "m")
for i, word in enumerate(["Building Reliable", "Engineering", "Agents"]):
    txt(48, 188+90*i, word, 70 if i == 0 else 83, white if i < 2 else mint, "b", width=554)
txt(54, 490, "From FreeHand to farrz-ple", 32, white, "b")
txt(54, 539, "Lessons from 29 physical engineering tasks", 24, "#C7DFED", width=545)
txt(54, 614, "GPT-6.3 ASTRA    /    GPT-6.2 SOL    /    SIWC", 19, mint, "m")
save("cover")

plate(1, "SYSTEM DESIGN", "How farrz-ple checks a design before handoff",
      "The author builds the design. A new conversation can question it before the Kit grades the files.")
for x, name, c, details in [
    (50, "01   Read", ink, ["Brief and drawings", "Required files", "Connected apps"]),
    (342, "02   Build", blue, ["Write calculations", "Save the candidate", "Read back edits"]),
    (634, "03   Audit", teal, ["Reopen the files", "Check geometry", "Match versions"]),
    (926, "04   Finish", ink, ["Check again", "Hand off to Kit", "Report open issues"]),
]:
    box(x, 218, x+224, 378, pale if c == ink else ("#E5EDFD" if c == blue else "#DCF2EB"))
    box(x, 218, x+224, 224, c)
    txt(x+14, 251, name, 25, c, "b")
    for j, item in enumerate(details):
        txt(x+14, 292+j*31, item, 21, ink, width=198)
    if x < 920:
        arrow([(x+231, 299), (x+285, 299)], ink)
arrow([(745, 380), (745, 423), (452, 423), (452, 382)], rust)
txt(599, 405, "Repair a failed check", 20, rust, "b", "mm")
box(635, 468, 955, 571, ink)
txt(652, 499, "Conditional review", 24, white, "b")
txt(652, 538, "3 or 12 investigation turns", 20, mint, width=288)
arrow([(803, 379), (803, 466)], teal)
arrow([(956, 521), (1041, 521), (1041, 380)], teal)
txt(1055, 458, "Recheck", 20, teal, "b", width=97)
arrow([(634, 520), (393, 520), (393, 380)], blue)
txt(511, 500, "Revise with evidence", 20, blue, "b", "mm", 225)
txt(51, 427, "VERSION CHECK", 19, teal, "m")
for j, v in enumerate(["A change to a declared source,", "script or output invalidates", "its earlier result. Undeclared", "inputs can escape detection."]):
    txt(51, 469+30*j, v, 21, ink, width=315)
txt(635, 603, "Same model, fresh context, shared workspace", 20, slate)
foot("Veritas via R2 supplied the author and review loops. Local additions include version checks and focused review.")
save("01-architecture")

recovery = rows("recovery")
plate(2, "RECOVERY COST   /   SIWC", "One more completion, no extra points",
      "Retry interrupted runs only. Keep completed zeros. Each point shows the mean over all 29 tasks.")
txt(52, 220, "Mean score", 21, ink, "b")
for i, y in enumerate(range(35, 56, 5)):
    h = 533-(y-35)*13
    line(116, h, 785, h, rule, 1.5)
    txt(98, h, f"{y/100:.2f}", 19, slate, "r", "rm")
for v in range(100, 401, 50):
    x = 116+(v-100)*2.15
    txt(x, 565, v, 19, slate, "r", "mm")
txt(438, 605, "Cumulative reported tokens (millions)", 21, ink, "b", "mm")


def symbol(x, y, color):
    if color == blue:
        dot(x, y, 9, color)
    else:
        poly([(x-11, y), (x, y-11), (x+11, y), (x, y+11)], color)


for m, c, lx in [("astra", blue, 415), ("sol", teal, 638)]:
    symbol(lx, 220, c)
    txt(lx+19, 220, "GPT-6.3 Astra" if m == "astra" else "GPT-6.2 Sol", 20, c, "b")
    series = [v for v in recovery if v["model"] == m]
    pts = [(116+(int(v["recorded_tokens"])/1e6-100)*2.15,
            533-(float(v["score_if_incomplete_zero"])-.35)*1300) for v in series]
    for a, b in zip(pts, pts[1:]):
        line(*a, *b, c, 4)
    for i, ((x, y), r) in enumerate(zip(pts, series)):
        symbol(x, y, c)
        if m == "astra" and i == 3:
            continue
        dx, dy = ([(-55, -27), (36, 27), (-44, -30)] if m == "astra" else [(0, 30), (0, -32)])[i]
        n = "3–4" if m == "astra" and i == 2 else r["max_attempts"]
        txt(x+dx, y+dy, f"{n}  /  {float(r['score_if_incomplete_zero']):.3f}", 21, c, "b", "mm")
box(822, 213, 1150, 612, pale)
txt(843, 246, "ASTRA   /   CAP 3 → 4", 19, blue, "m")
last = [int(r["recorded_tokens"]) for r in recovery if r["model"] == "astra"]
txt(840, 302, f"+{(last[-1]-last[-2])/1e6:.2f}M", 42, ink, "b")
txt(843, 351, "28 → 29 finished tasks", 22)
txt(843, 384, "Mean held at 0.521.", 22)
line(843, 419, 1129, 419, "#ABC2D0")
txt(843, 452, "SOL   /   SEPARATE RETRIES", 18, teal, "m", width=290)
costs = {int(r["wave"]): int(r["task_tokens"]) for r in rows("sections") if r["model"] == "sol"}
txt(840, 504, f"+{(sum(costs.values())-costs[min(costs)])/1e6:.2f}M", 38, ink, "b")
txt(843, 550, "Five more specification", 21)
txt(843, 581, "runs. All scored zero.", 21)
foot("Labels show attempt cap / mean. Missing tasks score zero. Counts include cache and judging. Some usage is missing.")
save("02-score-cost")

plate(3, "PAIRED OUTCOMES   /   SIWC", "Both models struggled on 11 of 29 tasks",
      "One square per task, grouped by scoring method. A low score means below 0.40 on the first normal result.")
overlap = rows("low-overlap")
keys = ["both_low", "astra_only_low", "sol_only_low", "neither_low"]
totals = [sum(int(r[k]) for r in overlap) for k in keys]
cols = [rust, blue, teal, "#D7E2E8"]
for x, c, v, string in zip([51, 306, 579, 837], cols, totals, ["Both low", "Only Astra low", "Only Sol low", "Neither low"]):
    box(x, 211, x+21, 232, c)
    txt(x+33, 222, f"{string}  ·  {v}", 21, ink, "b")
for j, (r, title) in enumerate(zip(overlap, ["Program only", "Program + judge", "Rubric only"])):
    y = 274+44*j
    txt(50, y, title, 22, ink, "b")
    txt(320, y, r["tasks"], 21, slate, "m", "rm")
    a = 354
    for k, c in zip(keys, cols):
        for _ in range(int(r[k])):
            box(a, y-14, a+47, y+14, c)
            a += 57
line(50, 400, 1150, 400, ink)
groups = {r["category"]: int(r["count"]) for r in rows("failure-groups")}
txt(50, 438, "27 low scores across 58 completed runs", 26, ink, "b")
txt(1150, 438, "Astra 13    /    Sol 14", 21, slate, "b", "rm")
names = {
    "Judge criterion": "Missed rubric criterion",
    "Other hard or package condition": "Other hard or file requirement",
    "All-scenario feasibility failed": "Infeasible in at least one scenario",
    "Registration forfeit": "Requirements register penalty",
    "Entry-sensitive connectivity": "Entry point changed connectivity",
    "Text fidelity or length": "Guide text or length mismatch",
    "Mixed. register complete but hard pass rate zero": "No hard checks passed in mixed task",
}
for i, (k, label) in enumerate(names.items()):
    x = 50 if i < 4 else 619
    y = 483+(i % 4)*40
    txt(x, y, label, 20, ink, width=322)
    box(x+332, y-7, x+332+groups[k]*17, y+7, rust)
    txt(x+520, y, groups[k], 21, ink, "b", "rm")
foot("Each low result contributes one documented finding. Other problems may coexist. Four tasks appear only in totals.")
save("03-failures")
