# Formazioni della settimana – DB LINEUPS MY11

Prima sezione del DB LINEUPS MY11 nell'app ("Line-ups of the week"). Si aggiornano **da sole**, a PC spento, con GitHub Actions (`.github/workflows/db-lineups.yml`), ogni 30 minuti dalle 13 alle 2.

## Quali partite
Partite "di cartello" scelte ogni giorno (punteggio = importanza delle due squadre; i club più seguiti valgono di più, gli altri il peso del campionato):

| Giorno | Partite |
|---|---|
| Venerdì | 5 dai campionati |
| Sabato | 10 dai campionati |
| Domenica | 10 dai campionati |
| Lunedì | 3 dai campionati |
| Martedì | 5 di Coppa 1 (Champions) |
| Mercoledì | 5 di Coppa 1 (Champions) |
| Giovedì | 3 di Coppa 2 (Europa League) + 2 di Coppa 3 (Conference) |

Campionati, in ordine di attenzione: Inghilterra, Italia, Spagna, Germania, Francia, Brasile, Portogallo. La Champions ha la priorità più alta.
Per ogni partita si fanno **due formazioni**: casa e trasferta.

## Come è fatta ogni formazione
- **Titolo**: risultato tipo `ARS 2 - 2 MNC` (sigle a 3 lettere; per la Serie A quelle di REGOLE_MY11.md), mostrato col tabellone **Risultato**.
- **Sottotitolo**: squadra e campionato (`Arsenal · England`). Mai nomi ufficiali delle leghe: si usa il paese; le coppe sono `Europe · Cup 1/2/3`.
- **Loghi**: casa a sinistra, trasferta a destra. **Maglia**: quella della squadra (cartelle Maglie/Loghi dell'app).
- **Modulo e posizioni**: modulo della partita; ogni linea da sinistra a destra. I moduli che MY11 non ha diventano il più vicino (3-4-1-2 → 3-5-2), come in REGOLE_MY11.md.
- **Riserve**: solo dove c'è un cambio, il subentrato nella casella del titolare uscito (primo cambio se sono più di uno).
- **Eventi** (anche multipli): gol, assist, autogol, gol subiti (portiere), giallo, rosso, doppio giallo (solo `doubleYellow`). Anche per i subentrati.
- **Voti**: nessuno. Le formazioni della settimana escono senza voto.
- **Nomi**: cognome in MAIUSCOLO; iniziale solo se due giocatori della squadra hanno lo stesso cognome (`J.GARCIA`, `E.GARCIA`).

## Vita
Ogni formazione resta **7 giorni** dalla partita, poi sparisce da sola (anche sui telefoni che non si aggiornano: `expiresAt`). Le cartelle sono una per giorno (`Sun 29 Nov`), la più recente in alto, con l'etichetta NUOVA.

## Pubblicazione
Lo script legge il DB online (Firestore `catalog/db_lineups_v3` del progetto `my11-dev`), sostituisce solo la sezione delle formazioni della settimana e, se è cambiato qualcosa, pubblica una versione nuova. Il resto del DB (club, nazionali, storiche, basket) non si tocca.
- Progetto Firebase: quello scritto nella variabile **FIREBASE_PROJECT** (Settings › Secrets and variables › Actions › Variables), per esempio il Firebase di Stefano; se manca, `my11-dev`.
- Serve il segreto **FIREBASE_SA_KEY** nel repository (Settings › Secrets and variables › Actions): il JSON di un account di servizio dello stesso progetto con ruolo *Cloud Datastore User*. Senza il segreto lo script gira in prova e non pubblica.
- Prova a mano: `python3 weekly_lineups.py --prova --giorno 2026-11-29` (scrive `anteprima.json`). Da GitHub: Actions › DB LINEUPS › Run workflow.

## File
- `weekly_lineups.py` – lo script.
- `teams.json`, `modules.json` – squadre (loghi/maglie) e moduli dell'app, copiati dal codice MY11 (rigenerarli se cambiano).
- `db_base.json` – copia del DB dell'app, usata solo se il documento online non c'è ancora.

Quando si aggiungono o cambiano regole, si aggiorna questo file.

## Quale squadra pubblicare (dicembre 2026)
- Per ogni partita scelta si pubblica **solo la formazione della squadra di cartello** (la più importante della lista BIG).
- **Entrambe** solo se tutte e due sono importanti (punteggio BIG ≥ 7, es. Chelsea-Liverpool, Inter-Milan).
- Se nessuna delle due è nella lista BIG: chi ha vinto; in caso di pareggio, quella di casa.
- Tutte le squadre dei campionati scelti hanno maglia e logo nell'app (nome file = nome squadra, es. `Maglie/Europe/Germany/Paderborn.webp`). I nomi ESPN diversi (es. "SC Paderborn 07") si collegano con ALIASES; se il robot scrive "ATTENZIONE: squadra non riconosciuta" manca un alias.

## TEAM OF THE WEEK MY11 (team_of_week.py)
- Ogni **lunedì alle 9:00 ora di Roma**: 4-3-3 dei migliori della settimana prima (lunedì–domenica). Sempre in testa a LINEUPS DELLA SETTIMANA, nome uguale in tutte le lingue. Vale 7 giorni.
- Solo **Lega inglese, spagnola, italiana, tedesca, francese**; prima il migliore di ogni lega (se il ruolo è libero), poi gli altri per voto.
- Voto: **voto MY11 v2 per tutti** (stessa scala, file `voto_my11.py`), mai voti di redazioni o siti:
  - parte da 6; contributo individuale dalle statistiche della partita (numeri FotMob: xG/xA, occasioni create, dribbling, passaggi, contrasti, intercetti, duelli, parate, gol evitati, errori; il rating FotMob NON si usa), compresso attorno al 6;
  - conta la squadra: risultato rispetto alle attese (spread delle quote ESPN). Favorita che crolla = tutti giù, sfavorita che vince = tutti su; i gol subiti pesano anche su centrocampo e attacco; in una disfatta i meriti individuali valgono metà;
  - giallo -0.2 (non affossa una grande partita), rosso -1.5; chi segna non va sotto 6 (salvo rosso/autogol);
  - meno di 20' senza gol/assist/rosso = s.v.; mezzi punti, da 3 a 9.5;
  - se FotMob non risponde, stesso schema con le sole statistiche ESPN.
- Eventi sullo slot: solo voto, gol, assist, rigori parati. Ogni giocatore con la maglia del suo club. Riserve accese: nella riserva il nome della sua squadra (nome MY11, non ufficiale: MILAN, non AC MILAN).

## Quando escono (dicembre 2026)
- Il robot controlla **ogni 10 minuti** (tutto il giorno tranne 07–11 ora di Roma, quando non finiscono partite).
- Una partita scelta viene pubblicata **appena è finita** (per ESPN "finale"), cioè circa 2 ore dopo il fischio d'inizio: esce nel momento caldo. Se non è ancora finita, riprova al giro dopo.
- GitHub a volte fa partire i giri programmati con qualche minuto di ritardo.
