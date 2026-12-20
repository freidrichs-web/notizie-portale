# notizie-portale

Novità per il mondo della casa, divise per macro-categoria e specializzazione dei professionisti. Ogni mattina lo script legge le fonti (feed RSS/Atom o pagine delle notizie) e aggiunge le novità a `dati/notizie.csv`. Le novità sono proposte: chi gestisce il sito sceglie quali usare e scrive i propri articoli partendo dalla fonte ufficiale.

## File

| File | Contenuto |
|---|---|
| `dati/notizie.csv` | Una riga per novità: data, giorno in cui è stata trovata, fonte, tipo di fonte, titolo, breve sommario (solo fonti ufficiali), link, macro-categorie e specializzazioni separate da `\|` |
| `dati/visti.json` | Impronte dei link già salvati, per non ripeterli |
| `dati/stato_fonti.json` | Per ogni fonte: ultimo controllo, modo di lettura (feed, pagina), novità dell'ultimo giro, eventuale errore |
| `fonti.json` | L'elenco delle fonti |
| `categorie.json` | Parole chiave per assegnare macro-categorie e specializzazioni |

## Fonti

- **Ufficiali**: Gazzetta Ufficiale, Agenzia delle Entrate, ENEA, GSE, ARERA, ministeri (MIMIT, MASE, MIT, Lavoro), INAIL, Ispettorato del Lavoro, Albo Gestori Ambientali, ISPRA, Vigili del Fuoco, IVASS, OAM, Banca d'Italia, Notariato, consigli nazionali di ingegneri, architetti e geometri, UNI e CEI (solo titoli delle nuove norme), Commissione europea. **Europee**: Rappresentanza in Italia della Commissione, Parlamento europeo, Consiglio dell UE, Commissione europea (energia, ambiente, mercato interno), BUILD UP, JRC, Agenzia europea dell ambiente, EU-OSHA, ECHA, BCE, EBA, EIOPA, CEN e CENELEC (solo titoli). In più le leggi modificate segnate dalla repo norme-portale.
- **Associazioni di categoria** (tipo `associazione`): ANCE, Confedilizia, ANACI, ANIT, Assotermica, Italia Solare, UNICMI, FederlegnoArredo, Assoverde, ABI, commercialisti, avvocati; si salvano solo titolo, data e link.
- **Riviste di settore** (tipo `rivista`): si salvano solo titolo, data, fonte e link, e solo dal loro feed RSS. Il testo degli articoli è protetto da diritto d'autore e non si copia né si riassume: servono come segnali, e gli articoli si scrivono partendo dalla fonte ufficiale.

## Regole

- Prima di leggere una fonte lo script controlla il suo `robots.txt` e la salta se la lettura automatica non è permessa.
- Non scarica il testo degli articoli, solo l'elenco delle novità.
- Le categorie si assegnano con le parole chiave di `categorie.json`, senza IA.

## Aggiornamento

Il workflow gira ogni mattina alle 5:17 UTC, o a mano da Actions → *Raccogli notizie* → *Run workflow*.
