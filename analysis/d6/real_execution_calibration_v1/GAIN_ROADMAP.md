# Feuille de route gain — objectif 2 000 $/jour (référence Bonereaper)

État au 25 décembre 2026, 15:45 (Paris). Tous les chiffres viennent des runs en cours, de
`runtime/book_funnel/samples.jsonl` et de `analysis/bonereaper_public/statistics.json`.

## Faits mesurés

- **Frais taker réels** (champ Gamma `feeSchedule`, marché 5 min en cours) : BTC `rate=0.05`,
  ETH/SOL/XRP/DOGE `rate=0.01`, `exponent=1`, `takerOnly=true`. Frais par action = rate × p(1−p).
  À 0,50 : 1,25 ¢/action sur BTC, 0,25 ¢ sur les autres. Le stress `0.07` de `paper_24h` vaut donc
  1,4× le réel sur BTC et 7× sur les autres cryptos : nos plafonds de prix sont plus prudents que nécessaire.
- **Le signal momentum (bougies 1 min) arrive trop tard** : sur 52 échantillons en fenêtre 60–180 s avec signal,
  le côté direction vaut 0,75–0,89 dans 12 cas, ≥ 0,90 dans 36 cas, 0,55–0,74 dans 4 cas, **jamais ≤ 0,54**.
  La politique gelée `inventory_pairing` (seed ≤ 0,53 sur le côté direction) ne trouve donc un prix que
  lorsque le marché n'a pas encore suivi le mouvement (1er seed : BTC Up à 0,54 à 15:41:18, âge ~78 s).
- **Côté le moins cher** (achat contrarien de 5 $ au premier échantillon 60–180 s, frais réels) :
  25 seeds réglés, 9 gagnants, **+14,26 $** au total (+0,57 $/seed en moyenne, prix moyen ~0,33, taux de
  réussite 36 %). Échantillon trop petit (n=25) pour conclure, mais c'est la première piste positive.
- **Run papier 1 000 $** (`runtime/paper_inventory_24h_r4`) après correction horloge/règlement :
  `dual_contrarian` +98,52 $ réalisé (7 trades, entrées 0,17–0,44), `dual_momentum` −35,72 $ (6 trades,
  entrées 0,58–0,73), `inventory_pairing` 1 seed en cours, `no_trade` 0.
- **Sim 50 $** (`runtime/inventory_live_sim_50_r4`) : 1er ordre à 15:41:18, SEED BTC Up, 9,22 actions,
  coût 5,00 $, limite 0,53 ; couverture Down possible seulement ≤ 0,42 (coût de paire plafonné à 0,98).
- **Bonereaper (BTC 5m, 13–19 sept)** : 283 marchés/jour, ~28 fills/marché (8 886 fills/jour), 97,7 % des
  marchés avec achats des deux côtés, quantité appariée médiane 400 actions, coût de paire médian 1,003.
  Profil public : ~1,4 M$ de PnL pour 274 M$ de volume, soit un edge d'environ **0,5 % du volume**.

## Leviers, par impact estimé

1. **Latence du signal (le plus gros)** : calculer le momentum sur des données spot rapides (tick/1 s au lieu
   de bougies 1 min) et interroger le carnet toutes les 5 s (ou WebSocket) pour acheter le côté direction
   **avant** que le CLOB ne l'ait repricé (0,55–0,65 au lieu de 0,77–0,99). À mesurer hors ligne d'abord.
2. **Frais par marché** : remplacer le stress uniforme 0,07 par le `feeSchedule` réel du marché avec marge
   (par ex. ×1,5). Sur ETH/SOL/XRP/DOGE, plafond de seed 0,53 → 0,54 et coût de paire plus bas ; sur BTC
   (0,05), une paire 0,50/0,50 coûte 2,5 % de frais contre 0,5 % ailleurs : privilégier les 4 cryptos à 0,01.
3. **Variante côté le moins cher** : `cheap` (signal + côté le moins cher) et `cheap_any` (sans signal) sont
   rejouables par `book_replay.py`. Premiers rejeux : 2 seeds chacun, tous perdus (−10 $) sur 35 couples ;
   le test « achat au premier échantillon » donne +14,26 $ sur 25 seeds. À trancher sur ≥ 1 journée de carnets.
4. **Multi-jambes par marché, façon Bonereaper** : accumuler plusieurs paires par marché (grille / market making)
   au lieu d'un seed unique. Le maker ne paie pas de frais (`takerOnly=true`) : des ordres limite passifs
   au-dessus du bid économisent le spread et les frais, au prix d'un risque de non-exécution.
5. **Capital et règle de réserve** : avec 50 $, la réserve `cash − reserved ≥ 9 × budget` n'autorise
   qu'un seed à la fois. 5 seeds simultanés (un par crypto, 5 $ chacun) demandent ~250 $ libres.
6. **Cadence** : `--poll 15` → 5 s (ou WebSocket) pour ne pas rater le bas du carnet ; chaque cycle coûte
   ~1,5 s de requêtes par crypto.

## Arithmétique de l'objectif

- 2 000 $/jour à l'edge observé de Bonereaper (0,5 % du volume) ⇒ **~400 000 $ de volume/jour**.
- Avec 288 rotations de capital par jour (slots de 5 min), cela fait ~1 400 $ recyclés à chaque slot ;
  avec 5–20 k$ et plusieurs jambes par marché, c'est atteignable.
- À notre cadence (5 cryptos × 288 slots = 1 440 seeds/jour au mieux), 2 000 $/jour ⇒ **+1,39 $ net par seed**
  (soit un retour de 28 % sur un seed de 5 $, ce que seuls des prix d'entrée très bas permettent).
  Plus réaliste : ~8 800 fills/jour × +0,23 $ net, la cadence de Bonereaper.
- Plafond actuel à 50 $ (1 seed de 5 $ à la fois, paire parfaite à 0,98) : ~0,20 $ par paire × 288 slots
  = ~58 $/jour au mieux, avant tout seed perdu.

## Premier cycle complet mesuré (25 décembre, 15:41–15:46, sim 50 $)

- 15:41:18 SEED BTC Up : 9,217 actions à 0,525, coût 5,00 $. 15:43:11 HEDGE Down : 9,217 actions à 0,335,
  coût 3,23 $. Coût de paire 0,893 par action (dont 0,305 $ de frais de stress). 15:46:29 règlement : paiement
  9,217 $, **bénéfice réalisé +0,9858 $** (cash 50 -> 50,9858), 5,2 min de cycle. Papier : +1,31 $ sur le même slot.
- Run papier à 15:47 : `dual_contrarian` +171,95 $ (10 trades, entrées basses), `inventory_pairing` +1,31 $,
  `dual_momentum` −59,10 $ (9 trades), `no_trade` 0. Le contrarien (acheter le côté le moins cher quand le
  signal existe) est le plus rentable sur cette première demi-heure, sans couverture.
- Débit de seeds de la politique gelée : 2 signaux avec côté direction <= 0,54 sur 45 min (~9 slots x 5 cryptos),
  soit ~32 seeds/jour. À 1 seed à la fois et ~7 min par cycle, 50 $ suffisent à les absorber : **~30 $/jour**
  avec 50 $, autant que le débit d'opportunités le permet (~0,9 $ par paire).
- Profondeur au moment du seed (carnet BTC, plafond 0,55) : 10 $ -> 21 actions, 25 $ -> 52, 50 $ -> 104,
  100 $ -> 207. La taille de seed peut donc être multipliée par 10–20 sans perdre le prix.
- Conséquence pour 2 000 $/jour : soit ~2 000 paires/jour à 1 $ (débit x60), soit ~30 paires/jour à 65 $
  de seed (capital ~500–800 $ avec des seeds de 50–100 $), soit un mélange des deux. Le débit de seeds
  (latence du signal) et la taille de seed (capital) sont les deux seuls verrous.

## Jalons

1. Laisser tourner r4 jusqu'au 26/12 13:50 (papier) / 14:17 (sim 50 $) ; surveiller par `watch.py`
   (`runtime/monitor/status.json`, `monitor.log`).
2. Décider de la variante sur le rejeu d'au moins une journée entière de carnets (signal / cheap / cheap_any).
3. Tester hors ligne : signal spot rapide + frais réels par marché + poll 5 s ; puis nouvelle expérience `_r5`.
4. Financer 50–100 $ réels, lancer `inventory_live --mode live` sous VPN, comparer fills réels et simulation.
5. Multi-jambes par marché et montée en capital par paliers (250 $ → 1 k$ → 5 k$ → 20 k$).

## R?serve de tr?sorerie : verrou d?couvert le 25 d?cembre (18:10)

- La politique g?le les seeds d?s que `cash libre < budget seed x 9` (5 x 9 = 45 $). Avec 50 $, une seule perte
  suffit donc ? arr?ter toute la journ?e : cash 43,38 $ (cheap_r5) -> plus aucun seed jusqu'? la fin.
- Correctif : `--reserve-multiple 1` (r?serve 5 $) pour les comptes de 50 $. R?gle pratique : r?serve = 5-10 $ fixes
  ou 1-2 budgets de seed, jamais 9 x le budget quand le capital est petit.
- Relance r6 (opt + cheap, reserve x1) pour mesurer le vrai d?bit et le PnL d'une journ?e sur 50 $ une fois le
  verrou lev?. Autre cons?quence pour 2 000 $/jour : un capital de 500-800 $ avec 5 seeds simultan?s de 50-100 $
  reste le levier principal, la r?serve doit ?tre dimensionn?e sur ce capital (ex. 10 % du capital).

## Contrarien ? hold ? : le levier de rendement (25 d?cembre, 18:35)

- Rejeu d?gel? (r?serve x1, 3,4 h de carnets, 210 slots) : `signal` -16,12 $, `cheap` -45,49 $, `cheap_any` -45,08 $.
  La couverture syst?matique des gagnants plafonne le gain et les perdants restent non couverts.
- Hold = acheter le c?t? le moins cher entre 60 et 240 s (1 entr?e par slot), garder jusqu'au r?glement, pas de hedge.
  Rejeu : **+94,42 $ r?alis?s** en 3,4 h avec 50 $ et des seeds de 5 $ (62 seeds, frais 0,07 partout) ;
  jusqu'? +124,54 $ avec les frais r?els non-BTC (0,015). Le papier `dual_contrarian` (+347,95 $, 42 trades, 24 gagnants)
  est le m?me principe avec 10 $ par trade ; il est halted par son `loss_limit` de 50 $ de drawdown.
- Extrapolation prudente : 94 $ / 3,4 h x 24 h ~ 660 $/jour ? 50 $ de capital, si l'edge tient (?chantillon 3,4 h,
  36 % de r?ussite ? ~0,27 de prix moyen, marge ~1,4 sigma : ? confirmer sur 24 h). C'est ce qui rend 2 000 $/jour
  cr?dible avec ~150-200 $ de capital et 5 seeds simultan?s de 5 $, ou 50 $ x 5-10 avec des seeds de 50 $.
- Run r7 (`inventory_live --seed-side cheap --policy hedge_enabled=false,seed_age_max=240,...`) en cours pour
  confirmer en simulation temps r?el avec carnets r?els.
