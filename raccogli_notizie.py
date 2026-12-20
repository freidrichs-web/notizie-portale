"""Novità per categoria: ogni giorno legge le fonti di fonti.json (feed RSS/Atom o pagine delle notizie) e salva
le novità con data, fonte, titolo, link e categorie (macro-categorie e specializzazioni di categorie.json).

Regole:
- prima di leggere una fonte controlla il suo robots.txt: se la lettura automatica non è permessa la salta;
- delle fonti ufficiali salva titolo, data, link e il breve sommario del feed, quando c'è;
- delle riviste (tipo "rivista") salva solo titolo, data, fonte e link, e solo se hanno un feed RSS: mai il testo;
- non scarica gli articoli: il testo si legge sulla fonte.

Uso: python raccogli_notizie.py [chiave ...]   (vuoto = tutte le fonti attive)"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from lxml import etree

BASE = Path(__file__).resolve().parent
DATI = BASE / "dati"
NOTIZIE = DATI / "notizie.csv"
VISTI = DATI / "visti.json"
STATO = DATI / "stato_fonti.json"
UA = "notizie-portale/1.0 (+https://github.com/addisfederico-web/notizie-portale)"
S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept-Language": "it-IT,it;q=0.9"})
ORA = datetime.now(timezone.utc)
PUBBLICATE = DATI / "pubblicate.csv"
CAMPI = ["id", "data", "trovata", "fonte", "tipo_fonte", "ambito", "titolo", "sommario", "link", "macro",
         "specializzazioni", "duplicato_di", "gia_pubblicata"]
PAROLE_VUOTE = set("""il lo la i gli le un uno una di a da in con su per tra fra e o ed che del dello della dei degli delle
al allo alla ai agli alle dal dallo dalla dai dagli dalle nel nello nella nei negli nelle sul sullo sulla sui sugli sulle
è non come più anche ecco cosa quali quale quando dove nuovo nuova nuovi nuove the of and to for on with new""".split())
ROBOTS: dict[str, RobotFileParser | None] = {}


def permesso(url: str) -> bool:
    host = f"{urlparse(url).scheme}://{urlparse(url).netloc}"
    if host not in ROBOTS:
        rp = RobotFileParser()
        try:
            r = S.get(host + "/robots.txt", timeout=30)
            if r.status_code == 200:
                rp.parse(r.text.splitlines())
            elif r.status_code in (401, 403):
                rp.disallow_all = True
            else:
                rp.allow_all = True
        except requests.RequestException:
            rp = None  # robots non leggibile: per prudenza si salta la fonte
        ROBOTS[host] = rp
    rp = ROBOTS[host]
    return rp is not None and rp.can_fetch(UA, url)


def get(url: str) -> requests.Response | None:
    if not permesso(url):
        print(f"  robots.txt non permette la lettura di {url}")
        return None
    for n in range(3):
        try:
            r = S.get(url, timeout=60)
            if r.status_code == 200:
                return r
            print(f"  risposta {r.status_code} da {url}")
            if r.status_code in (403, 404, 410, 429):
                return None
        except requests.RequestException as e:
            print(f"  errore {str(e)[:100]}")
        time.sleep(5 * (n + 1))
    return None


def pulisci(t: str | None) -> str:
    t = re.sub(r"<[^>]+>", " ", t or "")
    return " ".join(t.split())


def data_iso(t: str | None) -> str:
    if not t:
        return ""
    t = t.strip()
    try:
        return parsedate_to_datetime(t).date().isoformat()
    except (TypeError, ValueError, IndexError):
        pass
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        return m.group(0)
    m = re.search(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", t)
    if m:
        return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}"
    return ""


def leggi_feed(xml: bytes, base: str) -> list[dict] | None:
    try:
        root = etree.fromstring(xml, etree.XMLParser(recover=True, huge_tree=True))
    except etree.XMLSyntaxError:
        return None
    if root is None:
        return None
    nome = etree.QName(root).localname.lower()
    if nome not in ("rss", "feed", "rdf"):
        return None
    out = []
    for it in root.iter("{*}item", "{*}entry", "item", "entry"):
        def campo(*nomi):
            for n in nomi:
                el = it.find(f"{{*}}{n}")
                if el is None:
                    el = it.find(n)
                if el is not None:
                    return el
            return None
        tit = campo("title")
        link = campo("link")
        href = ""
        if link is not None:
            href = (link.get("href") or link.text or "").strip()
        dt = campo("pubDate", "published", "updated", "date")
        som = campo("description", "summary")
        titolo = pulisci("".join(tit.itertext()) if tit is not None else "")
        if titolo and href:
            out.append({"titolo": titolo, "link": urljoin(base, href),
                        "data": data_iso(dt.text if dt is not None else ""),
                        "sommario": pulisci("".join(som.itertext()) if som is not None else "")[:300]})
    return out


def trova_feed(html: bytes, base: str) -> str | None:
    root = etree.fromstring(html, etree.HTMLParser(recover=True))
    if root is None:
        return None
    for el in root.iter("link"):
        if (el.get("rel") or "").lower() == "alternate" and "xml" in (el.get("type") or "").lower() and el.get("href"):
            return urljoin(base, el.get("href"))
    return None


def leggi_pagina(html: bytes, base: str, filtro: str | None) -> list[dict]:
    """Elenco delle notizie da una pagina HTML: i link del contenuto principale con un titolo vero."""
    root = etree.fromstring(html, etree.HTMLParser(recover=True))
    if root is None:
        return []
    for el in root.xpath("//nav|//header|//footer|//script|//style|//aside"):
        el.getparent().remove(el)
    host = urlparse(base).netloc
    out, visti = [], set()
    for a in root.iter("a"):
        href = a.get("href") or ""
        titolo = pulisci("".join(a.itertext()))
        if len(titolo) < 35 or len(titolo) > 300 or href.startswith(("#", "mailto:", "javascript:")):
            continue
        url = urljoin(base, href)
        if urlparse(url).netloc != host or url.rstrip("/") == base.rstrip("/"):
            continue
        if filtro and not re.search(filtro, url):
            continue
        if url in visti:
            continue
        visti.add(url)
        contesto = pulisci("".join(a.getparent().itertext())) if a.getparent() is not None else ""
        out.append({"titolo": titolo, "link": url, "data": data_iso(contesto), "sommario": ""})
    return out[:60]


def leggi_modifiche_norme(testo_csv: str, link_base: str) -> list[dict]:
    """Righe di modifiche.csv della repo norme-portale: una novità per ogni norma cambiata."""
    out = []
    for r in csv.DictReader(testo_csv.splitlines(), delimiter=";"):
        art = (r.get("articoli_cambiati") or "").split()
        dove = f": articoli {', '.join(art[:8])}" + ("…" if len(art) > 8 else "") if art else ""
        out.append({"titolo": f"Modificata {r['titolo']}{dove}", "data": r["data"],
                    "link": f"{link_base}#{r['chiave']}-{r['data']}", "sommario": ""})
    return out


def categorie(testo: str, cat: dict) -> tuple[list[str], list[str]]:
    t = " " + testo.lower() + " "
    macro, spec = set(), []
    for m, specs in cat.items():
        if m.startswith("_"):
            continue
        for s, parole in specs.items():
            if any(re.search(r"(?<![a-zà-ù])" + re.escape(p.lower()), t) for p in parole):
                if not s.startswith("_"):
                    spec.append(s)
                macro.add(m)
    return sorted(macro), spec


def parole(titolo: str) -> set[str]:
    t = re.sub(r"[^0-9a-zà-ù ]", " ", titolo.lower())
    return {w[:7] for w in t.split() if len(w) > 2 and w not in PAROLE_VUOTE}


def simili(a: set[str], b: set[str]) -> bool:
    """Stessa notizia se i titoli hanno almeno il 60% di parole importanti in comune (radici di 7 lettere)."""
    if len(a) < 3 or len(b) < 3:
        return False
    return len(a & b) / len(a | b) >= 0.6 or len(a & b) >= 5 and len(a & b) / min(len(a), len(b)) >= 0.8


def gia_pubblicate() -> list[tuple[set[str], str, str]]:
    """Articoli già pubblicati sul sito (dati/pubblicate.csv: titolo, link, data, fonte_ufficiale), se il file c'è."""
    if not PUBBLICATE.exists():
        return []
    out = []
    for r in csv.DictReader(PUBBLICATE.open(encoding="utf-8")):
        out.append((parole(r.get("titolo", "")), r.get("link", ""), r.get("fonte_ufficiale", "")))
    return out


def segna_duplicati(righe: list[dict]) -> None:
    """Per ogni novità: duplicato_di = id della prima novità uguale arrivata negli ultimi 21 giorni da un'altra fonte;
    gia_pubblicata = link del nostro articolo se ne abbiamo già pubblicato uno sullo stesso fatto."""
    pubbl = gia_pubblicate()
    viste: list[tuple[set[str], str, str, str]] = []  # parole, id, data trovata, fonte
    for r in righe:
        p = parole(r["titolo"])
        r["duplicato_di"] = ""
        for pv, idv, dv, fv in reversed(viste):
            if dv and r["trovata"] and (datetime.fromisoformat(r["trovata"]) - datetime.fromisoformat(dv)).days > 21:
                break
            if fv != r["fonte"] and simili(p, pv):
                r["duplicato_di"] = idv
                break
        r["gia_pubblicata"] = ""
        for pp, link, fonte_uff in pubbl:
            if (fonte_uff and fonte_uff == r["link"]) or simili(p, pp):
                r["gia_pubblicata"] = link or "si"
                break
        viste.append((p, r["id"], r["trovata"], r["fonte"]))


def main() -> int:
    fonti = json.loads((BASE / "fonti.json").read_text(encoding="utf-8"))["fonti"]
    cat = json.loads((BASE / "categorie.json").read_text(encoding="utf-8"))
    DATI.mkdir(exist_ok=True)
    visti = set(json.loads(VISTI.read_text(encoding="utf-8"))) if VISTI.exists() else set()
    stato = json.loads(STATO.read_text(encoding="utf-8")) if STATO.exists() else {}
    scelte = sys.argv[1:] or [k for k, f in fonti.items() if f.get("attiva", True)]
    nuove = []
    for k in scelte:
        f = fonti[k]
        print(f"== {f['nome']}", flush=True)
        st = stato.setdefault(k, {})
        st["controllata"] = ORA.isoformat(timespec="seconds")
        r = get(f["url"])
        if r is None:
            st["ultimo_errore"] = ORA.date().isoformat()
            continue
        if f.get("tipo") == "norme":
            voci, modo = leggi_modifiche_norme(r.text, f.get("link", f["url"])), "norme"
        else:
            voci = leggi_feed(r.content, f["url"])
            modo = "feed"
        if voci is None and modo == "feed":
            feed = trova_feed(r.content, f["url"])
            if feed:
                rf = get(feed)
                voci = leggi_feed(rf.content, feed) if rf is not None else None
                if voci is not None:
                    st["feed"] = feed
        if voci is None:
            if f.get("tipo") == "rivista":
                print("  nessun feed RSS: per le riviste si leggono solo i feed")
                st["ultimo_errore"] = ORA.date().isoformat()
                continue
            voci = leggi_pagina(r.content, f["url"], f.get("filtro_link"))
            modo = "pagina"
        st["modo"] = modo
        st.pop("ultimo_errore", None)
        n = 0
        for v in voci:
            chiave = hashlib.sha1(v["link"].encode()).hexdigest()[:16]
            if chiave in visti:
                continue
            visti.add(chiave)
            macro, spec = categorie(v["titolo"] + " " + v["sommario"], cat)
            for m in f.get("macro_predefinite", []):
                if m not in macro:
                    macro.append(m)
            nuove.append({"id": chiave, "ambito": f.get("ambito", "IT"), "data": v["data"], "trovata": ORA.date().isoformat(), "fonte": f["nome"],
                          "tipo_fonte": f.get("tipo", "ufficiale"), "titolo": v["titolo"],
                          "sommario": "" if f.get("tipo") == "rivista" or f.get("solo_titoli") else v["sommario"],
                          "link": v["link"], "macro": "|".join(sorted(macro)), "specializzazioni": "|".join(spec)})
            n += 1
        st["ultime_nuove"] = n
        print(f"  {len(voci)} voci ({modo}), {n} nuove")
        time.sleep(2)
    vecchie = list(csv.DictReader(NOTIZIE.open(encoding="utf-8"))) if NOTIZIE.exists() else []
    for r in vecchie:  # righe salvate prima delle colonne nuove
        r.setdefault("id", hashlib.sha1(r["link"].encode()).hexdigest()[:16])
        if not r.get("ambito"):
            r["ambito"] = next((x.get("ambito", "IT") for x in fonti.values() if x["nome"] == r["fonte"]), "IT")
    tutte = vecchie + nuove
    tutte.sort(key=lambda r: (r["trovata"], r["data"] or r["trovata"]))
    segna_duplicati(tutte)
    with NOTIZIE.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CAMPI, extrasaction="ignore")
        w.writeheader()
        w.writerows(tutte)
    print(f"Duplicati segnati: {sum(1 for r in tutte if r['duplicato_di'])}, già pubblicate: "
          f"{sum(1 for r in tutte if r['gia_pubblicata'])}")
    VISTI.write_text(json.dumps(sorted(visti)), encoding="utf-8")
    STATO.write_text(json.dumps(stato, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    print(f"Totale nuove: {len(nuove)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
