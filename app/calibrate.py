"""Bring the fast profile match closer to the AI's judgement.

Two parts:
1. Text similarity between the profile and each posting (TF-IDF cosine). Keyword lists only know ~40
   skills; the vocabulary of a posting (EPCM, estimating, procurement …) shows what the job really is.
2. Per-user calibration: a small ridge regression from the match features to the AI fit, learned from
   the jobs the AI has rated. Used only when it predicts the AI better than the default formula
   (leave-one-out check). The AI score itself is never changed.
"""
import math
import re
from collections import Counter

from .textutil import norm

STOP = set("""
aber alle allem allen aller alles als also am an andere anderen auch auf aus bei beim bereits bis bitte bzw da dabei
damit dann darauf das dass dein deine dem den denen der deren des dich die dies diese diesem diesen dieser dir doch dort
du durch ein eine einem einen einer eines einfach er es etwa euch euer eure fur ganz gerne gibt hast hat hatte haben
hier hin ich ihr ihre ihrem ihren ihrer im in ins ist ja je jede jedem jeden jeder jetzt kann kannst kein keine konnen
mehr mit muss nach neue neuen nicht noch nur ob oder ohne sehr sich sie sind so sowie sowohl uber um und uns unser
unsere unserem unseren unter viel vom von vor wann war was weil welche wenn wer werden wie wir wird wo zu zum zur
a about above after all also an and any are as at be been being both but by can could do does each for from had has
have having he her here his how i if in into is it its just like may more most must my no nor not of on once only or
other our out over own per same she should so some such than that the their them then there these they this those
through to too under until up very was we well were what when where which while who whom why will with within would
you your yours job role team work working position candidate company experience years year strong skills ability
excellent good knowledge across including new within based ensure support provide well you'll we're m w d f h
""".split())


def tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z][a-z0-9+#.]{2,}", norm(text or "")) if t not in STOP and not t.isdigit()]


class TfIdf:
    def __init__(self, docs: list[str]):
        self.n = max(1, len(docs))
        df = Counter()
        for d in docs:
            df.update(set(tokens(d)))
        self.idf = {t: math.log((1 + self.n) / (1 + c)) + 1 for t, c in df.items()}

    def vec(self, text: str) -> dict[str, float]:
        tf = Counter(tokens(text))
        v = {t: (1 + math.log(c)) * self.idf.get(t, math.log(1 + self.n) + 1) for t, c in tf.items()}
        norm_ = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / norm_ for t, x in v.items()}


def cosine(a: dict, b: dict) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(x * b.get(t, 0.0) for t, x in a.items())


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    return s[min(len(s) - 1, int(p * (len(s) - 1)))]


# ------------------------------------------------------------- regression ---

FEATURES = ["cov", "title", "domain", "sim", "sen"]


def row(f: dict) -> list[float]:
    x = [1.0] + [float(f.get(k, 0.0)) for k in FEATURES]
    x.append(x[2] * x[4])          # title × similarity: right kind of job AND right content
    return x


def _solve(a: list[list[float]], b: list[float]) -> list[float]:
    n = len(b)
    m = [r[:] + [b[i]] for i, r in enumerate(a)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[p] = m[p], m[c]
        if abs(m[c][c]) < 1e-12:
            continue
        for r in range(n):
            if r != c:
                f = m[r][c] / m[c][c]
                for k in range(c, n + 1):
                    m[r][k] -= f * m[c][k]
    return [m[i][n] / m[i][i] if abs(m[i][i]) > 1e-12 else 0.0 for i in range(n)]


def ridge(xs: list[list[float]], ys: list[float], lam: float = 0.6) -> list[float]:
    k = len(xs[0])
    a = [[sum(x[i] * x[j] for x in xs) + (lam if i == j and i > 0 else 0.0) for j in range(k)] for i in range(k)]
    b = [sum(x[i] * y for x, y in zip(xs, ys)) for i in range(k)]
    return _solve(a, b)


def predict(w: list[float], f: dict) -> float:
    return max(0.0, min(1.0, sum(wi * xi for wi, xi in zip(w, row(f)))))


def fit_calibration(samples: list[tuple[dict, float, float]], min_n: int = 8) -> dict | None:
    """samples: (features, default_fit 0–100, ai_fit 0–100). Returns the model if it beats the default."""
    if len(samples) < min_n:
        return None
    xs = [row(f) for f, _, _ in samples]
    ys = [ai / 100 for _, _, ai in samples]
    mae_default = sum(abs(d - ai) for _, d, ai in samples) / len(samples)
    errs = []
    for i in range(len(samples)):                 # leave-one-out
        w = ridge(xs[:i] + xs[i + 1:], ys[:i] + ys[i + 1:])
        errs.append(abs(100 * predict(w, samples[i][0]) - samples[i][2]))
    mae_cal = sum(errs) / len(errs)
    if mae_cal > mae_default - 2:
        return {"active": False, "n": len(samples), "mae_default": round(mae_default, 1), "mae_cal": round(mae_cal, 1)}
    return {"active": True, "w": [round(v, 5) for v in ridge(xs, ys)], "n": len(samples),
            "mae_default": round(mae_default, 1), "mae_cal": round(mae_cal, 1)}
