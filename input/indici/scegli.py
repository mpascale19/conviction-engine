"""La scelta delle 200 small e mid cap: regola fissa, ripetibile.

Per ciascun indice (S&P MidCap 400, S&P SmallCap 600):
- si tengono i settori delle duecento grandi: tecnologia, finanza, sanità,
  industria, energia, consumi discrezionali, beni di prima necessità;
- si tolgono le aziende già seguite, i ticker con un punto (classi di azioni)
  e, fra due classi della stessa azienda, la seconda;
- i 100 posti si dividono fra i settori in proporzione a quante aziende ha
  ciascun settore (resti più grandi);
- dentro un settore l'ordine è quello dell'impronta SHA-1 di
  "conviction-engine|TICKER": un sorteggio che chiunque può rifare.

Sostituzioni (stessa regola: il ticker successivo nello stesso settore e
nello stesso ordine). Le liste di Wikipedia del 24/11/2026 avevano ancora
due aziende già sparite dalla borsa:
- QRVO -> BMI: Qorvo si è fusa in Skyworks (ottobre 2026);
- HLX -> KNTK: Helix si è fusa con Hornbeck Offshore (settembre 2026).
Uscite dopo, comprate da un'altra società:
- VAL -> DTM: Valaris, da Transocean (1° dicembre 2026);
- OGN -> USPH: Organon, da Sun Pharma (11 dicembre 2026);
- MKTX -> EGBN: MarketAxess, da Intercontinental Exchange (18 dicembre 2026).
La prossima la dice lo script: gli stessi argomenti e, al posto del file da
scrivere, --dopo TICKER.

SUPN resta: il 2 novembre 2026 Supernus si è fusa con Indivior, e la società
unita (Supernus, Inc., la ex Indivior) è quotata al Nasdaq ancora come SUPN
dal 3 novembre. INDV è esistito un solo giorno. (Il 25/11 l'avevo sostituita
per errore con INDV, che la SEC non trova più.)
"""
import hashlib, json, sys

DUP = {"UA", "CENTA"}                      # la seconda classe di un'azienda già in elenco
SPARITE = {"QRVO", "HLX", "INDV"}          # negli elenchi del 24/11/2026, ma non più in borsa

def load(p):
    out = {}
    for line in open(p):
        sec, t = line.split(":")
        out[sec.strip()] = t.split()
    return out

def draw(ts):
    return sorted(ts, key=lambda t: hashlib.sha1(("conviction-engine|" + t).encode()).hexdigest())

def pick(lists, skip, n=100):
    elig = {s: [t for t in ts if t not in skip and "." not in t] for s, ts in lists.items()}
    tot = sum(len(v) for v in elig.values())
    quota = {s: n * len(v) / tot for s, v in elig.items()}
    seats = {s: int(q) for s, q in quota.items()}
    for s in sorted(quota, key=lambda s: quota[s] - seats[s], reverse=True)[:n - sum(seats.values())]:
        seats[s] += 1
    return {s: sorted(draw(v)[:seats[s]]) for s, v in elig.items()}

def dopo(ticker, lists, skip):
    """Chi prende il posto di `ticker`: la prima del sorteggio, nel suo settore, che non è in `skip`."""
    for ts in lists.values():
        if ticker in ts:
            return next((t for t in draw(ts) if t != ticker and t not in skip and "." not in t), None)
    return None

if __name__ == "__main__":
    cfg = json.load(open(sys.argv[1]))
    have = {t for g in cfg["universi"] for t in g["tickers"]}
    mid = load(sys.argv[2]); small = load(sys.argv[3])
    mid_all = {t for v in mid.values() for t in v}
    if sys.argv[4] == "--dopo":
        skip = have | SPARITE | set(cfg.get("uscite") or {})
        t = sys.argv[5].upper()
        print(dopo(t, mid, skip) or dopo(t, small, skip | mid_all | DUP) or f"{t} non è negli elenchi")
    else:
        pm = pick(mid, have)
        ps = pick(small, have | mid_all | DUP)
        for name, p in (("mid", pm), ("small", ps)):
            print(name, {s: len(v) for s, v in p.items()}, sum(len(v) for v in p.values()))
            for s, v in p.items(): print("  ", s, " ".join(v))
        json.dump({"mid": pm, "small": ps}, open(sys.argv[4], "w"), indent=1)
