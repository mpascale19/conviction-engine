"""È già successo: per l'ultimo acquisto degli insider di un'azienda, le situazioni
più simili del passato, in tutte le aziende seguite, e com'è andata dopo.

Una "situazione" è un episodio di acquisti: comincia con il primo acquisto sul
mercato dopo almeno GAP_DAYS giorni senza acquisti in quell'azienda e raccoglie
quelli dei WINDOW giorni seguenti. Si guarda il giorno dell'ultimo acquisto
dell'episodio (l'"ancora"): quel giorno la situazione è tutta nota.

Che cosa vuol dire "simile": sei misure prese all'ancora, ciascuna in unità di
deviazione standard su tutti gli episodi, con un peso:
  persone che hanno comprato (fino a 5), se c'è un dirigente apicale,
  l'importo (in logaritmo), il prezzo nei sei mesi e nel mese prima,
  la distanza dal massimo dell'ultimo anno.
Un episodio di un altro settore paga una distanza in più (SECTOR). Al massimo
MAX_SAME episodi della stessa azienda fra i cinque, perché cinque volte la
stessa azienda non sono cinque casi.

Com'è andata: il prezzo HORIZON sedute dopo l'ancora, da solo e contro il
riferimento del settore. Accanto ai cinque, le WIDE situazioni più simili, per
dire quanto spesso è andata bene: cinque casi sono un aneddoto, cinquanta già
meno. Non è una previsione: la prova vera della regola è il backtest.
"""
from bisect import bisect_left
from datetime import date, timedelta
import math

from . import rules

GAP_DAYS = 90        # giorni senza acquisti perché ne cominci un episodio nuovo
WINDOW = 30          # giorni dal primo acquisto che fanno parte dell'episodio
PRE = 126            # sedute di prezzo prima dell'ancora (sei mesi), nel grafico e nella misura
HORIZON = 63         # sedute dopo l'ancora (tre mesi)
STEP = 3             # una seduta ogni STEP nel percorso che va nella scheda
K = 5                # le situazioni mostrate
WIDE = 50            # le situazioni contate
MAX_SAME = 2         # episodi della stessa azienda fra i K
SECTOR = 0.35        # distanza in più per un episodio di un altro settore
WEIGHTS = {"people": 1.2, "senior": 0.8, "value": 1.0, "mom6": 1.0, "mom1": 0.6, "dd": 0.8}


def _px(rows):
    out = sorted((r[0], float(r[1])) if not isinstance(r, dict) else (r["d"], float(r["c"]))
                 for r in rows or [] if (r[1] if not isinstance(r, dict) else r.get("c")))
    return [d for d, _ in out], [c for _, c in out]


def episodes(d, titles):
    """Un'azienda -> i suoi episodi di acquisto: [{start, anchor, people, senior, value}]."""
    buys = sorted((t for t in d.get("tx") or [] if t.get("kind") == "BUY" and t.get("date")),
                  key=lambda t: t["date"])
    out, last = [], None
    for t in buys:
        day = date.fromisoformat(t["date"][:10])
        if last is None or (day - last).days > GAP_DAYS:
            out.append({"start": day, "buys": []})
        last = day
        ep = out[-1]
        if (day - ep["start"]).days <= WINDOW:
            ep["buys"].append(t)
    res = []
    for ep in out:
        b = ep["buys"]
        res.append({"start": ep["start"].isoformat(), "anchor": b[-1]["date"][:10],
                    "people": len({x.get("who") for x in b}),
                    "senior": any(rules.is_senior(x, titles) for x in b),
                    "value": round(sum(x.get("value") or 0 for x in b))})
    return res


def _measure(ep, dates, px, bdates, bpx):
    """Le misure al giorno dell'ancora e, se il prezzo c'è, com'è andata. None senza abbastanza prezzi."""
    a = bisect_left(dates, ep["anchor"])
    if a >= len(dates) or a < 21:
        return None
    if (date.fromisoformat(dates[a]) - date.fromisoformat(ep["anchor"])).days > 7:
        return None                       # buco nei prezzi: l'ancora non ha una seduta vicina
    p0 = px[a]
    lo = max(0, a - PRE)
    m = dict(ep)
    m["mom6"] = round(p0 / px[lo] - 1, 4) if a - lo >= 63 else None
    m["mom1"] = round(p0 / px[a - 21] - 1, 4)
    m["dd"] = round(p0 / max(px[max(0, a - 252):a + 1]) - 1, 4)
    m["r3"] = m["rel"] = None
    if a + HORIZON < len(px):
        m["r3"] = round(px[a + HORIZON] / p0 - 1, 4)
        if bdates:
            i, j = bisect_left(bdates, dates[a]), bisect_left(bdates, dates[a + HORIZON])
            if i < len(bdates) and j < len(bdates) and bpx[i]:
                m["rel"] = round(m["r3"] - (bpx[j] / bpx[i] - 1), 4)
    m["_a"], m["_lo"] = a, lo
    return m


def _vec(m):
    return {"people": min(m["people"], 5), "senior": 1.0 if m["senior"] else 0.0,
            "value": math.log10((m["value"] or 0) + 1), "mom6": max(-1.0, min(1.0, m["mom6"] or 0.0)),
            "mom1": max(-0.6, min(0.6, m["mom1"] or 0.0)), "dd": m["dd"] or 0.0}


def _path(px, m):
    """Il prezzo da sei mesi prima a tre mesi dopo l'ancora, 100 all'ancora, una seduta ogni STEP."""
    a, lo = m["_a"], m["_lo"]
    hi = min(len(px) - 1, a + HORIZON)
    idx = sorted(set(list(range(a, lo - 1, -STEP)) + list(range(a, hi + 1, STEP)) + [hi]))
    return [round(px[i] / px[a] * 100, 1) for i in idx], idx.index(a)


def _median(xs):
    xs = sorted(xs)
    n = len(xs)
    return None if not n else (xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2)


def run(results, cfg, today=None):
    """-> {ticker: blocco "analogs" della scheda}. Le aziende senza acquisti misurabili non ci sono."""
    titles = cfg["rules"]["senior_titles"]
    pool, now = [], {}
    series = {}
    for d in results:
        t = d["company"]["ticker"]
        dates, px = _px(d.get("_px_long") or (d.get("price") or {}).get("series"))
        bdates, bpx = _px(d.get("_bench_long"))
        if len(dates) < 64:
            continue
        series[t] = px
        ms = [m for m in (_measure(e, dates, px, bdates, bpx) for e in episodes(d, titles)) if m]
        for m in ms:
            m["t"], m["group"], m["name"] = t, d.get("group"), d["company"].get("name") or t
        if ms:
            now[t] = ms[-1]
            m0 = ms[-1]
            m0["recent"] = (date.fromisoformat(dates[-1]) - date.fromisoformat(m0["anchor"])).days <= 90
        pool += [m for m in ms if m["r3"] is not None and m["mom6"] is not None]
    if len(pool) < K + 1:
        return {}
    vecs = [_vec(m) for m in pool]
    mean = {k: sum(v[k] for v in vecs) / len(vecs) for k in WEIGHTS}
    sd = {k: (sum((v[k] - mean[k]) ** 2 for v in vecs) / len(vecs)) ** 0.5 or 1.0 for k in WEIGHTS}
    z = [{k: (v[k] - mean[k]) / sd[k] for k in WEIGHTS} for v in vecs]
    out = {}
    for t, m0 in now.items():
        if m0["mom6"] is None:
            continue
        v0 = _vec(m0)
        z0 = {k: (v0[k] - mean[k]) / sd[k] for k in WEIGHTS}
        g0 = (m0.get("group") or {}).get("it") if isinstance(m0.get("group"), dict) else m0.get("group")
        cut = (date.fromisoformat(m0["anchor"]) - timedelta(days=1)).isoformat()
        cand = []
        for m, zz in zip(pool, z):
            if m is m0 or (m["t"] == t and m["anchor"] >= m0["start"]) or m["anchor"] > cut:
                continue                  # niente sé stesso, niente episodi che finiscono dopo l'ancora
            dist = sum(WEIGHTS[k] * (zz[k] - z0[k]) ** 2 for k in WEIGHTS) ** 0.5
            g = (m.get("group") or {}).get("it") if isinstance(m.get("group"), dict) else m.get("group")
            cand.append((dist + (0 if g == g0 else SECTOR), m))
        cand.sort(key=lambda x: x[0])
        near, per = [], {}
        for dist, m in cand:
            if per.get(m["t"], 0) >= MAX_SAME:
                continue
            per[m["t"]] = per.get(m["t"], 0) + 1
            path, o = _path(series[m["t"]], m)
            near.append({"t": m["t"], "name": m["name"], "group": m.get("group"), "anchor": m["anchor"],
                         "start": m["start"], "people": m["people"], "senior": m["senior"], "value": m["value"],
                         "mom6": m["mom6"], "dd": m["dd"], "r3": m["r3"], "rel": m["rel"],
                         "dist": round(dist, 2), "path": path, "o": o})
            if len(near) == K:
                break
        wide = [m for _, m in cand[:WIDE]]
        rels = [m["rel"] for m in wide if m["rel"] is not None]
        r3s = [m["r3"] for m in wide]
        out[t] = {
            "now": {k: m0[k] for k in ("start", "anchor", "people", "senior", "value", "mom6", "mom1", "dd", "recent")},
            "near": near,
            "wide": {"n": len(wide), "n_rel": len(rels),
                     "up": round(sum(1 for x in r3s if x > 0) / len(r3s) * 100) if r3s else None,
                     "med": _median(r3s) and round(_median(r3s), 4),
                     "up_rel": round(sum(1 for x in rels if x > 0) / len(rels) * 100) if rels else None,
                     "med_rel": _median(rels) and round(_median(rels), 4)},
            "rules": {"gap": GAP_DAYS, "window": WINDOW, "pre": PRE, "horizon": HORIZON, "step": STEP,
                      "k": K, "wide": WIDE, "pool": len(pool)},
        }
    return out
