"""Scarica da GitHub i pacchetti di trascrizioni in una cartella del tuo computer.

Il giro "Scarica trascrizioni" (trascrizioni.yml) lascia ogni giorno un
pacchetto trascrizioni-N sotto "Artifacts", per tre giorni. Questo programma li
cerca tutti e scarica quelli che non hai ancora, in una cartella sola:

    Conviction Engine/trascrizioni/trascrizioni-27.zip
    Conviction Engine/trascrizioni/trascrizioni-27/      (lo stesso, già aperto)

Poi lo zip si dà a Claude nella conversazione, come sempre.

Come si usa (serve solo Python 3, niente da installare):

    python strumenti/scarica_trascrizioni.py
    python strumenti/scarica_trascrizioni.py --cartella "D:/Trascrizioni"

Su Windows basta anche il doppio clic sul file.

La prima volta chiede un token di GitHub e lo salva nel file
.conviction-engine-token nella tua cartella utente, così non lo chiede più.
GitHub vuole un token anche per i repository pubblici, quando si scaricano gli
artifact. Come farlo: GitHub > Settings > Developer settings > Personal access
tokens > Fine-grained tokens > Generate new token; Repository access: solo
conviction-engine; Permissions > Repository permissions > Actions: Read-only.
Il token serve solo a leggere: non può cambiare niente nel repository.

Le trascrizioni restano sul tuo computer: questa cartella non va mai messa nel
repository (sono testi protetti).
"""
import argparse
import getpass
import json
import os
import sys
import urllib.error
import urllib.request
import zipfile

REPO = "mpascale19/conviction-engine"
API = "https://api.github.com"
PREFIX = "trascrizioni-"
TOKEN_FILE = os.path.join(os.path.expanduser("~"), ".conviction-engine-token")
DEFAULT_DIR = os.path.join(os.path.expanduser("~"), "Conviction Engine", "trascrizioni")


def token():
    t = os.environ.get("GITHUB_TOKEN", "").strip()
    if t:
        return t
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            t = f.read().strip()
        if t:
            return t
    except OSError:
        pass
    print("Serve un token di GitHub con il permesso Actions: Read-only (vedi le istruzioni in cima al file).")
    t = getpass.getpass("Incolla il token (non si vede mentre lo incolli) e premi Invio: ").strip()
    if not t:
        raise SystemExit("Nessun token: mi fermo.")
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        f.write(t)
    try:
        os.chmod(TOKEN_FILE, 0o600)
    except OSError:
        pass
    print(f"Token salvato in {TOKEN_FILE}.")
    return t


def api(path, tok):
    req = urllib.request.Request(API + path, headers={
        "Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "conviction-engine-scarica"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def download(url, tok, dest):
    """GitHub risponde con un rinvio a un indirizzo temporaneo: il token va solo a GitHub, non lì."""
    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {tok}",
                                               "User-Agent": "conviction-engine-scarica"})
    try:
        r = opener.open(req, timeout=60)
        data = r.read()
    except urllib.error.HTTPError as e:
        if e.code not in (301, 302, 303, 307, 308):
            raise
        loc = e.headers.get("Location")
        with urllib.request.urlopen(urllib.request.Request(loc, headers={"User-Agent": "conviction-engine-scarica"}),
                                    timeout=300) as r:
            data = r.read()
    tmp = dest + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, dest)


def artifacts(tok, repo):
    out, page = [], 1
    while True:
        r = api(f"/repos/{repo}/actions/artifacts?per_page=100&page={page}", tok)
        arts = r.get("artifacts") or []
        out += [a for a in arts if a.get("name", "").startswith(PREFIX) and not a.get("expired")]
        if len(arts) < 100 or page >= 5:
            return out
        page += 1


def main():
    ap = argparse.ArgumentParser(description="Scarica i pacchetti di trascrizioni da GitHub.")
    ap.add_argument("--cartella", default=DEFAULT_DIR, help=f"dove salvarli (di solito {DEFAULT_DIR})")
    ap.add_argument("--repo", default=REPO)
    a = ap.parse_args()
    os.makedirs(a.cartella, exist_ok=True)
    tok = token()
    try:
        arts = artifacts(tok, a.repo)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 404):
            raise SystemExit(f"GitHub non accetta il token (errore {e.code}). Controlla che abbia Actions: "
                             f"Read-only su {a.repo}; per cambiarlo cancella {TOKEN_FILE} e riparti.")
        raise
    new = 0
    for art in sorted(arts, key=lambda x: x.get("created_at") or ""):
        name = art["name"]
        zpath = os.path.join(a.cartella, name + ".zip")
        if os.path.exists(zpath):
            continue
        if not art.get("size_in_bytes"):
            print(f"  {name}: vuoto, lo salto")
            continue
        print(f"  scarico {name} ({art['size_in_bytes'] // 1024} KB, del {art['created_at'][:10]})")
        download(art["archive_download_url"], tok, zpath)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(os.path.join(a.cartella, name))
            docs = [n for n in z.namelist() if n.endswith(".docx")]
        print(f"    {len(docs)} trascrizioni")
        new += 1
    if not arts:
        print("Su GitHub non c'è nessun pacchetto di trascrizioni ancora disponibile (restano tre giorni).")
    print(f"\n{new} pacchetti nuovi in {a.cartella}" if new else f"\nNiente di nuovo: hai già tutto in {a.cartella}")


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        if e.code not in (None, 0):
            print(e.code if isinstance(e.code, str) else "")
    except Exception as e:
        print(f"Errore: {type(e).__name__}: {e}")
    if sys.stdin and sys.stdin.isatty() and os.name == "nt":
        input("\nPremi Invio per chiudere.")
